import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context

from apx_aws.lambda_.checks import CapabilitiesCheck
from apx_aws.lambda_.sam import SamCli
from apx_aws.lambda_.target import LambdaTarget
from apx_aws.shared import shell
from apx_aws.shared.abc import Access

BASE = 'stack_name = "shop-dev"\nregion = "us-east-1"\n'
PLAIN = "Resources:\n  Api:\n    Type: AWS::Serverless::Function\n"
NAMED = (
    "Resources:\n  Role:\n    Type: AWS::IAM::Role\n    Properties:\n"
    "      RoleName: shop-role\n"
)
UNNAMED = "Resources:\n  Role:\n    Type: AWS::IAM::Role\n"


class DeployArgsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def spec(self, parameters: str = BASE, template: str = PLAIN):
        (self.root / "samconfig.toml").write_text(
            f"version = 0.1\n[default.deploy.parameters]\n{parameters}"
        )
        (self.root / "template.yaml").write_text(template)
        ctx = Context(
            repo_root=self.root, branch="main", next_version="1.0.0", stage="dev"
        )

        return LambdaTarget().spec(ctx)

    def deploy(self, spec) -> list[str]:
        calls: list[list[str]] = []

        with mock.patch.multiple(
            shell,
            run=lambda args, cwd=None, env=None: calls.append(args) or "",
            require=lambda tool, hint: ["sam"],
        ):
            SamCli(spec, Access(env={})).deploy()

        return calls[0]

    def test_deploy_defaults_to_iam_and_resolves_the_bucket(self):
        self.assertEqual(
            self.deploy(self.spec()),
            [
                "sam",
                "deploy",
                "--no-confirm-changeset",
                "--no-fail-on-empty-changeset",
                "--stack-name",
                "shop-dev",
                "--region",
                "us-east-1",
                "--capabilities",
                "CAPABILITY_IAM",
                "--resolve-s3",
                "--parameter-overrides",
                "Stage=dev",
            ],
        )

    def test_a_template_naming_iam_resources_adds_named_iam(self):
        args = self.deploy(self.spec(template=NAMED))

        self.assertEqual(
            args[args.index("--capabilities") :][:3],
            ["--capabilities", "CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"],
        )

    def test_a_samconfig_bucket_is_never_overridden(self):
        args = self.deploy(self.spec(BASE + 's3_bucket = "mine"\n'))

        self.assertNotIn("--resolve-s3", args)

    def test_a_samconfig_resolve_s3_is_never_overridden(self):
        args = self.deploy(self.spec(BASE + "resolve_s3 = true\n"))

        self.assertNotIn("--resolve-s3", args)

    def test_samconfig_capabilities_are_never_overridden(self):
        args = self.deploy(self.spec(BASE + 'capabilities = "CAPABILITY_NAMED_IAM"\n'))

        self.assertNotIn("--capabilities", args)


class CapabilitiesCheckTest(DeployArgsTest):
    def test_the_default_covers_a_template_without_iam_resources(self):
        check = CapabilitiesCheck().run(self.spec())

        self.assertTrue(check.ok)
        self.assertEqual(check.severity, "error")

    def test_the_default_covers_a_template_naming_iam_resources(self):
        self.assertTrue(CapabilitiesCheck().run(self.spec(template=NAMED)).ok)

    def test_samconfig_capabilities_that_cover_pass(self):
        spec = self.spec(BASE + 'capabilities = "CAPABILITY_IAM"\n', UNNAMED)

        self.assertTrue(CapabilitiesCheck().run(spec).ok)

    def test_samconfig_iam_misses_a_named_resource(self):
        spec = self.spec(BASE + 'capabilities = "CAPABILITY_IAM"\n', NAMED)
        check = CapabilitiesCheck().run(spec)

        self.assertFalse(check.ok)
        self.assertIn("CAPABILITY_NAMED_IAM", check.fix)

    def test_samconfig_capabilities_as_a_list_are_read(self):
        spec = self.spec(
            BASE + 'capabilities = ["CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"]\n', NAMED
        )

        self.assertTrue(CapabilitiesCheck().run(spec).ok)

    def test_samconfig_without_an_iam_capability_misses(self):
        spec = self.spec(BASE + 'capabilities = "CAPABILITY_AUTO_EXPAND"\n')

        self.assertFalse(CapabilitiesCheck().run(spec).ok)
