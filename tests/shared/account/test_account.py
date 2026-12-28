"""The connected account, the assumed role, the environment and the shell the targets share."""

import base64
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.lambda_ import AwsLambdaPlugin
from apx_aws.lambda_.deploy.spec import PARAMETERS
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.account.connect import template_of
from apx_aws.shared.naming.grants import LAMBDA, Grant
from apx_aws.shared.naming.installation import key_of
from apx_aws.shared.runtime import shell


def token(prefix: str) -> str:
    body = {
        "https://aws.amazon.com/tags": {
            "principal_tags": {"action-platform:prefix": [prefix]}
        }
    }
    encoded = base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip("=")

    return f"e30.{encoded}.sig"


REFUSED = "sts assume-role-with-web-identity failed: An error occurred (AccessDenied) when calling the AssumeRoleWithWebIdentity operation: Not authorized to perform sts:AssumeRoleWithWebIdentity"

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "us-east-1"
[prod.deploy.parameters]
stack_name = "shop-prod"
region = "us-east-1"
"""


ISSUER = "https://platform.example.com"
KEY = key_of(ISSUER)


def sample_token(sub="org:acme:project:check:app:connection"):
    import base64

    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    payload = {
        "sub": sub,
        "iss": ISSUER,
        "https://aws.amazon.com/tags": {
            "principal_tags": {"action-platform:prefix": ["ap-acme-check-connection"]}
        },
    }

    return f"{part({'alg': 'RS256'})}.{part(payload)}.sig"


class AssumeRoleTest(unittest.TestCase):
    def test_role_arn_turns_the_platform_token_into_temporary_credentials(self):
        calls: list[list[str]] = []

        def run(args, cwd=None, env=None):
            calls.append([Path(args[0]).name, *args[1:]])
            if args[1:3] == ["sts", "assume-role-with-web-identity"]:
                return json.dumps(
                    {
                        "Credentials": {
                            "AccessKeyId": "AKIA",
                            "SecretAccessKey": "s",
                            "SessionToken": "t",
                        }
                    }
                )
            return json.dumps(
                {"Stacks": [{"StackStatus": "UPDATE_COMPLETE", "Outputs": []}]}
            )

        ctx = Context(repo_root=Path("."), identity=lambda aud: f"jwt-for-{aud}")

        with mock.patch.multiple(
            shell, run=run, require=lambda t, h: [f"/usr/bin/{t}"]
        ):
            env = LambdaTarget(
                role_arn="arn:aws:iam::1:role/deploy", region="us-east-1"
            ).env(ctx)

        self.assertEqual(env["AWS_ACCESS_KEY_ID"], "AKIA")
        self.assertEqual(env["AWS_SESSION_TOKEN"], "t")
        sts = next(
            c for c in calls if c[1:3] == ["sts", "assume-role-with-web-identity"]
        )
        self.assertIn("jwt-for-sts.amazonaws.com", sts)
        self.assertIn("arn:aws:iam::1:role/deploy", sts)

    def test_without_an_issuer_or_a_login_it_says_so(self):
        with (
            mock.patch.object(shell, "require", lambda t, h: "/usr/bin/aws"),
            mock.patch.dict("os.environ", {"AP_HOME": "/nonexistent"}, clear=False),
        ):
            with self.assertRaises(DeployError) as caught:
                LambdaTarget(role_arn="arn:aws:iam::1:role/deploy").env(
                    Context(repo_root=Path("."))
                )

        self.assertIn("log in", str(caught.exception))


class ConnectedAccountTest(unittest.TestCase):
    ROLE = "arn:aws:iam::123456789012:role/action-platform/ActionPlatformDeploy"
    BOUNDARY = (
        "arn:aws:iam::123456789012:policy/action-platform/ActionPlatformAppBoundary"
    )

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "samconfig.toml").write_text(
            SAMCONFIG.replace(
                'stack_name = "shop-dev"',
                'stack_name = "shop-dev"\n'
                'parameter_overrides = "Stage=dev DomainName="\n'
                'tags = "Project=shop Environment=dev"',
            )
        )
        (self.root / "template.yaml").write_text(
            "Parameters:\n  PermissionsBoundaryArn:\n    Type: String\n"
            "  RolePath:\n    Type: String\n"
        )
        self.calls: list[list[str]] = []
        self.status = "UPDATE_COMPLETE"
        self.addCleanup(self.tmp.cleanup)

    def run_fake(self, args, cwd=None, env=None):
        self.calls.append([Path(args[0]).name, *args[1:]])
        key = " ".join(args[1:3])

        if key == "sts assume-role-with-web-identity":
            return json.dumps(
                {
                    "Credentials": {
                        "AccessKeyId": "AKIA",
                        "SecretAccessKey": "s",
                        "SessionToken": "t",
                    }
                }
            )

        if key == "sts get-caller-identity":
            return json.dumps(
                {
                    "Account": "123456789012",
                    "Arn": "arn:aws:sts::123456789012:assumed-role/ActionPlatformDeploy/action-platform",
                }
            )

        if key == "cloudformation describe-stacks":
            return json.dumps({"Stacks": [{"StackStatus": self.status}]})

        if key == "iam simulate-principal-policy":
            return json.dumps({"EvaluationResults": []})

        return "{}"

    def ctx(self, app="acme/shop/orders", tagged=None):
        env = {"AP_AWS_LAMBDA_ROLE_ARN": self.ROLE}

        if app is not None:
            env["AP_APP"] = app

        return Context(
            repo_root=self.root,
            stage="dev",
            next_version="1.4.0",
            env=env,
            identity=(lambda aud: token(tagged))
            if tagged
            else (lambda aud: f"jwt-for-{aud}"),
        )

    def patched(self):
        return mock.patch.multiple(
            shell, run=self.run_fake, require=lambda t, h: [f"/usr/bin/{t}"]
        )

    def test_a_deploy_assumes_the_deploy_role_and_stays_inside_the_app(self):
        with self.patched():
            LambdaTarget().deploy(self.ctx())

        sts = next(
            c for c in self.calls if c[1:3] == ["sts", "assume-role-with-web-identity"]
        )
        self.assertIn(self.ROLE, sts)
        self.assertIn("jwt-for-sts.amazonaws.com", sts)
        deploy = next(c for c in self.calls if c[:2] == ["sam", "deploy"])
        self.assertEqual(
            deploy[deploy.index("--stack-name") + 1], "ap-acme--orders--dev"
        )
        self.assertEqual(
            deploy[deploy.index("--parameter-overrides") + 1],
            f"DomainName= Stage=dev PermissionsBoundaryArn={self.BOUNDARY}"
            " RolePath=/action-platform/ap-acme--orders-/",
        )
        self.assertEqual(
            deploy[deploy.index("--tags") + 1],
            "Project=shop Environment=dev Name=ap-acme--orders--dev"
            " action-platform:managed-by=action-platform action-platform:release=1.4.0"
            " action-platform:scope=dev action-platform:organization=acme"
            " action-platform:project=shop action-platform:app=orders"
            " action-platform:prefix=ap-acme--orders-",
        )

    def test_a_refused_role_gives_way_to_the_installations_own_and_its_boundary(self):
        ctx = self.ctx()
        ctx.env["AP_AWS_LAMBDA_ROLE_ARN"] = "123456789012"
        own = f"{self.ROLE}-{KEY}"

        def run(args, cwd=None, env=None):
            if self.ROLE in args and "assume-role-with-web-identity" in args:
                raise DeployError(REFUSED)

            return self.run_fake(args, cwd, env)

        body = json.dumps({"iss": ISSUER}).encode()
        encoded = base64.urlsafe_b64encode(body).decode().rstrip("=")
        ctx.identity = lambda aud: f"e30.{encoded}.sig"

        with mock.patch.multiple(
            shell, run=run, require=lambda t, h: [f"/usr/bin/{t}"]
        ):
            LambdaTarget().deploy(ctx)
            checks = {c.id: c for c in LambdaTarget().readiness(ctx)}

        deploy = next(c for c in self.calls if c[:2] == ["sam", "deploy"])
        self.assertIn(
            f"PermissionsBoundaryArn={self.BOUNDARY}-{KEY} ",
            deploy[deploy.index("--parameter-overrides") + 1],
        )
        self.assertIn(own, checks["aws.permissions"].detail)

    def test_the_stack_is_named_after_the_scope(self):
        ctx = self.ctx()
        ctx.stage = "production"

        with self.patched():
            LambdaTarget().deploy(ctx)

        deploy = next(c for c in self.calls if c[:2] == ["sam", "deploy"])
        self.assertEqual(
            deploy[deploy.index("--stack-name") + 1],
            "ap-acme--orders--production",
        )

    def test_a_stack_made_before_keeps_its_name_and_its_prefix(self):
        prefix = "ap-actionplatform-playground-playground-web-we-3b2cd3"
        ctx = self.ctx(
            "actionplatform-playground/playground-web/web-python-flask", tagged=prefix
        )
        ctx.stage = "test"

        with self.patched():
            LambdaTarget().deploy(ctx)

        deploy = next(c for c in self.calls if c[:2] == ["sam", "deploy"])
        stack = deploy[deploy.index("--stack-name") + 1]
        spec = LambdaTarget().spec(ctx)
        self.assertEqual(stack, f"{prefix}-test")
        self.assertEqual(spec.function, f"{prefix}-test-api")
        self.assertLessEqual(len(spec.function), 64)
        self.assertIn(
            f"RolePath=/action-platform/{prefix}/",
            deploy[deploy.index("--parameter-overrides") + 1],
        )
        self.assertIn(
            f"action-platform:prefix={prefix}", deploy[deploy.index("--tags") + 1]
        )

    def test_a_stack_made_before_keeps_the_name_fitted_at_below_and_above_the_limit(
        self,
    ):
        head = "ap-acme-shop-"
        cases = {
            "below": ("a" * (53 - len(head)), "dev"),
            "at": ("a" * (53 - len(head)), "s" * (60 - 54)),
            "above": ("a" * (53 - len(head)), "s" * (60 - 53)),
            "long scope": ("orders", "s" * 80),
        }
        specs = {}

        for name, (app, scope) in cases.items():
            ctx = self.ctx(f"acme/shop/{app}", tagged=f"{head}{app}")
            ctx.stage = scope
            specs[name] = LambdaTarget().spec(ctx)

        self.assertEqual(specs["below"].stack, f"{head}{'a' * 40}-dev")
        self.assertEqual(specs["at"].stack, f"{head}{'a' * 40}-ssssss")
        self.assertEqual(len(specs["at"].function), 64)
        self.assertEqual(len(specs["above"].function), 64)
        self.assertNotIn("sssssss", specs["above"].stack)

        for spec in specs.values():
            self.assertLessEqual(len(spec.function), 64)
            self.assertTrue(spec.stack.startswith(f"{spec.connected.prefix}-"))

    def test_rollback_and_delete_reach_the_stack_the_deploy_named(self):
        ctx = self.ctx(
            "actionplatform-playground/playground-web/web-python-flask",
            tagged="ap-actionplatform-playground-playground-web-we-3b2cd3",
        )
        ctx.stage = "test"
        stack = "ap-actionplatform-playground-playground-web-we-3b2cd3-test"
        self.status = "UPDATE_FAILED"

        with self.patched():
            LambdaTarget().rollback(ctx)
            LambdaTarget().delete(ctx)

        rollback = next(
            c for c in self.calls if c[1:3] == ["cloudformation", "rollback-stack"]
        )
        delete = next(c for c in self.calls if c[:2] == ["sam", "delete"])
        self.assertEqual(rollback[rollback.index("--stack-name") + 1], stack)
        self.assertEqual(delete[delete.index("--stack-name") + 1], stack)

    def test_readiness_simulates_with_the_session_tag_and_the_boundary(self):
        with self.patched():
            checks = {c.id: c for c in LambdaTarget().readiness(self.ctx())}

        self.assertTrue(checks["template.boundary"].ok)
        self.assertTrue(checks["aws.permissions"].ok, checks["aws.permissions"].detail)
        simulated = [
            c for c in self.calls if c[1:3] == ["iam", "simulate-principal-policy"]
        ]
        self.assertTrue(simulated)

        for args in simulated:
            self.assertEqual(args[args.index("--policy-source-arn") + 1], self.ROLE)
            self.assertIn(
                "ContextKeyName=aws:PrincipalTag/action-platform:prefix,"
                "ContextKeyValues=ap-acme--orders-,ContextKeyType=string",
                args,
            )

        self.assertTrue(any("iam:CreateRole" in args for args in simulated))
        self.assertTrue(any("iam:PassRole" in args for args in simulated))

    def test_readiness_flags_an_overlay_without_the_boundary_parameter(self):
        (self.root / "template.yaml").write_text("Resources: {}\n")

        with self.patched():
            checks = {c.id: c for c in LambdaTarget().readiness(self.ctx())}

        self.assertFalse(checks["template.boundary"].ok)

    def test_an_account_id_names_the_connect_stacks_role(self):
        ctx = self.ctx()
        ctx.env["AP_AWS_LAMBDA_ROLE_ARN"] = "123456789012"

        connected = LambdaTarget().spec(ctx).connected
        self.assertEqual(
            (connected.role, connected.prefix), (self.ROLE, "ap-acme--orders-")
        )

    def test_the_connect_command_fills_in_the_platform_and_the_organization(self):
        from apx_aws.lambda_.plugin import AwsLambdaPlugin

        option = AwsLambdaPlugin.options[0]

        self.assertIn("cloudshell", option.action_url)
        self.assertIn("aws cloudformation deploy", option.action_copy)
        self.assertIn(
            "IssuerUrl={issuer} Organization={organization}", option.action_copy
        )
        self.assertIn("lambda_/connect.yaml", option.action_copy)

    def test_a_deploy_with_an_old_overlay_stops_before_building(self):
        (self.root / "template.yaml").write_text("Resources: {}\n")

        with self.patched(), self.assertRaises(DeployError) as caught:
            LambdaTarget().deploy(self.ctx())

        self.assertIn("overlay again", str(caught.exception))
        self.assertNotIn(["sam", "build"], [c[:2] for c in self.calls])

    def test_a_failed_creation_whose_delete_fails_is_deleted_keeping_the_stuck_role(
        self,
    ):
        statuses = iter(["ROLLBACK_FAILED", "DELETE_FAILED", "UPDATE_COMPLETE"])

        def run(args, cwd=None, env=None):
            key = " ".join(args[1:3])

            if key == "cloudformation describe-stacks":
                self.calls.append([Path(args[0]).name, *args[1:]])
                return json.dumps(
                    {"Stacks": [{"StackStatus": next(statuses, "UPDATE_COMPLETE")}]}
                )

            if key == "cloudformation list-stack-resources":
                self.calls.append([Path(args[0]).name, *args[1:]])
                return json.dumps(
                    {
                        "StackResourceSummaries": [
                            {
                                "LogicalResourceId": "ApiFunctionRole",
                                "ResourceStatus": "DELETE_FAILED",
                            },
                            {
                                "LogicalResourceId": "ApiLogGroup",
                                "ResourceStatus": "DELETE_COMPLETE",
                            },
                        ]
                    }
                )

            if key == "cloudformation wait" and not any(
                "--retain-resources" in c for c in self.calls
            ):
                self.calls.append([Path(args[0]).name, *args[1:]])
                raise DeployError("Waiter StackDeleteComplete failed")

            return self.run_fake(args, cwd, env)

        with mock.patch.multiple(
            shell, run=run, require=lambda t, h: [f"/usr/bin/{t}"]
        ):
            LambdaTarget().deploy(self.ctx())

        deletes = [
            c for c in self.calls if c[1:3] == ["cloudformation", "delete-stack"]
        ]
        self.assertEqual(len(deletes), 2)
        self.assertEqual(
            deletes[1][deletes[1].index("--retain-resources") + 1], "ApiFunctionRole"
        )
        self.assertNotIn("ApiLogGroup", deletes[1])

    def test_a_role_of_the_repository_wins_over_the_connected_account(self):
        target = LambdaTarget(role_arn="arn:aws:iam::1:role/own")

        self.assertIsNone(target.spec(self.ctx()).connected)

    def test_without_the_app_it_says_so(self):
        with self.assertRaises(DeployError) as caught:
            LambdaTarget().spec(self.ctx(app=None))

        self.assertIn("<org>/<project>/<app>", str(caught.exception))

    def test_the_connect_template_ships_with_the_plugin(self):
        text = template_of(LAMBDA).read_text()

        self.assertIn("-lambda-deploy", text)
        self.assertIn("-lambda-boundary", text)
        self.assertIn("aws:RequestTag/action-platform:prefix", text)

    def test_a_template_with_the_labels_gets_them_as_parameters(self):
        (self.root / "template.yaml").write_text(
            "Parameters:\n  PermissionsBoundaryArn: {}\n  RolePath: {}\n"
            + "".join(f"  {p}: {{}}\n" for p in PARAMETERS)
        )
        ctx = self.ctx()
        ctx.env["AP_REPOSITORY"] = "https://token@github.com/acme/orders"

        with self.patched():
            LambdaTarget().deploy(ctx)

        deploy = next(c for c in self.calls if c[:2] == ["sam", "deploy"])
        overrides = deploy[deploy.index("--parameter-overrides") + 1]
        self.assertTrue(
            overrides.endswith(
                " ActionPlatformOrganization=acme ActionPlatformProject=shop"
                " ActionPlatformApp=orders ActionPlatformRelease=1.4.0"
                " ActionPlatformRepository=https://github.com/acme/orders"
                " ActionPlatformPrefix=ap-acme--orders-"
            ),
            overrides,
        )
        self.assertIn(
            "action-platform:repository=https://github.com/acme/orders",
            deploy[deploy.index("--tags") + 1],
        )
        self.assertFalse(
            [c for c in self.calls if c[1:3] == ["apigatewayv2", "tag-resource"]]
        )
        self.assertFalse(
            [c for c in self.calls if c[2:3] == ["update-function-configuration"]]
        )

    def labelled(self, fail: bool = False):
        def run(args, cwd=None, env=None):
            key = " ".join(args[1:3])

            if key == "cloudformation describe-stack-resources":
                self.calls.append([Path(args[0]).name, *args[1:]])
                return json.dumps(
                    {
                        "StackResources": [
                            {
                                "ResourceType": "AWS::ApiGatewayV2::Api",
                                "PhysicalResourceId": "abc123",
                                "StackId": "arn:aws:cloudformation:eu-west-1:1:stack/x/y",
                            },
                            {
                                "ResourceType": "AWS::Lambda::Function",
                                "PhysicalResourceId": "ap-acme--orders--dev-api",
                            },
                        ]
                    }
                )

            if key == "apigatewayv2 tag-resource" and fail:
                raise DeployError("AccessDenied")

            return self.run_fake(args, cwd, env)

        return mock.patch.multiple(
            shell, run=run, require=lambda t, h: [f"/usr/bin/{t}"]
        )

    def test_an_overlay_from_before_the_labels_gets_them_after_the_deploy(self):
        with self.labelled():
            result = LambdaTarget().deploy(self.ctx())

        tagged = next(
            c for c in self.calls if c[1:3] == ["apigatewayv2", "tag-resource"]
        )
        self.assertEqual(
            tagged[tagged.index("--resource-arn") + 1],
            "arn:aws:apigateway:eu-west-1::/apis/abc123",
        )
        tags = json.loads(tagged[tagged.index("--tags") + 1])
        self.assertEqual(tags["action-platform:app"], "orders")
        self.assertEqual(tags["action-platform:prefix"], "ap-acme--orders-")
        described = next(
            c for c in self.calls if c[2:3] == ["update-function-configuration"]
        )
        self.assertEqual(
            described[described.index("--function-name") + 1],
            "ap-acme--orders--dev-api",
        )
        self.assertEqual(
            described[described.index("--description") + 1],
            "orders (shop) · dev · managed by Action Platform",
        )
        self.assertTrue(result.ok)

    def test_labels_that_cannot_be_set_do_not_fail_the_deploy(self):
        with self.labelled(fail=True):
            result = LambdaTarget().deploy(self.ctx())

        self.assertTrue(result.ok)

    def test_a_name_over_the_limit_is_refused_before_building(self):
        ctx = self.ctx(f"acme/shop/{'a' * 40}")
        ctx.stage = "s" * 20

        with self.patched(), self.assertRaises(DeployError) as caught:
            LambdaTarget().deploy(ctx)

        self.assertIn("Lambda function name limit of 64", str(caught.exception))
        self.assertNotIn(["sam", "build"], [c[:2] for c in self.calls])


class ModuleEnvTest(unittest.TestCase):
    def test_the_child_gets_the_given_env_with_telemetry_off(self):
        env = shell.module_env({"PATH": "/bin"})

        self.assertEqual(env, {"PATH": "/bin", "SAM_CLI_TELEMETRY": "0"})


class ShellStreamsSamTest(unittest.TestCase):
    def sam(self, script: str) -> list[str]:
        return [sys.executable, "-m", "samcli", "-u", "-c", script]

    def test_sam_output_reaches_the_log_sink_line_by_line(self):
        from action_platform.core.process import Completed
        from action_platform.runtime.logging import capture

        seen: list[str] = []

        def fake_stream(args, cwd=None, env=None, tail=60):
            for line in ("Building", "Build Succeeded"):
                from action_platform.runtime.logging import emit

                emit(line)

            return Completed(0, "Building\nBuild Succeeded")

        with mock.patch.object(shell, "stream", fake_stream), capture(seen.append):
            out = shell.run(self.sam("x"))

        self.assertEqual(seen, ["Building", "Build Succeeded"])
        self.assertEqual(out.splitlines()[-1], "Build Succeeded")

    def test_a_failing_sam_keeps_the_tail_in_the_error(self):
        from action_platform.core.process import Completed

        with mock.patch.object(
            shell, "stream", return_value=Completed(2, "step 1\nboom")
        ):
            with self.assertRaises(DeployError) as caught:
                shell.run(self.sam("x"))

        self.assertIn("boom", str(caught.exception))

    def test_aws_is_read_whole_not_streamed(self):
        with mock.patch.object(shell, "stream") as streamed:
            out = shell.run([sys.executable, "-c", "print('{\"ok\": 1}')"])

        streamed.assert_not_called()
        self.assertEqual(out.strip(), '{"ok": 1}')


class CheckConnectionTest(unittest.TestCase):
    def check(self, role_arn, run, identity="default"):
        from action_platform.plugins.options import Options

        class Stored(Options):
            slug = "aws-lambda"

            def get(self, key, default=None):
                return {"role_arn": role_arn}.get(key, default) if role_arn else default

            def set(self, key, value):
                pass

            def delete(self, key):
                pass

            def all(self):
                return {}

        token = sample_token()
        minted = (lambda aud: token) if identity == "default" else identity

        with mock.patch.multiple(
            shell, run=run, require=lambda t, h: [f"/usr/bin/{t}"]
        ):
            return AwsLambdaPlugin().check_connection(Stored(), minted)

    def test_an_account_that_is_not_connected_says_so(self):
        got = self.check("", lambda *a, **k: "{}")

        self.assertEqual(got.status, "not_configured")

    def test_without_a_signer_it_is_an_error(self):
        got = self.check("123456789012", lambda *a, **k: "{}", identity=None)

        self.assertEqual(got.status, "error")

    def test_the_deploy_role_is_assumed_with_the_organizations_token(self):
        calls = []

        def run(args, cwd=None, env=None):
            calls.append((args[1:3], env))
            if args[1:3] == ["sts", "assume-role-with-web-identity"]:
                return json.dumps(
                    {
                        "Credentials": {
                            "AccessKeyId": "AKIA",
                            "SecretAccessKey": "s",
                            "SessionToken": "t",
                        }
                    }
                )
            return json.dumps(
                {"Arn": "arn:aws:sts::123456789012:assumed-role/ActionPlatformDeploy/x"}
            )

        got = self.check("123456789012", run)

        self.assertEqual(got.status, "connected")
        self.assertEqual(
            got.facts["role"], Grant(LAMBDA, KEY, "acme").arn("123456789012")
        )
        self.assertEqual(got.facts["subject"], "org:acme:project:check:app:connection")
        self.assertEqual(got.facts["prefix"], "ap-acme-check-connection")
        self.assertIn("assumed-role/ActionPlatformDeploy", got.facts["arn"])
        self.assertEqual(calls[1][1]["AWS_ACCESS_KEY_ID"], "AKIA")

    def test_a_trust_policy_that_refuses_the_organization_is_unauthorized(self):
        def run(args, cwd=None, env=None):
            raise DeployError(
                "sts assume-role-with-web-identity failed: An error occurred (AccessDenied) when calling the AssumeRoleWithWebIdentity operation: Not authorized to perform sts:AssumeRoleWithWebIdentity"
            )

        got = self.check("arn:aws:iam::123456789012:role/deploy", run)

        self.assertEqual(got.status, "unauthorized")
        self.assertIn("AccessDenied", got.detail)
        self.assertEqual(got.facts["prefix"], "ap-acme-check-connection")

    def test_a_role_made_before_answers_for_an_account_not_connected_again(self):
        role = "arn:aws:iam::123456789012:role/action-platform/ActionPlatformDeploy"
        granted = Grant(LAMBDA, KEY, "acme").arn("123456789012")

        def run(args, cwd=None, env=None):
            if role in args or granted in args:
                raise DeployError(REFUSED)

            return json.dumps(
                {
                    "Credentials": {
                        "AccessKeyId": "AKIA",
                        "SecretAccessKey": "s",
                        "SessionToken": "t",
                    }
                }
            )

        got = self.check("123456789012", run)

        self.assertEqual(got.status, "connected")
        self.assertEqual(got.facts["role"], f"{role}-{KEY}")

    def test_two_refusals_name_both_roles(self):
        def run(args, cwd=None, env=None):
            raise DeployError(REFUSED)

        got = self.check("123456789012", run)

        self.assertEqual(got.status, "unauthorized")
        self.assertIn(f"ActionPlatformDeploy-{KEY} trusts it", got.detail)

    def test_any_other_failure_is_an_error(self):
        def run(args, cwd=None, env=None):
            raise DeployError("sts failed: Could not connect to the endpoint URL")

        self.assertEqual(self.check("123456789012", run).status, "error")
