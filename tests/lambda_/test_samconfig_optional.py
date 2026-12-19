import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.lambda_.target import LambdaTarget
from apx_aws.shared.account import Connected
from apx_aws.shared.naming import Prefix


class SamconfigOptionalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        ctx = Context(
            repo_root=Path(self.tmp.name),
            branch="main",
            next_version="1.0.0",
            stage="production",
        )
        self.spec = LambdaTarget().spec(ctx)

    def connect(self):
        return replace(
            self.spec,
            connected=Connected(
                role="arn:aws:iam::123456789012:role/action-platform/ActionPlatformDeploy",
                naming=Prefix("ap-org--app-"),
            ),
        )

    def test_a_connected_account_names_its_stack_without_samconfig(self):
        self.assertEqual(self.connect().params, {})
        self.assertTrue(self.connect().stack.startswith("ap-org--app"))

    def test_a_machine_deploy_still_needs_samconfig(self):
        with self.assertRaises(DeployError) as raised:
            self.spec.params

        self.assertIn("samconfig.toml not found", str(raised.exception))
        self.assertIn("connect the AWS account", str(raised.exception))
