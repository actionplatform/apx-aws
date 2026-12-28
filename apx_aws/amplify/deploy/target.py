"""`aws/amplify`: one Amplify Hosting app per platform app, one branch per scope. Deploy = the overlay's amplify.yml commands run where the deploy runs, the artifacts zipped and published as a manual deployment, the job followed to SUCCEED and the branch's url asked to answer; rollback = the previous version built again from its tag and published the same way.

Credentials, in order: `role_arn` under `[deploy]`; the organization's connected account (the AWS Amplify or AWS Lambda connection with `AP_APP`), scoped to the app by the token's session tag; neither, the AWS CLI's own chain."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from action_platform.abc import DeployTarget
from action_platform.abc.network import Origin
from action_platform.core.context import Check, Context, DeployResult, Diagnosis
from action_platform.core.exception import DeployError
from action_platform.core.language_runtime import RuntimeVersion

from apx_aws.amplify.checks.account import account_checks
from apx_aws.amplify.checks.overlay import BuildspecCheck, StaticSiteCheck, ToolsCheck
from apx_aws.amplify.deploy.diagnose import AmplifyDiagnose
from apx_aws.amplify.deploy.publisher import AmplifyPublisher
from apx_aws.amplify.deploy.rollback import AmplifyRollback, tag_of
from apx_aws.amplify.deploy.runtimes import pin, runtimes_of
from apx_aws.amplify.deploy.session import access_of, hosting_of
from apx_aws.amplify.deploy.spec import DEFAULT_REGION, Options, Spec
from apx_aws.shared.abc import Health
from apx_aws.shared.runtime import shell
from apx_aws.shared.runtime.health import HttpHealth

__all__ = ["AmplifyTarget", "tag_of"]

AWS_HINT = "https://aws.amazon.com/cli/"


class AmplifyTarget(DeployTarget):
    name = "aws/amplify"
    health: Health = HttpHealth()

    def __init__(
        self,
        region: str | None = None,
        role_arn: str | None = None,
        session_name: str = "action-platform",
        app: str | None = None,
        name: str | None = None,
        buildspec: str = "amplify.yml",
        health: str = "/",
        **_: object,
    ) -> None:
        self.options = Options(
            region=region
            or os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or DEFAULT_REGION,
            role_arn=role_arn or os.environ.get("AWS_ROLE_ARN"),
            session_name=session_name,
            app=app,
            name=name,
            buildspec=buildspec,
            health=health,
        )
        self._workload: dict[str, str] = {}

    def environment(self, ctx: Context, variables: dict[str, str]) -> None:
        """What the platform hands the app (`AP_RUNTIME_TOKEN`, `AP_API_URL`), set on the scope's branch by the next deploy only; kept in memory, never logged."""
        self._workload = dict(variables)

    @classmethod
    def runtimes(cls, language: str) -> list[RuntimeVersion]:
        return runtimes_of(language)

    @classmethod
    def pin_runtime(cls, root: Path, runtime: str) -> list[str]:
        return pin(root, runtime)

    @classmethod
    def origin(cls, options: Mapping[str, Any], env: Mapping[str, str]) -> Origin:
        """Amplify's own network: no VPC to join and no fixed address."""
        return Origin(target=cls.name)

    def spec(self, ctx: Context) -> Spec:
        return Spec.of(ctx, self.options)

    def preflight(self, ctx: Context) -> None:
        shell.require("aws", AWS_HINT)
        spec = self.spec(ctx)
        check, _ = BuildspecCheck().run(spec)

        if not check.ok:
            raise DeployError(f"{check.detail}: {check.fix}")

        spec.app_name
        shell.aws(
            "sts",
            "get-caller-identity",
            region=spec.region,
            env=access_of(ctx, spec).env,
        )

    def readiness(self, ctx: Context) -> list[Check]:
        spec = self.spec(ctx)
        found, parsed = BuildspecCheck().run(spec)
        checks = [found]

        if parsed is None:
            return checks

        checks.append(StaticSiteCheck().run(spec))

        if not ctx.observed:
            checks.append(ToolsCheck().run(spec, parsed))

        return checks + account_checks(ctx, spec)

    def deploy(self, ctx: Context) -> DeployResult:
        variables, self._workload = self._workload, {}
        spec = self.spec(ctx)
        hosting = hosting_of(spec, access_of(ctx, spec))

        return AmplifyPublisher(self.name, self.health).publish(
            spec, hosting, spec.root, spec.version, variables
        )

    def rollback(self, ctx: Context, to_version: str | None = None) -> None:
        spec = self.spec(ctx)
        hosting = hosting_of(spec, access_of(ctx, spec))
        AmplifyRollback(AmplifyPublisher(self.name, self.health)).run(
            ctx, spec, hosting, to_version
        )

    def diagnose(self, ctx: Context) -> Diagnosis:
        spec = self.spec(ctx)
        hosting = hosting_of(spec, access_of(ctx, spec))

        return AmplifyDiagnose(self.name).run(spec, hosting)

    def delete(self, ctx: Context) -> None:
        """The scope's branch goes; the app too once it has no branch left."""
        spec = self.spec(ctx)
        hosting = hosting_of(spec, access_of(ctx, spec))
        app = hosting.apps.find(spec.app_name)

        if app is None:
            return

        if hosting.branches.find(app, spec.branch) is not None:
            hosting.branches.delete(app, spec.branch)

        if not hosting.branches.names(app):
            hosting.apps.delete(app)
