"""What the scope's branch serves and what deleting it takes down."""

from __future__ import annotations

from action_platform.core.context import Diagnosis
from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_aws.amplify.abc import Diagnose
from apx_aws.amplify.deploy.hosting import Hosting, hostnames, url_of
from apx_aws.amplify.deploy.models import App, Branch
from apx_aws.amplify.deploy.spec import Spec

DELETED = ("AWS::Amplify::Branch",)
DELETED_WITH_THE_APP = ("AWS::Amplify::App", "AWS::Amplify::Branch")


class AmplifyDiagnose(Diagnose):
    def __init__(self, target: str) -> None:
        self.target = target

    def run(self, spec: Spec, hosting: Hosting) -> Diagnosis:
        app = hosting.apps.find(spec.app_name)
        branch = hosting.branches.find(app, spec.branch) if app else None

        if app is None or branch is None:
            return Diagnosis(
                ok=False,
                target=self.target,
                status="missing",
                details={"app": spec.app_name, "branch": spec.branch},
            )

        last = next(iter(hosting.jobs.recent(app, branch.name)), {})
        status = last.get("status", "")

        return Diagnosis(
            ok=status == "SUCCEED",
            target=self.target,
            status=status or "no deployment",
            version=next(iter(branch.versions), None),
            url=url_of(app, branch),
            details=self.details(hosting, app, branch, last),
        )

    def details(
        self, hosting: Hosting, app: App, branch: Branch, last: dict
    ) -> dict[str, str]:
        alone = hosting.branches.names(app) == [branch.name]
        details = {
            "app": app.id,
            "branch": branch.name,
            "job": str(last.get("jobId", "")),
            "resources": ",".join(DELETED_WITH_THE_APP if alone else DELETED),
        }

        try:
            details["domains"] = ",".join(
                hostnames(hosting.apps.domains(app), branch.name, alone)
            )
        except DeployError as e:
            emit(f"aws/amplify: the domains of {app.id} are not readable: {e}")

        return details
