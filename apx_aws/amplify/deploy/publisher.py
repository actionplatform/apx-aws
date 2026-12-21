"""The build and the manual deployment of it on the scope's branch."""

from __future__ import annotations

from pathlib import Path

from action_platform.core.context import DeployResult
from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_aws.amplify.abc import Publisher
from apx_aws.amplify.deploy import buildspec
from apx_aws.amplify.deploy.domains import DomainBinder
from apx_aws.amplify.deploy.hosting import Hosting
from apx_aws.amplify.deploy.models import App, Branch, failure_of, url_of
from apx_aws.amplify.deploy.spec import Spec
from apx_aws.shared.abc import Health


class AmplifyPublisher(Publisher):
    def __init__(self, target: str, health: Health) -> None:
        self.target = target
        self.health = health

    def destination(self, spec: Spec, hosting: Hosting) -> tuple[App, Branch]:
        """The app and the scope's branch, created on the first deploy and labelled again on every one."""
        app = self.app(spec, hosting)
        branch = hosting.branches.find(app, spec.branch)

        if branch is None:
            emit(f"aws/amplify: creating the branch {spec.branch} on {app.id}")
            branch = hosting.branches.create(app, spec.branch, spec.stage, spec.tags)
        else:
            hosting.apps.label(branch.arn, spec.tags)

        return app, branch

    def app(self, spec: Spec, hosting: Hosting) -> App:
        name = spec.app_name
        app = hosting.apps.find(name)

        if app is None:
            emit(f"aws/amplify: creating the Amplify app {name}")

            return hosting.apps.create(name, spec.tags, self.line(spec))

        hosting.apps.label(app.arn, spec.tags)
        hosting.apps.describe(app, self.line(spec))

        return app

    def line(self, spec: Spec) -> str:
        return spec.labels.description if spec.tags else ""

    def publish(
        self,
        spec: Spec,
        hosting: Hosting,
        root: Path,
        version: str,
        variables: dict[str, str] | None = None,
    ) -> DeployResult:
        text = (root / spec.options.buildspec).read_text(encoding="utf-8")
        parsed = buildspec.Buildspec.parse(text)
        app, branch = self.destination(spec, hosting)
        self.ensure_idle(hosting, app, branch)
        self.hand(hosting, app, branch, variables)
        out = buildspec.build(root, parsed)
        zipped = buildspec.archive(out, parsed.files)
        emit(f"aws/amplify: publishing {len(zipped)} bytes to {app.id}/{branch.name}")
        job_id = hosting.jobs.publish(app, branch.name, zipped)
        job = hosting.jobs.wait(app, branch.name, job_id)
        url = url_of(app, branch)
        failed = self.verdict(spec, job, url)

        if failed:
            return DeployResult(
                ok=False,
                target=self.target,
                version=version,
                url=url,
                error=failed,
            )

        hosting.branches.record(app, branch, version, self.line(spec))
        domains = DomainBinder(hosting).bind(
            app, branch.name, tuple(getattr(spec.context, "hostnames", ()) or ())
        )

        return DeployResult(
            ok=True,
            target=self.target,
            version=version,
            url=url,
            verified=True,
            **({"domains": domains} if domains else {}),
        )

    def ensure_idle(self, hosting: Hosting, app: App, branch: Branch) -> None:
        busy = hosting.jobs.running(app, branch.name)

        if busy:
            raise DeployError(
                f"Amplify job {busy.get('jobId')} is {busy.get('status')} on {branch.name}: wait for it to finish"
            )

    def hand(
        self,
        hosting: Hosting,
        app: App,
        branch: Branch,
        variables: dict[str, str] | None,
    ) -> None:
        if variables:
            hosting.branches.set_environment(app, branch.name, variables)
            emit(
                f"aws/amplify: {', '.join(sorted(variables))} set on {app.id}/{branch.name}"
            )

    def verdict(self, spec: Spec, job: dict, url: str) -> str | None:
        """Why the deploy failed, or None when the job succeeded and the url answers."""
        if (job.get("summary") or {}).get("status") != "SUCCEED":
            reason = failure_of(job)
            emit(f"aws/amplify: {reason}")

            return reason

        if not spec.options.health:
            return None

        unhealthy = self.health.answers(
            url.rstrip("/") + "/" + spec.options.health.lstrip("/")
        )

        if unhealthy:
            emit(f"aws/amplify: {unhealthy}")

        return unhealthy or None
