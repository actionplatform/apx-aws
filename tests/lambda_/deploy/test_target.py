"""The target drives `aws` and `sam`; here both are fakes, so what is asserted is the sequence and the answers."""

import base64
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.core.scaffold.catalog import Matrix, with_plugin_clouds
from action_platform.plugins import Loaded, Plugins, PluginState, registry

from apx_aws.lambda_ import AwsLambdaPlugin
from apx_aws.lambda_.checks import template as checks_module
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.runtime import health, shell


def token(prefix: str) -> str:
    body = {
        "https://aws.amazon.com/tags": {
            "principal_tags": {"action-platform:prefix": [prefix]}
        }
    }
    encoded = base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip("=")

    return f"e30.{encoded}.sig"


SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "us-east-1"
[prod.deploy.parameters]
stack_name = "shop-prod"
region = "us-east-1"
"""


class LambdaTargetTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(health, "get", lambda url: 200)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        (self.root / "template.yaml").write_text("Resources: {}\n")
        self.calls: list[list[str]] = []
        self.addCleanup(self.tmp.cleanup)

    def fake(self, answers: dict[str, dict] | None = None):
        answers = answers or {}

        def run(args, cwd=None, env=None):
            self.calls.append([Path(args[0]).name, *args[1:]])
            key = " ".join(args[1:3])

            return json.dumps(answers.get(key, {}))

        return mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        )

    def ctx(self, stage="dev"):
        return Context(
            repo_root=self.root, branch="develop", next_version="1.2.0", stage=stage
        )

    def test_preflight_validates_and_deploy_builds_then_deploys_the_stage(self):
        target = LambdaTarget()

        with self.fake(
            {
                "cloudformation describe-stacks": {
                    "Stacks": [
                        {
                            "StackStatus": "UPDATE_COMPLETE",
                            "Outputs": [
                                {"OutputKey": "ApiUrl", "OutputValue": "https://x"}
                            ],
                        }
                    ]
                }
            }
        ):
            target.preflight(self.ctx())
            result = target.deploy(self.ctx("prod"))

        self.assertIn(["sam", "validate", "--lint"], self.calls)
        self.assertIn(["sam", "build"], self.calls)
        self.assertIn(
            [
                "sam",
                "deploy",
                "--no-confirm-changeset",
                "--no-fail-on-empty-changeset",
                "--stack-name",
                "shop-prod",
                "--config-env",
                "prod",
                "--region",
                "us-east-1",
                "--resolve-s3",
                "--parameter-overrides",
                "Stage=prod",
            ],
            self.calls,
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.url, "https://x")
        self.assertEqual(result.version, "1.2.0")

    def test_a_scope_mapped_under_deploy_scopes_picks_its_environment_and_stage(self):
        target = LambdaTarget(
            scopes={"prod-lambda": {"config_env": "prod", "stage": "prod"}}
        )

        spec = target.spec(self.ctx("prod-lambda"))

        self.assertEqual(spec.config_env, "prod")
        self.assertEqual(spec.stack, "shop-prod")
        self.assertIn("Stage=prod", spec.args.overrides[1])

    def test_lock_key_is_the_stack_name_of_the_scope(self):
        self.assertEqual(LambdaTarget().lock_key(self.ctx("dev")), "shop-dev")
        self.assertEqual(LambdaTarget().lock_key(self.ctx("prod")), "shop-prod")

    def test_lock_key_follows_a_scope_mapped_under_deploy_scopes(self):
        target = LambdaTarget(
            scopes={"prod-lambda": {"config_env": "prod", "stage": "prod"}}
        )

        self.assertEqual(target.lock_key(self.ctx("prod-lambda")), "shop-prod")

    def test_lock_key_is_none_when_the_stack_cannot_be_resolved(self):
        (self.root / "samconfig.toml").write_text("version = 0.1\n")

        self.assertIsNone(LambdaTarget().lock_key(self.ctx("dev")))

    def test_without_a_samconfig_the_lock_key_is_the_derived_stack(self):
        (self.root / "samconfig.toml").unlink()

        stack = LambdaTarget().lock_key(self.ctx("dev"))

        self.assertTrue(stack.endswith("-dev"))
        self.assertRegex(stack, r"^[A-Za-z][A-Za-z0-9-]*$")

    def test_a_scope_without_a_mapping_keeps_the_default_environment_and_stage(self):
        target = LambdaTarget(scopes={"prod-lambda": {"config_env": "prod"}})

        other = target.spec(self.ctx("dev"))
        partial = target.spec(self.ctx("prod-lambda"))

        self.assertEqual(other.config_env, "default")
        self.assertEqual(other.args.overrides[1], "Stage=dev")
        self.assertEqual(partial.args.overrides[1], "Stage=prod-lambda")

    def test_a_stack_left_in_rollback_complete_is_deleted_before_the_deploy(self):
        target = LambdaTarget()
        statuses = iter(["ROLLBACK_COMPLETE", "UPDATE_COMPLETE"])

        def run(args, cwd=None, env=None):
            self.calls.append([Path(args[0]).name, *args[1:]])
            key = " ".join(args[1:3])

            if key == "cloudformation describe-stacks":
                return json.dumps(
                    {
                        "Stacks": [
                            {
                                "StackStatus": next(statuses, "UPDATE_COMPLETE"),
                                "Outputs": [
                                    {"OutputKey": "ApiUrl", "OutputValue": "https://x"}
                                ],
                            }
                        ]
                    }
                )

            return "{}"

        with mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            result = target.deploy(self.ctx("dev"))

        names = [c[:3] for c in self.calls]
        self.assertIn(["aws", "cloudformation", "delete-stack"], names)
        self.assertIn(["aws", "cloudformation", "wait"], names)
        self.assertLess(
            names.index(["aws", "cloudformation", "delete-stack"]),
            names.index(["sam", "deploy", "--no-confirm-changeset"]),
        )
        self.assertTrue(result.ok)

    def test_a_stack_left_in_rollback_failed_is_deleted_before_the_deploy(self):
        target = LambdaTarget()
        statuses = iter(["ROLLBACK_FAILED", "UPDATE_COMPLETE"])

        def run(args, cwd=None, env=None):
            self.calls.append([Path(args[0]).name, *args[1:]])

            if " ".join(args[1:3]) == "cloudformation describe-stacks":
                return json.dumps(
                    {
                        "Stacks": [
                            {
                                "StackStatus": next(statuses, "UPDATE_COMPLETE"),
                                "Outputs": [],
                            }
                        ]
                    }
                )

            return "{}"

        with mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            target.deploy(self.ctx("dev"))

        self.assertIn(
            ["aws", "cloudformation", "delete-stack"], [c[:3] for c in self.calls]
        )

    def test_a_failed_deploy_names_the_resource_and_its_reason(self):
        events = {
            "StackEvents": [
                {
                    "LogicalResourceId": "shop-dev",
                    "ResourceType": "AWS::CloudFormation::Stack",
                    "ResourceStatus": "ROLLBACK_FAILED",
                    "ResourceStatusReason": "The following resource(s) failed to delete: [ApiFunctionRole].",
                },
                {
                    "LogicalResourceId": "ApiFunctionRole",
                    "ResourceType": "AWS::IAM::Role",
                    "ResourceStatus": "CREATE_FAILED",
                    "ResourceStatusReason": "not authorized to perform: iam:CreateRole",
                },
                {
                    "LogicalResourceId": "shop-dev",
                    "ResourceType": "AWS::CloudFormation::Stack",
                    "ResourceStatus": "CREATE_IN_PROGRESS",
                },
                {
                    "LogicalResourceId": "Old",
                    "ResourceType": "AWS::IAM::Role",
                    "ResourceStatus": "CREATE_FAILED",
                    "ResourceStatusReason": "an earlier operation",
                },
            ]
        }

        def run(args, cwd=None, env=None):
            self.calls.append([Path(args[0]).name, *args[1:]])

            if args[1:3] == ["deploy", "--no-confirm-changeset"]:
                raise DeployError(
                    "sam deploy failed: Waiter StackCreateComplete failed"
                )

            if " ".join(args[1:3]) == "cloudformation describe-stack-events":
                return json.dumps(events)

            return "{}"

        with mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            result = LambdaTarget().deploy(self.ctx("dev"))

        self.assertFalse(result.ok)
        self.assertEqual(
            result.error,
            "ApiFunctionRole CREATE_FAILED: not authorized to perform: iam:CreateRole",
        )

    def test_a_function_that_never_answers_fails_the_deploy(self):
        stacks = {
            "cloudformation describe-stacks": {
                "Stacks": [
                    {
                        "StackStatus": "UPDATE_COMPLETE",
                        "Outputs": [
                            {"OutputKey": "ApiUrl", "OutputValue": "https://x"}
                        ],
                    }
                ]
            }
        }

        with (
            self.fake(stacks),
            mock.patch.object(health, "get", lambda url: 502),
            mock.patch.object(health, "PAUSE", 0),
        ):
            result = LambdaTarget().deploy(self.ctx("dev"))
            skipped = LambdaTarget(health="").deploy(self.ctx("dev"))

        self.assertFalse(result.ok)
        self.assertIn("https://x/health answered 502", result.error)
        self.assertTrue(skipped.ok)

    def test_a_healthy_stack_is_left_alone(self):
        target = LambdaTarget()

        with self.fake(
            {
                "cloudformation describe-stacks": {
                    "Stacks": [{"StackStatus": "UPDATE_COMPLETE", "Outputs": []}]
                }
            }
        ):
            target.deploy(self.ctx("dev"))

        self.assertNotIn(
            ["aws", "cloudformation", "delete-stack"], [c[:3] for c in self.calls]
        )

    def test_readiness_reports_credentials_state_permissions_and_template(self):
        (self.root / "template.yaml").write_text(
            "Resources:\n  Fn:\n    Properties:\n      Layers:\n"
            "        - !Sub arn:aws:lambda:${AWS::Region}:753240598075:layer:LambdaAdapterLayerArm64:25\n"
        )
        target = LambdaTarget(region="us-east-1")
        simulated: list[list[str]] = []

        def run(args, cwd=None, env=None):
            self.calls.append([Path(args[0]).name, *args[1:]])
            key = " ".join(args[1:3])

            if key == "sts assume-role-with-web-identity":
                return json.dumps(
                    {
                        "Credentials": {
                            "AccessKeyId": "A",
                            "SecretAccessKey": "s",
                            "SessionToken": "t",
                        }
                    }
                )

            if key == "sts get-caller-identity":
                return json.dumps(
                    {"Account": "1", "Arn": "arn:aws:sts::1:assumed-role/ap-deploy-x/p"}
                )

            if key == "cloudformation describe-stacks":
                return json.dumps({"Stacks": [{"StackStatus": "UPDATE_COMPLETE"}]})

            if key == "iam simulate-principal-policy":
                simulated.append(args)
                actions = args[
                    args.index("--action-names") + 1 : args.index("--resource-arns")
                ]
                resources = args[
                    args.index("--resource-arns") + 1 : args.index("--output")
                ]

                return json.dumps(
                    {
                        "EvaluationResults": [
                            {
                                "EvalActionName": a,
                                "EvalResourceName": r,
                                "EvalDecision": "implicitDeny"
                                if a == "lambda:GetLayerVersion"
                                else "allowed",
                            }
                            for a in actions
                            for r in resources
                        ]
                    }
                )

            return "{}"

        with mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            ctx = self.ctx("prod")
            ctx.env.update(
                {
                    "AP_AWS_LAMBDA_ROLE_ARN": "arn:aws:iam::1:role/action-platform/ActionPlatformDeploy",
                    "AP_APP": "acme/x/y",
                }
            )
            ctx.identity = lambda aud: "jwt"
            checks = {c.id: c for c in target.readiness(ctx)}

        self.assertTrue(checks["aws.credentials"].ok)
        self.assertEqual(checks["stack.name"].detail, "ap-acme--y--prod")
        self.assertTrue(checks["stack.state"].ok)
        self.assertFalse(checks["aws.permissions"].ok)
        self.assertIn("lambda:GetLayerVersion", checks["aws.permissions"].detail)
        self.assertIn("LambdaAdapterLayerArm64:25", checks["aws.permissions"].detail)
        self.assertTrue(checks["template.valid"].ok)
        self.assertNotIn(["sam", "build"], [c[:2] for c in self.calls])

    def test_readiness_flags_a_stack_with_an_operation_in_progress(self):
        target = LambdaTarget(region="us-east-1")

        with self.fake(
            {
                "sts get-caller-identity": {
                    "Account": "1",
                    "Arn": "arn:aws:iam::1:user/me",
                },
                "cloudformation describe-stacks": {
                    "Stacks": [{"StackStatus": "UPDATE_IN_PROGRESS"}]
                },
            }
        ):
            checks = {c.id: c for c in target.readiness(self.ctx("dev"))}

        self.assertFalse(checks["stack.state"].ok)
        self.assertIn("UPDATE_IN_PROGRESS", checks["stack.state"].detail)
        self.assertNotIn("aws.permissions", checks)

    def test_readiness_without_credentials_stops_there(self):
        target = LambdaTarget(region="us-east-1")

        def run(args, cwd=None, env=None):
            if " ".join(args[1:3]) == "sts get-caller-identity":
                raise DeployError("aws sts failed: Unable to locate credentials")

            return "{}"

        with mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            checks = target.readiness(self.ctx("dev"))

        self.assertEqual(checks[-1].id, "aws.credentials")
        self.assertFalse(checks[-1].ok)

    def test_readiness_of_an_observed_stack_without_credentials_checks_only_the_template(
        self,
    ):
        target = LambdaTarget(region="us-east-1")

        def run(args, cwd=None, env=None):
            self.calls.append([Path(args[0]).name, *args[1:]])

            if " ".join(args[1:3]) == "sts get-caller-identity":
                raise DeployError("aws sts failed: Unable to locate credentials")

            return "{}"

        ctx = self.ctx("dev")
        ctx.observed = True

        with mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            checks = {c.id: c for c in target.readiness(ctx)}

        self.assertNotIn("aws.credentials", checks)
        self.assertNotIn("aws.permissions", checks)
        self.assertNotIn("stack.state", checks)
        self.assertTrue(checks["template.valid"].ok)
        self.assertNotIn(
            ["aws", "cloudformation", "describe-stacks"], [c[:3] for c in self.calls]
        )

    def test_readiness_of_an_observed_stack_reads_its_state_but_not_permissions(self):
        target = LambdaTarget(region="us-east-1")
        ctx = self.ctx("dev")
        ctx.observed = True

        with self.fake(
            {
                "sts get-caller-identity": {
                    "Account": "1",
                    "Arn": "arn:aws:sts::1:assumed-role/ap-deploy-x/p",
                },
                "cloudformation describe-stacks": {
                    "Stacks": [{"StackStatus": "UPDATE_ROLLBACK_FAILED"}]
                },
            }
        ):
            checks = {c.id: c for c in target.readiness(ctx)}

        self.assertNotIn("aws.credentials", checks)
        self.assertNotIn("aws.permissions", checks)
        self.assertFalse(checks["stack.state"].ok)
        self.assertTrue(checks["template.valid"].ok)
        self.assertNotIn(
            ["aws", "iam", "simulate-principal-policy"], [c[:3] for c in self.calls]
        )

    def test_diagnose_reads_the_stack(self):
        with self.fake(
            {
                "cloudformation describe-stacks": {
                    "Stacks": [{"StackStatus": "ROLLBACK_COMPLETE", "Outputs": []}]
                }
            }
        ):
            d = LambdaTarget().diagnose(self.ctx())

        self.assertFalse(d.ok)
        self.assertEqual(d.status, "ROLLBACK_COMPLETE")
        self.assertEqual(d.details["stack"], "shop-dev")
        self.assertEqual(d.details["domains"], "")
        self.assertEqual(d.details["resources"], "")

    def test_diagnose_names_the_resource_types_deleting_the_stack_removes(self):
        with self.fake(
            {
                "cloudformation describe-stacks": {
                    "Stacks": [{"StackStatus": "UPDATE_COMPLETE", "Outputs": []}]
                },
                "cloudformation list-stack-resources": {
                    "StackResourceSummaries": [
                        {"ResourceType": "AWS::Lambda::Function"},
                        {"ResourceType": "AWS::DynamoDB::Table"},
                        {"ResourceType": "AWS::Lambda::Function"},
                        {"ResourceType": "AWS::IAM::Role"},
                    ]
                },
            }
        ):
            d = LambdaTarget().diagnose(self.ctx())

        self.assertEqual(
            d.details["resources"],
            "AWS::DynamoDB::Table,AWS::IAM::Role,AWS::Lambda::Function",
        )

    def test_diagnose_names_the_custom_domains_the_stack_owns(self):
        with self.fake(
            {
                "cloudformation describe-stacks": {
                    "Stacks": [{"StackStatus": "UPDATE_COMPLETE", "Outputs": []}]
                },
                "cloudformation list-stack-resources": {
                    "StackResourceSummaries": [
                        {
                            "ResourceType": "AWS::ApiGatewayV2::DomainName",
                            "PhysicalResourceId": "api.example.com",
                        },
                        {
                            "ResourceType": "AWS::ApiGateway::DomainName",
                            "PhysicalResourceId": "rest.example.com",
                        },
                        {
                            "ResourceType": "AWS::ApiGatewayV2::ApiMapping",
                            "PhysicalResourceId": "m1",
                        },
                    ]
                },
            }
        ):
            d = LambdaTarget().diagnose(self.ctx())

        self.assertEqual(d.details["domains"], "api.example.com,rest.example.com")
        self.assertIn(
            [
                "aws",
                "cloudformation",
                "list-stack-resources",
                "--stack-name",
                "shop-dev",
            ],
            [c[:5] for c in self.calls],
        )

    def test_a_missing_stack_reports_no_domains(self):
        def run(args, cwd=None, env=None):
            raise DeployError("Stack with id shop-dev does not exist")

        with mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            d = LambdaTarget().diagnose(self.ctx())

        self.assertEqual(d.status, "missing")
        self.assertNotIn("domains", d.details)
        self.assertNotIn("resources", d.details)

    def test_without_the_overlay_it_says_so(self):
        (self.root / "template.yaml").unlink()

        with self.fake(), self.assertRaises(DeployError) as caught:
            LambdaTarget().preflight(self.ctx())

        self.assertIn("overlay", str(caught.exception))


class Remote:
    """The release as a code host answers it: nothing on disk."""

    def __init__(self, files: dict[str, str]) -> None:
        self.files = files

    def exists(self, path: str) -> bool:
        return path in self.files

    def read_text(self, path: str) -> str | None:
        return self.files.get(path)


class FilesTest(unittest.TestCase):
    def test_readiness_reads_the_release_through_ctx_files(self):
        ctx = Context(
            repo_root=Path("/nonexistent/release"), next_version="1.2.0", stage="dev"
        )
        ctx.files = Remote(
            {"samconfig.toml": SAMCONFIG, "template.yaml": "Resources: {}\n"}
        )
        validated: list[str] = []

        def run(args, cwd=None, env=None):
            if args[1:3] == ["validate", "--lint"]:
                validated.append((Path(cwd) / "template.yaml").read_text())

            if " ".join(args[1:3]) == "sts get-caller-identity":
                return json.dumps({"Account": "1", "Arn": "arn:aws:iam::1:user/u"})

            return "{}"

        with mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            checks = {c.id: c for c in LambdaTarget(region="us-east-1").readiness(ctx)}

        self.assertTrue(checks["template.present"].ok)
        self.assertEqual(checks["stack.name"].detail, "shop-dev")
        self.assertTrue(checks["template.valid"].ok)
        self.assertEqual(validated, ["Resources: {}\n"])

    def test_a_release_without_template_yaml_stops_at_the_overlay(self):
        ctx = Context(repo_root=Path("/nonexistent/release"), stage="dev")
        ctx.files = Remote({"samconfig.toml": SAMCONFIG})

        with mock.patch.multiple(
            shell, run=lambda *a, **k: "{}", require=lambda tool, hint: [tool]
        ):
            checks = {c.id: c for c in LambdaTarget().readiness(ctx)}

        self.assertFalse(checks["template.present"].ok)


class UnsupportedTemplateTest(unittest.TestCase):
    REASON = "gRPC needs HTTP/2 on its own port; aws/lambda behind API Gateway HTTP API serves HTTP/1.1 only — use docker"

    def release(self, template: str) -> Context:
        ctx = Context(
            repo_root=Path("/nonexistent/release"),
            stage="dev",
            configuration={
                "project": {"type": "web", "stack": "go", "template": template}
            },
        )
        ctx.files = Remote(
            {"samconfig.toml": SAMCONFIG, "template.yaml": "Resources: {}\n"}
        )

        return ctx

    def test_readiness_stops_at_a_template_the_overlay_excludes(self):
        with mock.patch.multiple(
            shell, run=lambda *a, **k: "{}", require=lambda tool, hint: [tool]
        ):
            checks = {c.id: c for c in LambdaTarget().readiness(self.release("grpc"))}

        self.assertFalse(checks["template.supported"].ok)
        self.assertEqual(checks["template.supported"].detail, self.REASON)
        self.assertNotIn("template.present", checks)

    def test_readiness_passes_a_template_the_overlay_does_not_exclude(self):
        with mock.patch.multiple(
            shell, run=lambda *a, **k: "{}", require=lambda tool, hint: [tool]
        ):
            checks = {c.id: c for c in LambdaTarget().readiness(self.release("gin"))}

        self.assertTrue(checks["template.supported"].ok)
        self.assertTrue(checks["template.present"].ok)

    def test_preflight_refuses_with_the_reason(self):
        with (
            mock.patch.multiple(shell, require=lambda tool, hint: [tool]),
            self.assertRaises(DeployError) as caught,
        ):
            LambdaTarget().preflight(self.release("grpc"))

        self.assertEqual(str(caught.exception), self.REASON)

    def ruby(self) -> Context:
        ctx = Context(
            repo_root=Path("/nonexistent/release"),
            stage="dev",
            configuration={
                "project": {
                    "type": "web",
                    "stack": "ruby",
                    "template": "sinatra",
                    "language": "ruby",
                }
            },
        )
        ctx.files = Remote(
            {"samconfig.toml": SAMCONFIG, "template.yaml": "Resources: {}\n"}
        )

        return ctx

    def test_readiness_refuses_a_ruby_app(self):
        with mock.patch.multiple(
            shell, run=lambda *a, **k: "{}", require=lambda tool, hint: [tool]
        ):
            checks = {c.id: c for c in LambdaTarget().readiness(self.ruby())}

        supported = checks["template.supported"]
        self.assertFalse(supported.ok)
        self.assertTrue(supported.blocking)
        self.assertIn("does not run Ruby", supported.detail)
        self.assertIn("glibc", supported.detail)
        self.assertEqual(supported.fix, "deploy this app with docker")
        self.assertNotIn("template.present", checks)

    def test_preflight_refuses_a_ruby_app(self):
        with (
            mock.patch.multiple(shell, require=lambda tool, hint: [tool]),
            self.assertRaises(DeployError) as caught,
        ):
            LambdaTarget().preflight(self.ruby())

        self.assertIn("does not run Ruby", str(caught.exception))

    def test_the_index_leaves_ruby_out(self):
        index = json.loads((checks_module.INDEX).read_text(encoding="utf-8"))

        self.assertNotIn("ruby", index["clouds"][0]["languages"])

    def test_the_index_declares_the_exclusion(self):
        index = json.loads((checks_module.INDEX).read_text(encoding="utf-8"))

        self.assertEqual(
            index["clouds"][0]["excludes"],
            [{"template": "web/go/grpc", "reason": self.REASON}],
        )


class PluginTest(unittest.TestCase):
    def test_overlays_and_tools(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        plugins = Plugins(
            [Loaded(AwsLambdaPlugin(), "apx-aws", "0.1.0")],
            PluginState(file=Path(tmp.name) / "p.json"),
        )
        registry._current = plugins
        self.addCleanup(registry.reset)

        merged = with_plugin_clouds(
            Matrix.from_dict({"clouds": [{"id": "aws/lambda", "description": "old"}]})
        )

        self.assertEqual({c.name for c in merged.clouds}, {"aws/lambda"})
        self.assertEqual(merged.cloud("aws/lambda").source, "aws-lambda")
        self.assertTrue(
            (
                merged.cloud("aws/lambda").root / "cloud/aws/lambda/cookiecutter.json"
            ).exists()
        )

        import asyncio

        from action_platform.mcp import server

        names = {t.name for t in asyncio.run(server.build().list_tools())}

        self.assertLessEqual({"aws_lambda_stacks", "aws_lambda_functions"}, names)


class PartsTest(unittest.TestCase):
    def test_one_responsibility_is_swapped_without_touching_the_rest(self):
        from dataclasses import replace as swap

        from apx_aws.lambda_.abc import Sam

        class Recorded(Sam):
            def __init__(self):
                self.done = []

            def build(self):
                self.done.append("build")

            def deploy(self, parameters=None):
                self.done.append("deploy")

            def delete(self):
                self.done.append("delete")

            def validate(self):
                self.done.append("validate")

        recorded = Recorded()

        class Target(LambdaTarget):
            def parts(self, spec, access):
                return swap(super().parts(spec, access), sam=recorded)

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "samconfig.toml").write_text(SAMCONFIG)
            (root / "template.yaml").write_text("Resources: {}\n")
            ctx = Context(repo_root=root, stage="dev", next_version="1.0.0")

            with mock.patch.multiple(
                shell,
                run=lambda args, cwd=None, env=None: "{}",
                require=lambda t, h: [f"/usr/bin/{t}"],
            ):
                result = Target().deploy(ctx)

        self.assertTrue(result.ok)
        self.assertEqual(recorded.done, ["build", "deploy"])


def sample_token(sub="org:acme:project:check:app:connection"):
    import base64

    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    payload = {
        "sub": sub,
        "https://aws.amazon.com/tags": {
            "principal_tags": {"action-platform:prefix": ["ap-acme-check-connection"]}
        },
    }

    return f"{part({'alg': 'RS256'})}.{part(payload)}.sig"
