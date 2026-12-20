import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.runtime import shell

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "stackin-api-prod"
region = "us-east-1"
"""
TEMPLATE = """Resources:
  ApiFunction:
    Type: AWS::Serverless::Function
    Properties:
      AutoPublishAlias: live
"""


class RollbackTest(unittest.TestCase):
    def setUp(self):
        for patcher in (
            mock.patch.object(
                shell, "require", lambda tool, hint: [f"/usr/bin/{tool}"]
            ),
            mock.patch.object(shell, "run", self.fake_run),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        (self.root / "template.yaml").write_text(TEMPLATE)
        self.status: str | None = "UPDATE_COMPLETE"
        self.live = "4"
        self.calls: list[list[str]] = []

    def fake_run(self, args, cwd=None, env=None):
        self.calls.append(args[1:])
        key = " ".join(args[1:3])

        if key == "cloudformation describe-stacks":
            if self.status is None:
                raise shell.DeployError("does not exist")

            return json.dumps({"Stacks": [{"StackStatus": self.status}]})

        if key == "lambda get-alias":
            return json.dumps({"FunctionVersion": self.live})

        if key == "lambda list-versions-by-function":
            return json.dumps(
                {"Versions": [{"Version": v} for v in ("$LATEST", "1", "3", "4")]}
            )

        if key == "lambda update-alias":
            self.assertEqual(
                args[args.index("--function-name") + 1], "stackin-api-prod"
            )
            self.live = args[args.index("--function-version") + 1]

        return "{}"

    def rollback(self, to_version=None, template=None):
        if template is not None:
            (self.root / "template.yaml").write_text(template)

        ctx = Context(repo_root=self.root, stage="dev", next_version="1.2.0")
        LambdaTarget(function="stackin-api-prod").rollback(ctx, to_version)

    def rolled_back_stack(self):
        return ["cloudformation", "rollback-stack"] in [c[:2] for c in self.calls]

    def test_a_healthy_stack_points_live_at_the_previous_version(self):
        self.rollback()

        self.assertEqual(self.live, "3")
        self.assertFalse(self.rolled_back_stack())

    def test_a_healthy_stack_points_live_at_the_version_asked_for(self):
        self.rollback("1")

        self.assertEqual(self.live, "1")

    def test_a_version_that_was_never_published_is_refused(self):
        with self.assertRaisesRegex(DeployError, "not a published version"):
            self.rollback("1.1.0")

        self.assertEqual(self.live, "4")

    def test_a_failed_update_goes_through_cloudformation(self):
        for status in ("UPDATE_FAILED", "CREATE_FAILED"):
            self.status = status
            self.rollback()

            self.assertTrue(self.rolled_back_stack())
            self.assertEqual(self.live, "4")

    def test_a_failed_update_refuses_a_version(self):
        self.status = "UPDATE_FAILED"

        with self.assertRaisesRegex(DeployError, "previous state only"):
            self.rollback("3")

    def test_a_stack_in_no_state_to_roll_back_is_refused(self):
        for status in (
            None,
            "UPDATE_IN_PROGRESS",
            "ROLLBACK_COMPLETE",
            "UPDATE_ROLLBACK_FAILED",
        ):
            self.status = status

            with self.assertRaises(DeployError):
                self.rollback()

        self.assertFalse(self.rolled_back_stack())
        self.assertEqual(self.live, "4")

    def test_a_healthy_stack_without_the_alias_is_refused(self):
        with self.assertRaisesRegex(DeployError, "AutoPublishAlias"):
            self.rollback(template="Resources: {}\n")

    def test_the_first_version_has_nothing_before_it(self):
        self.live = "1"

        with self.assertRaisesRegex(DeployError, "no version before 1"):
            self.rollback()
