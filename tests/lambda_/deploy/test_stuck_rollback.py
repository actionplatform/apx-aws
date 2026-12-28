import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.lambda_.checks.stack import StackStateCheck
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.abc import Access
from apx_aws.shared.runtime import health, shell

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "us-east-1"
"""
STUCK = "UPDATE_ROLLBACK_FAILED"
REFUSED = "User is not authorized to perform: iam:PutRolePermissionsBoundary on resource: role x"


HANDED = """Parameters:
  ApApiUrl:
    Type: String
Resources:
  Api:
    Type: AWS::Lambda::Function
    Properties:
      Environment:
        Variables:
          AP_API_URL: !Ref ApApiUrl
"""


def resource(name: str, kind: str, status: str, reason: str = "") -> dict:
    return {
        "LogicalResourceId": name,
        "PhysicalResourceId": name.lower(),
        "ResourceType": kind,
        "ResourceStatus": status,
        "ResourceStatusReason": reason,
    }


ROLE = resource("ApiRole", "AWS::IAM::Role", "UPDATE_FAILED", REFUSED)
CANCELLED = resource(
    "Api", "AWS::Lambda::Function", "UPDATE_FAILED", "Resource update cancelled"
)
OTHER_ROLE = resource("JobRole", "AWS::IAM::Role", "UPDATE_FAILED", "Rate exceeded")


class StuckRollbackTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(health, "get", lambda url: 200))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        (self.root / "template.yaml").write_text("Resources: {}\n")
        self.ctx = Context(
            repo_root=self.root, branch="main", next_version="1.0.0", stage="dev"
        )
        self.calls: list[list[str]] = []
        self.status = STUCK
        self.resources = [ROLE, CANCELLED]
        self.refuse = ""
        self.live = ""

    def run_command(self, args, cwd=None, env=None):
        call = [Path(args[0]).name, *args[1:]]
        self.calls.append(call)
        action = call[2] if len(call) > 2 else ""

        if self.refuse and action == self.refuse:
            raise DeployError(f"aws cloudformation failed: {action}")

        if action == "describe-stacks":
            return json.dumps({"Stacks": [{"StackStatus": self.status}]})

        if action == "describe-stack-resources":
            return json.dumps({"StackResources": self.resources[:100]})

        if action == "list-stack-resources":
            return json.dumps({"StackResourceSummaries": self.resources})

        if action == "get-template":
            return json.dumps({"TemplateBody": self.live})

        if action == "wait":
            self.status = "UPDATE_ROLLBACK_COMPLETE"

        return "{}"

    def tools(self):
        return mock.patch.multiple(
            shell,
            run=self.run_command,
            require=lambda tool, hint: [f"/usr/bin/{tool}"],
        )

    def deploy(self):
        with self.tools():
            return LambdaTarget().deploy(self.ctx)

    def apply(self, template: str) -> list[str]:
        (self.root / "template.yaml").write_text(template)
        self.live = template

        with self.tools():
            LambdaTarget().apply_environment(self.ctx, {"AP_API_URL": "https://x"})

        return [call[2] for call in self.calls]

    def observed(self) -> dict:
        self.ctx.observed = True

        with self.tools():
            return {c.id: c for c in LambdaTarget().readiness(self.ctx)}

    def check(self):
        target = LambdaTarget()
        spec = target.spec(self.ctx)

        with self.tools():
            return StackStateCheck(target.parts(spec, Access(None)).stack).run(spec)

    def continued(self) -> list[list[str]]:
        return [call for call in self.calls if "continue-update-rollback" in call]

    def test_a_deploy_finishes_the_rollback_without_the_refused_roles(self):
        self.assertTrue(self.deploy().ok)

        call = self.continued()[0]
        skipped = call[call.index("--resources-to-skip") + 1 : call.index("--output")]
        actions = [c[:3] for c in self.calls]

        self.assertEqual(skipped, ["ApiRole"])
        self.assertLess(
            actions.index(["aws", "cloudformation", "wait"]),
            actions.index(["sam", "deploy", "--no-confirm-changeset"]),
        )

    def test_a_refused_role_after_the_first_hundred_resources_is_found(self):
        self.resources = [CANCELLED] * 120 + [ROLE]

        self.assertTrue(self.check().ok)
        self.assertTrue(self.deploy().ok)
        self.assertIn("ApiRole", self.continued()[0])

    def test_a_ci_deploy_finishes_the_rollback_before_the_update(self):
        actions = self.apply(HANDED)

        self.assertIn("ApiRole", self.continued()[0])
        self.assertLess(actions.index("wait"), actions.index("update-stack"))
        self.assertIn("describe-stacks", actions[actions.index("wait") :])

    def test_a_release_without_a_function_still_gets_the_rollback_finished(self):
        self.apply("Resources: {}\n")

        self.assertEqual(len(self.continued()), 1)

    def test_a_refused_release_leaves_the_rollback_as_it_is(self):
        with self.assertRaisesRegex(DeployError, "does not declare ApApiUrl"):
            self.apply("Resources:\n  Api:\n    Type: AWS::Lambda::Function\n")

        self.assertEqual(self.continued(), [])

    def test_any_other_stuck_rollback_is_left_alone(self):
        self.resources = [OTHER_ROLE, CANCELLED]
        self.deploy()

        self.assertEqual(self.continued(), [])

    def test_a_settled_stack_is_not_touched(self):
        self.status = "UPDATE_COMPLETE"
        self.deploy()

        self.assertEqual(self.continued(), [])

    def test_a_rollback_that_does_not_finish_stops_the_deploy(self):
        self.refuse = "wait"

        with self.assertRaises(DeployError):
            self.deploy()

        self.assertNotIn(["sam", "deploy"], [c[:2] for c in self.calls])

    def test_readiness_warns_and_lets_the_deploy_run(self):
        check = self.check()

        self.assertTrue(check.ok)
        self.assertEqual(check.severity, "warning")
        self.assertIn("ApiRole", check.detail)

    def test_readiness_of_an_observed_stack_says_how_to_finish_the_rollback(self):
        check = self.observed()["stack.state"]

        self.assertFalse(check.ok)
        self.assertNotIn("the deploy finishes", check.detail)
        self.assertIn("--stack-name shop-dev --resources-to-skip ApiRole", check.fix)
        self.assertEqual(self.continued(), [])

    def test_readiness_still_blocks_any_other_stuck_rollback(self):
        self.resources = [OTHER_ROLE]
        self.assertFalse(self.check().ok)

        self.refuse = "list-stack-resources"
        self.assertFalse(self.check().ok)


if __name__ == "__main__":
    unittest.main()
