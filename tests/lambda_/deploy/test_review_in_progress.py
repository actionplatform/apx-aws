import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.lambda_.checks.checks import StackStateCheck
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.runtime import health, shell

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "us-east-1"
"""


class Stub:
    def __init__(self, status):
        self.value = status

    def status(self):
        return self.value


class StackStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        ctx = Context(
            repo_root=self.root, branch="main", next_version="1.0.0", stage="dev"
        )
        self.spec = LambdaTarget().spec(ctx)

    def check(self, status):
        return StackStateCheck(Stub(status)).run(self.spec)

    def test_review_in_progress_passes_with_a_warning(self):
        check = self.check("REVIEW_IN_PROGRESS")

        self.assertTrue(check.ok)
        self.assertEqual(check.severity, "warning")
        self.assertIn("failed first deploy", check.detail)

    def test_real_operations_in_progress_still_fail(self):
        for status in (
            "CREATE_IN_PROGRESS",
            "UPDATE_IN_PROGRESS",
            "UPDATE_ROLLBACK_IN_PROGRESS",
            "ROLLBACK_IN_PROGRESS",
            "DELETE_IN_PROGRESS",
            "UPDATE_COMPLETE_CLEANUP_IN_PROGRESS",
        ):
            with self.subTest(status):
                self.assertFalse(self.check(status).ok)

    def test_failed_states_still_fail_or_warn_as_before(self):
        self.assertFalse(self.check("UPDATE_FAILED").ok)
        self.assertEqual(self.check("ROLLBACK_COMPLETE").severity, "warning")


class DeployTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(health, "get", lambda url: 200)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        (self.root / "template.yaml").write_text("Resources: {}\n")
        self.calls: list[list[str]] = []

    def deploy(self, status: str, fail: bool = False):
        def run(args, cwd=None, env=None):
            self.calls.append([Path(args[0]).name, *args[1:]])

            if fail and Path(args[0]).name == "sam" and args[1] == "deploy":
                raise DeployError("sam deploy failed: Waiter ChangeSetCreateComplete")

            if " ".join(args[1:3]) == "cloudformation describe-stacks":
                return json.dumps({"Stacks": [{"StackStatus": status, "Outputs": []}]})

            return "{}"

        ctx = Context(
            repo_root=self.root, branch="main", next_version="1.0.0", stage="dev"
        )

        with mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            return LambdaTarget().deploy(ctx)

    def test_deploy_does_not_refuse_review_in_progress(self):
        result = self.deploy("REVIEW_IN_PROGRESS")

        self.assertTrue(result.ok)
        self.assertIn("deploy", [c[1] for c in self.calls if c[0] == "sam"])
        self.assertNotIn(
            ["aws", "cloudformation", "delete-stack"], [c[:3] for c in self.calls]
        )

    def test_a_failed_first_deploy_says_what_state_it_left(self):
        for status in ("REVIEW_IN_PROGRESS", "CREATE_FAILED", "ROLLBACK_COMPLETE"):
            with self.subTest(status):
                result = self.deploy(status, fail=True)

                self.assertFalse(result.ok)
                self.assertIn("first deploy of shop-dev failed", result.error)
                self.assertIn(status, result.error)

    def test_a_failed_update_keeps_its_own_error(self):
        result = self.deploy("UPDATE_ROLLBACK_COMPLETE", fail=True)

        self.assertFalse(result.ok)
        self.assertNotIn("first deploy", result.error)
