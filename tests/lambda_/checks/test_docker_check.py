import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.lambda_.checks import tooling
from apx_aws.lambda_.checks.tooling import DockerCheck
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.runtime import shell

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "us-east-1"
"""
ZIP = """Resources:
  ApiFunction:
    Type: AWS::Serverless::Function
    Properties:
      Handler: run.sh
"""
IMAGE = """Resources:
  ApiFunction:
    Type: AWS::Serverless::Function
    Properties:
      PackageType: Image
"""
REFUSED = "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?"


class DockerCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        self.ran: list[list[str]] = []

    def ctx(self):
        return Context(
            repo_root=self.root, branch="main", next_version="1.0.0", stage="dev"
        )

    def spec(self, template: str):
        (self.root / "template.yaml").write_text(template)

        return LambdaTarget().spec(self.ctx())

    def docker(self, installed=True, code=0, out="27.5.1\n", err=""):
        def run(args, **kwargs):
            self.ran.append(list(args))

            return SimpleNamespace(returncode=code, stdout=out, stderr=err)

        return (
            mock.patch.object(
                tooling.shutil,
                "which",
                lambda tool: "/usr/bin/docker" if installed else None,
            ),
            mock.patch.object(tooling.subprocess, "run", run),
        )

    def check(self, template: str, **docker):
        which, run = self.docker(**docker)

        with which, run:
            return DockerCheck().run(self.spec(template))

    def test_a_zip_only_template_is_not_checked(self):
        self.assertIsNone(self.check(ZIP, installed=False))
        self.assertEqual(self.ran, [])

    def test_a_reachable_daemon_passes(self):
        check = self.check(IMAGE)

        self.assertTrue(check.ok)
        self.assertEqual(check.detail, "docker daemon 27.5.1")
        self.assertEqual(self.ran[0][1:], ["info", "--format", "{{.ServerVersion}}"])

    def test_no_daemon_fails_naming_the_cause_and_the_fix(self):
        check = self.check(IMAGE, code=1, out="", err=REFUSED)

        self.assertFalse(check.ok)
        self.assertIn(
            "no docker daemon is reachable where the deploy runs", check.detail
        )
        self.assertIn(REFUSED, check.detail)
        self.assertIn("DOCKER_HOST", check.fix)
        self.assertIn("worker", check.fix)

    def test_no_docker_cli_fails(self):
        check = self.check(IMAGE, installed=False)

        self.assertFalse(check.ok)
        self.assertIn("docker CLI is not installed", check.detail)

    def test_a_hanging_daemon_fails(self):
        def hang(args, **kwargs):
            raise subprocess.TimeoutExpired(args, 20)

        with (
            mock.patch.object(tooling.shutil, "which", lambda tool: "/usr/bin/docker"),
            mock.patch.object(tooling.subprocess, "run", hang),
        ):
            check = DockerCheck().run(self.spec(IMAGE))

        self.assertFalse(check.ok)
        self.assertIn("no docker daemon reachable", check.detail)

    def test_preflight_refuses_an_image_template_before_any_aws_call(self):
        self.spec(IMAGE)
        which, run = self.docker(code=1, out="", err=REFUSED)
        calls: list[list[str]] = []

        with (
            which,
            run,
            mock.patch.multiple(
                shell,
                run=lambda args, cwd=None, env=None: calls.append(args) or "{}",
                require=lambda tool, hint: [f"/usr/bin/{tool}"],
            ),
            self.assertRaises(DeployError) as raised,
        ):
            LambdaTarget().preflight(self.ctx())

        self.assertIn("no docker daemon is reachable", str(raised.exception))
        self.assertEqual(calls, [])

    def test_readiness_stops_at_the_docker_check_for_an_image_template(self):
        self.spec(IMAGE)
        which, run = self.docker(code=1, out="", err=REFUSED)

        with (
            which,
            run,
            mock.patch.object(
                shell, "require", lambda tool, hint: [f"/usr/bin/{tool}"]
            ),
        ):
            found = LambdaTarget().readiness(self.ctx())

        self.assertEqual(found[-1].id, "tool.docker")
        self.assertFalse(found[-1].ok)

    def test_readiness_of_a_zip_template_has_no_docker_check(self):
        self.spec(ZIP)
        which, run = self.docker(installed=False)

        with (
            which,
            run,
            mock.patch.object(
                shell, "require", lambda tool, hint: [f"/usr/bin/{tool}"]
            ),
            mock.patch.object(shell, "run", lambda args, cwd=None, env=None: "{}"),
        ):
            found = LambdaTarget().readiness(self.ctx())

        self.assertNotIn("tool.docker", [c.id for c in found])
