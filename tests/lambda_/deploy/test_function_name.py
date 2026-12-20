import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.core.rollout.operations import OperationContext

from apx_aws.lambda_.checks.permissions import PermissionsCheck
from apx_aws.lambda_.checks.stack import StackNameCheck
from apx_aws.lambda_.deploy.limits import function_name
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.lambda_.observe.labelling import StackLabelling
from apx_aws.shared.abc import Access
from apx_aws.shared.runtime import health, shell

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "stackin-api-prod"
region = "us-east-1"

[prod.deploy.parameters]
stack_name = "stackin-api-prod"
region = "us-east-1"
"""
TEMPLATE = """Resources:
  ApiFunction:
    Type: AWS::Serverless::Function
    Properties:
      AutoPublishAlias: live
"""


class FunctionNameTest(unittest.TestCase):
    def setUp(self):
        for patcher in (
            mock.patch.object(health, "get", lambda url: 200),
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
        self.names: list[str] = []
        self.alias = {"version": "3", "weights": {}}
        self.urls: list[str] = []

    def fake_run(self, args, cwd=None, env=None):
        key = " ".join(args[1:3])

        if "--function-name" in args:
            self.names.append(args[args.index("--function-name") + 1])

        for arg in args:
            if arg.startswith("Name=FunctionName,Value="):
                self.names.append(arg.split("=", 2)[2])

        if key == "lambda get-alias":
            return json.dumps({"FunctionVersion": self.alias["version"]})

        if key == "lambda update-alias":
            self.alias = {
                "version": args[args.index("--function-version") + 1],
                "weights": {},
            }

            return "{}"

        if key == "lambda list-versions-by-function":
            return json.dumps({"Versions": [{"Version": v} for v in ("1", "2", "3")]})

        if key == "lambda list-aliases":
            return json.dumps(
                {
                    "Aliases": [
                        {"Name": "live", "FunctionVersion": self.alias["version"]}
                    ]
                }
            )

        if key == "cloudwatch get-metric-statistics":
            return json.dumps({"Datapoints": [{"Sum": 0}]})

        if key == "cloudformation describe-stacks":
            return json.dumps(
                {
                    "Stacks": [
                        {
                            "StackStatus": "UPDATE_COMPLETE",
                            "Outputs": [
                                {"OutputKey": "ApiUrl", "OutputValue": "https://x"}
                            ],
                        }
                    ]
                }
            )

        return "{}"

    def deploy_ctx(self, stage="prod"):
        return Context(repo_root=self.root, stage=stage, next_version="1.2.0")

    def op_ctx(self):
        return OperationContext(
            app="acme/shop/orders",
            tag="v1.2.0",
            version="1.2.0",
            scope="prod",
            strategy="canary",
            deploy=self.deploy_ctx(),
        )

    def test_the_default_function_is_the_stack_with_the_api_suffix(self):
        spec = LambdaTarget().spec(self.deploy_ctx())

        self.assertEqual(spec.function, "stackin-api-prod-api")
        self.assertIsNone(spec.named_function)

    def test_an_explicit_function_is_taken_as_it_is(self):
        spec = LambdaTarget(function="stackin-api-prod").spec(self.deploy_ctx())

        self.assertEqual(spec.function, "stackin-api-prod")

    def test_a_scope_names_its_own_function(self):
        target = LambdaTarget(
            function="other", scopes={"prod": {"function": "stackin-api-prod"}}
        )

        self.assertEqual(target.spec(self.deploy_ctx()).function, "stackin-api-prod")
        self.assertEqual(target.spec(self.deploy_ctx("dev")).function, "other")

    def test_a_function_name_past_the_lambda_limit_is_refused(self):
        self.assertEqual(function_name("f" * 64), "f" * 64)

        with self.assertRaises(DeployError):
            function_name("f" * 65)

        spec = LambdaTarget(function="f" * 65).spec(self.deploy_ctx())
        check = StackNameCheck().run(spec)

        self.assertFalse(check.ok)
        self.assertIn("65 characters", check.detail)

    def test_the_stack_name_check_names_an_explicit_function(self):
        spec = LambdaTarget(function="stackin-api-prod").spec(self.deploy_ctx())

        self.assertEqual(
            StackNameCheck().run(spec).detail,
            "stackin-api-prod, function stackin-api-prod",
        )

    def test_every_alias_operation_acts_on_the_function_named_like_the_stack(self):
        ops = LambdaTarget(function="stackin-api-prod").operations()

        for step in (ops.status, ops.health, ops.shift, ops.rollback, ops.retire_old):
            self.assertTrue(step(self.op_ctx()).ok, step.__name__)

        self.assertTrue(self.names)
        self.assertEqual(set(self.names), {"stackin-api-prod"})

    def test_labelling_describes_the_named_function(self):
        target = LambdaTarget(function="stackin-api-prod", app="acme/shop/orders")
        ctx = self.deploy_ctx()
        ctx.env["AP_APP"] = "acme/shop/orders"
        spec = target.spec(ctx)

        with mock.patch.object(
            type(spec.args),
            "tags",
            new_callable=mock.PropertyMock,
            return_value=["x"],
        ):
            StackLabelling(spec, Access(None)).apply()

        self.assertEqual(self.names, ["stackin-api-prod"])

    def test_permissions_simulate_the_named_function_and_skip_the_overlay_role(self):
        spec = LambdaTarget(function="stackin-api-prod").spec(self.deploy_ctx())
        credentials = mock.Mock(
            identity={"Account": "1", "Arn": "arn:aws:sts::1:assumed-role/deploy/p"}
        )
        resources: list[str] = []

        def run(args, cwd=None, env=None):
            resources.extend(
                args[args.index("--resource-arns") + 1 : args.index("--output")]
            )

            return json.dumps({"EvaluationResults": []})

        with mock.patch.object(shell, "run", run):
            PermissionsCheck(Access(None), credentials).run(spec)

        self.assertIn("arn:aws:lambda:us-east-1:1:function:stackin-api-prod", resources)
        self.assertIn(
            "arn:aws:logs:us-east-1:1:log-group:/aws/lambda/stackin-api-prod",
            resources,
        )
        self.assertFalse(any("ApiFunctionRole" in r for r in resources))
