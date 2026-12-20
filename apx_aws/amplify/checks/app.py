"""The check on the app and the scope's branch."""

from __future__ import annotations

from action_platform.core.context import Check
from action_platform.core.exception import DeployError

from apx_aws.amplify.abc import Readiness
from apx_aws.amplify.deploy.hosting import Hosting, url_of
from apx_aws.amplify.deploy.spec import Spec


class AppCheck(Readiness):
    id = "amplify.branch"

    def __init__(self, hosting: Hosting) -> None:
        self.hosting = hosting

    def run(self, spec: Spec) -> Check:
        try:
            name = spec.app_name
            app = self.hosting.apps.find(name)

            if app is None:
                return Check(
                    self.id, True, f"no Amplify app {name} yet; the deploy creates it"
                )

            branch = self.hosting.branches.find(app, spec.branch)

            if branch is None:
                return Check(
                    self.id,
                    True,
                    f"{name} ({app.id}) has no branch {spec.branch} yet; the deploy creates it",
                )

            busy = self.hosting.jobs.running(app, spec.branch)
        except DeployError as e:
            return Check(
                self.id, False, str(e)[:500], fix="check the Amplify app in the console"
            )

        if busy:
            return Check(
                self.id,
                False,
                f"job {busy.get('jobId')} is {busy.get('status')} on {spec.branch}",
                fix="wait for it to finish, or stop it in the Amplify console",
            )

        return Check(self.id, True, url_of(app, branch))
