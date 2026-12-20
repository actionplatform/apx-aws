"""Readiness for the tools the deploy shells out to: the CLIs and the docker daemon."""

from __future__ import annotations

import shutil
import subprocess

from action_platform.core.context import Check
from action_platform.core.exception import DeployError

from apx_aws.lambda_.abc import Readiness
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.shared.runtime import shell


class ToolCheck(Readiness):
    def __init__(self, tool: str, hint: str) -> None:
        self.tool = tool
        self.hint = hint
        self.id = f"tool.{tool}"

    def run(self, spec: Spec) -> Check:
        try:
            shell.require(self.tool, self.hint)
        except DeployError as e:
            return Check(self.id, False, str(e), fix=self.hint)

        return Check(self.id, True, "installed")


DOCKER_FIX = (
    "image functions are built with docker: start a docker daemon where the deploy runs, "
    "point DOCKER_HOST at a reachable one, or, on a self-hosted platform, give the worker a daemon "
    "(its socket mounted, or a docker-in-docker or remote builder through DOCKER_HOST); "
    "or deploy a Zip function instead"
)


class DockerCheck(Readiness):
    """Whether a docker daemon answers, for a template with a `PackageType: Image` function only: `sam build` builds images with it."""

    id = "tool.docker"

    def run(self, spec: Spec) -> Check | None:
        if not spec.template.has_image:
            return None

        docker = shutil.which("docker")

        if docker is None:
            return Check(
                self.id,
                False,
                "the template has an image function, but the docker CLI is not installed where the deploy runs",
                fix=DOCKER_FIX,
            )

        return self.probe(docker)

    def probe(self, docker: str) -> Check:
        """Ask the daemon for its version."""
        try:
            result = subprocess.run(
                [docker, "info", "--format", "{{.ServerVersion}}"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            return Check(
                self.id, False, f"no docker daemon reachable: {e}", fix=DOCKER_FIX
            )

        if result.returncode != 0 or not result.stdout.strip():
            return self.refused(result)

        return Check(self.id, True, f"docker daemon {result.stdout.strip()}")

    def refused(self, result: subprocess.CompletedProcess) -> Check:
        """The failing check for a daemon that did not answer."""
        reason = (result.stderr or result.stdout).strip().splitlines()
        detail = (
            reason[-1][:300] if reason else f"docker info exited {result.returncode}"
        )

        return Check(
            self.id,
            False,
            f"the template has an image function, but no docker daemon is reachable where the deploy runs: {detail}",
            fix=DOCKER_FIX,
        )
