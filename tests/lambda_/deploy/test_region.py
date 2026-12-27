import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Check, Context

from apx_aws.lambda_.checks.credentials import RegionCheck
from apx_aws.lambda_.deploy.sam import SamCli
from apx_aws.lambda_.deploy.spec import REGION_ENV
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.lambda_.plugin import AwsLambdaPlugin
from apx_aws.shared.abc import Access
from apx_aws.shared.account import credentials
from apx_aws.shared.account.account import Connected
from apx_aws.shared.account.credentials import ConnectedAccount, with_region
from apx_aws.shared.naming.naming import Prefix
from apx_aws.shared.runtime import shell

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "eu-west-1"
"""
GRANTED = {
    "AWS_ACCESS_KEY_ID": "granted",
    "AWS_SECRET_ACCESS_KEY": "s",
    "AWS_SESSION_TOKEN": "t",
}


class RegionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict("os.environ", {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def spec(self, samconfig: bool = False, env: dict | None = None, **options):
        if samconfig:
            (self.root / "samconfig.toml").write_text(SAMCONFIG)

        ctx = Context(
            repo_root=self.root,
            branch="main",
            next_version="1.0.0",
            stage="dev",
            env=env or {},
        )

        return LambdaTarget(**options).spec(ctx)

    def test_the_target_option_wins_over_samconfig_and_the_connection(self):
        spec = self.spec(
            samconfig=True, env={REGION_ENV: "ap-south-1"}, region="us-west-2"
        )

        self.assertEqual(spec.region, "us-west-2")

    def test_samconfig_wins_over_the_connection_default(self):
        spec = self.spec(samconfig=True, env={REGION_ENV: "ap-south-1"})

        self.assertEqual(spec.region, "eu-west-1")

    def test_the_connection_default_is_the_last_resort(self):
        spec = self.spec(env={REGION_ENV: "ap-south-1"})

        self.assertEqual(spec.region, "ap-south-1")

    def test_a_blank_connection_default_resolves_nothing(self):
        self.assertIsNone(self.spec(env={REGION_ENV: "  "}).region)

    def test_nothing_resolves_without_a_file_or_an_option(self):
        self.assertIsNone(self.spec().region)


class RegionCheckTest(RegionTest):
    def test_it_fails_with_a_fix_naming_the_deploy_table(self):
        check = RegionCheck().run(self.spec())

        self.assertFalse(check.ok)
        self.assertEqual(check.severity, "error")
        self.assertIn('region = "<aws-region>"', check.fix)
        self.assertIn("[deploy]", check.fix)

    def test_it_passes_on_the_target_option(self):
        check = RegionCheck().run(self.spec(region="us-east-1"))

        self.assertTrue(check.ok)
        self.assertEqual(check.detail, "us-east-1")

    def test_it_passes_on_samconfig(self):
        self.assertTrue(RegionCheck().run(self.spec(samconfig=True)).ok)

    def test_it_passes_on_the_connection_default(self):
        self.assertTrue(RegionCheck().run(self.spec(env={REGION_ENV: "sa-east-1"})).ok)

    def test_readiness_stops_at_the_missing_region(self):
        (self.root / "template.yaml").write_text("Resources: {}\n")
        ctx = Context(
            repo_root=self.root,
            branch="main",
            next_version="1.0.0",
            stage="dev",
            env={"AP_AWS_LAMBDA_ROLE_ARN": "123456789012", "AP_APP": "org/proj/app"},
        )

        with mock.patch("apx_aws.lambda_.checks.tooling.ToolCheck.run") as tool:
            tool.return_value = Check("tool.x", True, "installed")
            checks = LambdaTarget().readiness(ctx)

        self.assertEqual(checks[-1].id, "aws.region")
        self.assertFalse(checks[-1].ok)


class RegionEnvTest(RegionTest):
    def test_the_resolved_region_reaches_the_tools_environment(self):
        self.assertEqual(
            with_region(GRANTED, "eu-west-1"),
            {**GRANTED, "AWS_DEFAULT_REGION": "eu-west-1", "AWS_REGION": "eu-west-1"},
        )

    def test_no_region_leaves_the_environment_alone(self):
        self.assertEqual(with_region(GRANTED, None), GRANTED)

    def test_a_connected_account_assumes_and_runs_in_the_resolved_region(self):
        spec = self.spec(env={REGION_ENV: "ap-south-1"})
        spec = replace(
            spec,
            connected=Connected(
                role="arn:aws:iam::123456789012:role/action-platform/ActionPlatformDeploy",
                naming=Prefix("ap-org--app-"),
            ),
        )

        with (
            mock.patch.object(credentials, "token_for", return_value="token"),
            mock.patch.object(
                credentials, "assume_role", return_value=GRANTED
            ) as assume,
        ):
            access = ConnectedAccount(Context(repo_root=self.root)).access(spec)

        self.assertEqual(assume.call_args.args[3], "ap-south-1")
        self.assertEqual(access.env["AWS_DEFAULT_REGION"], "ap-south-1")
        self.assertEqual(access.env["AWS_REGION"], "ap-south-1")

    def test_sam_deploy_gets_the_deploy_region_without_a_samconfig(self):
        spec = replace(
            self.spec(region="us-east-1"),
            connected=Connected(
                role="arn:aws:iam::123456789012:role/action-platform/ActionPlatformDeploy",
                naming=Prefix("ap-org--app-"),
            ),
        )
        calls: list[list[str]] = []

        with mock.patch.multiple(
            shell,
            run=lambda args, cwd=None, env=None: calls.append(args) or "",
            require=lambda tool, hint: ["sam"],
        ):
            SamCli(spec, Access(env={})).deploy()

        self.assertEqual(calls[0][calls[0].index("--region") + 1], "us-east-1")


class PluginOptionTest(unittest.TestCase):
    def test_the_connection_takes_an_optional_region(self):
        options = {o.key: o for o in AwsLambdaPlugin.options}

        self.assertEqual(set(options), {"role_arn", "region"})
        self.assertFalse(options["region"].required)
