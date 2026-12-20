import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from samcli.lib.bootstrap.companion_stack.data_types import CompanionStack, ECRRepo
from samcli.yamlhelper import yaml_parse

from apx_aws.lambda_.checks.permissions import PermissionsCheck
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.abc import Access
from apx_aws.shared.account.account import Connected
from apx_aws.shared.naming.naming import Prefix
from apx_aws.shared.runtime import shell

ROLE = "arn:aws:iam::123456789012:role/action-platform/ActionPlatformDeploy"
CONNECT = (
    Path(__file__).resolve().parents[3]
    / "apx_aws"
    / "shared"
    / "connect"
    / "deploy.yaml"
)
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


class ImagePermissionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "shop"
        self.root.mkdir()

    def spec(self, template: str):
        (self.root / "template.yaml").write_text(template)
        ctx = Context(
            repo_root=self.root, branch="main", next_version="1.0.0", stage="dev"
        )
        spec = LambdaTarget(region="us-east-1").spec(ctx)

        return replace(
            spec, connected=Connected(role=ROLE, naming=Prefix("ap-acme--shop-"))
        )

    def simulate(self, spec, decision: str = "allowed"):
        calls: list[list[str]] = []

        def run(args, cwd=None, env=None):
            calls.append(list(args))
            actions = args[
                args.index("--action-names") + 1 : args.index("--resource-arns")
            ]
            rows = [
                {"EvalActionName": a, "EvalResourceName": "r", "EvalDecision": decision}
                for a in actions
            ]

            return json.dumps({"EvaluationResults": rows})

        credentials = mock.Mock(
            identity={
                "Account": "123456789012",
                "Arn": "arn:aws:sts::123456789012:assumed-role/ActionPlatformDeploy/p",
            }
        )

        with mock.patch.object(shell, "run", run):
            check = PermissionsCheck(Access(None), credentials).run(spec)

        return check, calls

    def actions(self, calls) -> list[str]:
        return [
            a
            for c in calls
            for a in c[c.index("--action-names") + 1 : c.index("--resource-arns")]
        ]

    def test_the_companion_stack_and_repositories_are_named_as_sam_names_them(self):
        spec = self.spec(IMAGE)
        companion = CompanionStack(spec.stack)
        repo = ECRRepo(companion, "ApiFunction", "ApiFunction")

        self.assertEqual(spec.args.companion_stack, companion.stack_name)
        self.assertTrue(repo.physical_id.startswith(spec.args.image_repositories[:-1]))
        self.assertTrue(spec.args.companion_stack.startswith("ap-acme--shop-"))

    def test_an_image_function_simulates_the_ecr_actions_with_the_companion_tag(self):
        check, calls = self.simulate(self.spec(IMAGE))
        actions = self.actions(calls)

        self.assertTrue(check.ok)

        for action in (
            "ecr:GetAuthorizationToken",
            "ecr:CreateRepository",
            "ecr:SetRepositoryPolicy",
            "ecr:PutImage",
        ):
            self.assertIn(action, actions)

        context = " ".join(calls[0])
        self.assertIn("aws:RequestTag/AwsSamCliCompanionStack", context)
        self.assertIn("aws:ResourceTag/AwsSamCliCompanionStack", context)

    def test_a_zip_only_template_simulates_no_ecr_action(self):
        _, calls = self.simulate(self.spec(ZIP))

        self.assertFalse(any(a.startswith("ecr:") for a in self.actions(calls)))
        self.assertNotIn("AwsSamCliCompanionStack", " ".join(sum(calls, [])))

    def test_an_old_connect_stack_is_told_exactly_what_to_rerun(self):
        check, _ = self.simulate(self.spec(IMAGE), decision="implicitDeny")

        self.assertFalse(check.ok)
        self.assertIn("ecr:PutImage", check.detail)
        self.assertIn("action-platform aws-lambda connect", check.fix)
        self.assertIn("AWS CloudShell", check.fix)


class ConnectStackTest(unittest.TestCase):
    def statements(self) -> dict[str, dict]:
        template = yaml_parse(CONNECT.read_text(encoding="utf-8"))
        role = template["Resources"]["DeployRole"]["Properties"]

        return {
            s["Sid"]: s
            for policy in role["Policies"]
            for s in policy["PolicyDocument"]["Statement"]
        }

    def test_the_deploy_role_can_create_and_push_only_its_own_repositories(self):
        statements = self.statements()
        prefix = "${aws:PrincipalTag/action-platform:prefix}*"

        self.assertEqual(statements["EcrLogin"]["Action"], "ecr:GetAuthorizationToken")
        self.assertEqual(
            statements["CreateRepositoriesForItsOwnStacks"]["Condition"]["StringLike"],
            {"aws:RequestTag/AwsSamCliCompanionStack": prefix},
        )
        self.assertEqual(
            statements["OwnRepositories"]["Condition"]["StringLike"],
            {"aws:ResourceTag/AwsSamCliCompanionStack": prefix},
        )
        self.assertIn("ecr:PutImage", statements["OwnRepositories"]["Action"])
        self.assertIn(
            "ecr:SetRepositoryPolicy", statements["OwnRepositories"]["Action"]
        )
