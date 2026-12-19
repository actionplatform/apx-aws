import json
import os
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.lambda_ import target as target_module
from apx_aws.lambda_ import workload
from apx_aws.lambda_.target import LambdaTarget
from apx_aws.shared import health, shell

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "us-east-1"
[prod.deploy.parameters]
stack_name = "shop-prod"
region = "us-east-1"
"""
DECLARED = """Parameters:
  Stage:
    Type: String
  ApRuntimeToken:
    Type: String
    Default: ''
    NoEcho: true
  ApApiUrl:
    Type: String
    Default: ''
Resources:
  ApiFunction:
    Type: AWS::Serverless::Function
    Properties:
      Environment:
        Variables:
          AP_RUNTIME_TOKEN: !Ref ApRuntimeToken
          AP_API_URL: !Ref ApApiUrl
"""
UNMAPPED = DECLARED.replace("          AP_API_URL: !Ref ApApiUrl\n", "")
TOKEN = "apsr_s3cr3t-value"
URL = "https://platform.example.com"
VARIABLES = {"AP_RUNTIME_TOKEN": TOKEN, "AP_API_URL": URL}


class WorkloadTest(unittest.TestCase):
    def test_known_variables_become_template_parameters(self):
        self.assertEqual(
            workload.parameters({**VARIABLES, "OTHER": "x"}),
            {"ApRuntimeToken": TOKEN, "ApApiUrl": URL},
        )

    def test_missing_names_the_parameters_the_template_lacks(self):
        values = {"ApRuntimeToken": TOKEN, "ApApiUrl": URL}

        self.assertEqual(workload.missing(DECLARED, values), [])
        self.assertEqual(
            workload.missing("Resources: {}\n", values),
            [
                "the ApRuntimeToken parameter",
                "AP_RUNTIME_TOKEN: !Ref ApRuntimeToken under the function's Environment.Variables",
                "the ApApiUrl parameter",
                "AP_API_URL: !Ref ApApiUrl under the function's Environment.Variables",
            ],
        )
        self.assertEqual(
            workload.missing(UNMAPPED, values),
            ["AP_API_URL: !Ref ApApiUrl under the function's Environment.Variables"],
        )

    def test_the_overrides_file_is_private_and_gone_afterwards(self):
        with workload.overrides_file({"ApRuntimeToken": TOKEN}) as source:
            path = Path(source.removeprefix("file://"))
            mode = stat.S_IMODE(path.stat().st_mode)
            content = json.loads(path.read_text(encoding="utf-8"))

        self.assertTrue(source.endswith(".yaml"))
        self.assertEqual(content, {"ApRuntimeToken": TOKEN})
        self.assertFalse(path.exists())

        if os.name == "posix":
            self.assertEqual(mode, 0o600)

    def test_the_overrides_file_is_gone_after_an_error(self):
        with self.assertRaises(DeployError):
            with workload.overrides_file({"ApRuntimeToken": TOKEN}) as source:
                path = Path(source.removeprefix("file://"))

                raise DeployError("sam deploy failed")

        self.assertFalse(path.exists())


class EnvironmentTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(health, "get", lambda url: 200)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        (self.root / "template.yaml").write_text(DECLARED)
        self.addCleanup(self.tmp.cleanup)
        self.calls: list[list[str]] = []
        self.files: list[dict] = []
        self.logged: list[str] = []

    def ctx(self):
        return Context(
            repo_root=self.root, branch="develop", next_version="1.2.0", stage="dev"
        )

    def run_sam(self, fail: bool = False):
        def run(args, cwd=None, env=None):
            self.calls.append(list(args))
            sources = [a for a in args if a.startswith("file://")]

            for source in sources:
                path = Path(source.removeprefix("file://"))
                self.files.append(json.loads(path.read_text(encoding="utf-8")))

            if fail and args[1:2] == ["deploy"]:
                raise DeployError(f"sam deploy failed: {' '.join(args)[-300:]}")

            return "{}"

        return mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        )

    def deploy(self, target: LambdaTarget, fail: bool = False):
        with (
            self.run_sam(fail),
            mock.patch.object(target_module, "emit", self.logged.append),
        ):
            return target.deploy(self.ctx())

    def sam_deploy(self) -> list[str]:
        return next(c for c in self.calls if c[1:2] == ["deploy"])

    def test_the_values_reach_sam_deploy_through_a_file_not_argv(self):
        target = LambdaTarget()
        target.environment(self.ctx(), dict(VARIABLES))

        result = self.deploy(target)
        args = self.sam_deploy()
        at = args.index("--parameter-overrides")

        self.assertTrue(result.ok)
        self.assertEqual(self.files, [{"ApRuntimeToken": TOKEN, "ApApiUrl": URL}])
        self.assertTrue(args[at + 2].startswith("file://"))
        self.assertNotIn(TOKEN, " ".join(args))
        self.assertFalse(Path(args[at + 2].removeprefix("file://")).exists())

    def test_the_values_are_handed_once(self):
        target = LambdaTarget()
        target.environment(self.ctx(), dict(VARIABLES))

        self.deploy(target)
        self.calls.clear()
        self.deploy(target)

        self.assertFalse(any(a.startswith("file://") for a in self.sam_deploy()))

    def test_without_environment_nothing_is_handed(self):
        self.deploy(LambdaTarget())

        self.assertEqual(self.files, [])
        self.assertFalse(any(a.startswith("file://") for a in self.sam_deploy()))

    def test_a_dry_run_hands_nothing(self):
        target = LambdaTarget()

        with self.run_sam():
            target.preflight(self.ctx())

        self.assertEqual(self.files, [])
        self.assertEqual(target._workload, {})

    def test_a_failed_deploy_leaks_the_token_nowhere(self):
        target = LambdaTarget()
        target.environment(self.ctx(), dict(VARIABLES))

        result = self.deploy(target, fail=True)

        self.assertFalse(result.ok)
        self.assertNotIn(TOKEN, result.error or "")
        self.assertFalse(any(TOKEN in line for line in self.logged))
        self.assertEqual(target._workload, {})

    def assert_refused(self, template: str, named: str):
        (self.root / "template.yaml").write_text(template)
        target = LambdaTarget()
        target.environment(self.ctx(), dict(VARIABLES))

        with self.assertRaises(DeployError) as raised:
            self.deploy(target)

        self.assertIn(named, str(raised.exception))
        self.assertNotIn(TOKEN, str(raised.exception))
        self.assertNotIn(URL, str(raised.exception))
        self.assertFalse(any(TOKEN in line for line in self.logged))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.files, [])
        self.assertEqual(target._workload, {})

    def test_a_template_without_the_parameters_fails_before_sam_runs(self):
        self.assert_refused("Resources: {}\n", "the ApRuntimeToken parameter")

    def test_a_template_without_the_mapping_fails_before_sam_runs(self):
        self.assert_refused(UNMAPPED, "AP_API_URL: !Ref ApApiUrl")

    def test_without_handed_variables_a_template_without_them_still_deploys(self):
        (self.root / "template.yaml").write_text("Resources: {}\n")

        self.assertTrue(self.deploy(LambdaTarget()).ok)
