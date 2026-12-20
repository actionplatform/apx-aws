"""The checks on the repository: the overlay at the release, a static build, the tools the build runs."""

from __future__ import annotations

import shutil

from action_platform.core.context import Check
from action_platform.core.exception import DeployError

from apx_aws.amplify.abc import Readiness
from apx_aws.amplify.deploy.buildspec import Buildspec, server_of
from apx_aws.amplify.deploy.spec import Spec

OVERLAY = "apply the aws/amplify overlay: Configuration → Deploy target, or action-platform cloud set aws/amplify"
BUILTINS = {"cd", "export", "echo", "set", "source", ".", "test", "[", "true"}


class BuildspecCheck:
    id = "overlay.buildspec"

    def run(self, spec: Spec) -> tuple[Check, Buildspec | None]:
        text = spec.files.read_text(spec.options.buildspec)

        if text is None:
            return (
                Check(
                    self.id,
                    False,
                    f"{spec.options.buildspec} not found at {spec.version}",
                    fix=OVERLAY,
                ),
                None,
            )

        try:
            parsed = Buildspec.parse(text)
        except DeployError as e:
            return Check(
                self.id, False, str(e), fix=f"fix {spec.options.buildspec}"
            ), None

        return (
            Check(
                self.id,
                True,
                f"{len(parsed.runnable)} build commands, artifacts in {parsed.base}/",
            ),
            parsed,
        )


class StaticSiteCheck(Readiness):
    """Amplify serves a manual deployment as static files; an app that answers HTTP from its own process never runs there."""

    id = "overlay.static"

    def run(self, spec: Spec) -> Check:
        server = server_of(spec.files.read_text("package.json"))

        if server:
            return Check(
                self.id,
                False,
                f"package.json depends on {server}, a server that has to run as a process; "
                "Amplify Hosting serves this deploy as static files only",
                fix="deploy this app with aws/lambda or docker; aws/amplify is for a static build",
            )

        return Check(self.id, True, "a static build")


class ToolsCheck:
    id = "build.tools"

    def run(self, spec: Spec, buildspec: Buildspec) -> Check:
        lacking = [
            t for t in buildspec.tools if t not in BUILTINS and not shutil.which(t)
        ]

        if lacking:
            return Check(
                self.id,
                False,
                f"the build runs {', '.join(lacking)}, not installed where the deploy runs",
                fix="install them on the worker, or change amplify.yml's commands",
            )

        return Check(self.id, True, ", ".join(buildspec.tools) or "no commands")
