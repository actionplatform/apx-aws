import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context

from apx_aws.lambda_.checks.credentials import CapabilitiesCheck
from apx_aws.lambda_.deploy.sam import SamCli
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.abc import Access
from apx_aws.shared.runtime import shell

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

    def test_samconfig_iam_gets_named_iam_added_for_a_named_resource(self):
        spec = self.spec(BASE + 'capabilities = "CAPABILITY_IAM"\n', NAMED)
        check = CapabilitiesCheck().run(spec)

        self.assertTrue(check.ok)
        self.assertIn("adds CAPABILITY_NAMED_IAM", check.detail)
        self.assertEqual(
            self.deploy(spec)[self.deploy(spec).index("--capabilities") :][:3],
            ["--capabilities", "CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"],
        )

    def test_samconfig_capabilities_as_a_list_are_read(self):
        spec = self.spec(
            BASE + 'capabilities = ["CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"]\n', NAMED
        )

        self.assertTrue(CapabilitiesCheck().run(spec).ok)

    def test_samconfig_without_an_iam_capability_gets_it_added(self):
        spec = self.spec(BASE + 'capabilities = "CAPABILITY_AUTO_EXPAND"\n')
        args = self.deploy(spec)

        self.assertTrue(CapabilitiesCheck().run(spec).ok)
        self.assertEqual(
            args[args.index("--capabilities") :][:3],
            ["--capabilities", "CAPABILITY_AUTO_EXPAND", "CAPABILITY_IAM"],
        )


class NoSamconfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name) / "shop"
        self.root.mkdir()
        self.addCleanup(self.tmp.cleanup)

    def deploy(
        self, template: str, built: str | None = None, samconfig: str | None = None
    ):
        (self.root / "template.yaml").write_text(template)

        if built is not None:
            path = self.root / ".aws-sam" / "build" / "template.yaml"
            path.parent.mkdir(parents=True)
            path.write_text(built)

        if samconfig is not None:
            (self.root / "samconfig.toml").write_text(
                f"version = 0.1\n[default.deploy.parameters]\n{samconfig}"
            )

        ctx = Context(
            repo_root=self.root, branch="main", next_version="1.0.0", stage="dev"
        )
        calls: list[list[str]] = []

        with mock.patch.multiple(
            shell,
            run=lambda args, cwd=None, env=None: calls.append(args) or "",
            require=lambda tool, hint: ["sam"],
        ):
            SamCli(LambdaTarget(region="us-east-1").spec(ctx), Access(env={})).deploy()

        return calls[0]

    def capabilities(self, args: list[str]) -> list[str]:
        if "--capabilities" not in args:
            return []

        found = []

        for arg in args[args.index("--capabilities") + 1 :]:
            if arg.startswith("--"):
                break

            found.append(arg)

        return found

    def test_no_samconfig_deploys_with_resolve_s3_and_derived_capabilities(self):
        args = self.deploy(PLAIN)

        self.assertIn("--resolve-s3", args)
        self.assertEqual(self.capabilities(args), ["CAPABILITY_IAM"])
        self.assertEqual(args[args.index("--stack-name") + 1], "shop-dev")
        self.assertNotIn("--config-env", args)
        self.assertNotIn("--config-file", args)
        self.assertNotIn("--resolve-image-repos", args)

    def test_a_named_iam_resource_needs_named_iam(self):
        args = self.deploy(NAMED)

        self.assertEqual(
            self.capabilities(args), ["CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"]
        )

    def test_a_macro_other_than_sam_needs_auto_expand(self):
        args = self.deploy(
            "Transform:\n  - AWS::Serverless-2016-10-31\n  - AWS::LanguageExtensions\n"
            + PLAIN
        )

        self.assertEqual(
            self.capabilities(args), ["CAPABILITY_IAM", "CAPABILITY_AUTO_EXPAND"]
        )

    def test_the_sam_transform_alone_needs_no_auto_expand(self):
        args = self.deploy("Transform: AWS::Serverless-2016-10-31\n" + PLAIN)

        self.assertEqual(self.capabilities(args), ["CAPABILITY_IAM"])

    def test_capabilities_come_from_the_built_template(self):
        args = self.deploy("Resources: {}\n", built=NAMED)

        self.assertEqual(
            self.capabilities(args), ["CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"]
        )

    def test_samconfig_values_win_without_duplicates(self):
        args = self.deploy(
            NAMED,
            samconfig='stack_name = "shop-dev"\nresolve_s3 = true\n'
            'capabilities = "CAPABILITY_NAMED_IAM"\n',
        )

        self.assertNotIn("--resolve-s3", args)
        self.assertNotIn("--capabilities", args)
        self.assertEqual(args[args.index("--stack-name") + 1], "shop-dev")

    def test_an_image_function_resolves_its_repositories(self):
        image = PLAIN + "    Properties:\n      PackageType: Image\n"
        args = self.deploy(image, built=image)

        self.assertIn("--resolve-s3", args)
        self.assertIn("--resolve-image-repos", args)

    def test_samconfig_image_repositories_win(self):
        image = PLAIN + "    Properties:\n      PackageType: Image\n"
        args = self.deploy(
            image,
            samconfig='stack_name = "shop-dev"\nimage_repositories = ["Api=1.dkr.ecr.us-east-1.amazonaws.com/api"]\n',
        )

        self.assertNotIn("--resolve-image-repos", args)
