"""`apply_environment` drives `aws` alone; here it is a fake that keeps what each request file held."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.core.release.workload import applies_environment

from apx_aws.lambda_.deploy import workload
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.runtime import shell

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "us-east-1"
"""
BARE = """Transform: AWS::Serverless-2016-10-31
Parameters:
  Stage:
    Type: String
Resources:
  Api:
    Type: AWS::Serverless::Function
    Properties:
      Handler: app.handler
      Role: !GetAtt Role.Arn
"""
UNUSED = BARE.replace(
    "Resources:",
    """  ApRuntimeToken:
    Type: String
    NoEcho: true
  ApApiUrl:
    Type: String
Resources:""",
)
GLOBALS = """Globals:
  Function:
    Environment:
      Variables:
        AP_RUNTIME_TOKEN: !Ref ApRuntimeToken
        AP_API_URL: !Sub "${ApApiUrl}/v1"
"""
DECLARED = UNUSED + GLOBALS
WORKER = """  Worker:
    Type: AWS::Lambda::Function
    Properties:
      Handler: worker.handler
"""
NO_FUNCTION = "Resources:\n  Bucket:\n    Type: AWS::S3::Bucket\n"
VERSION = """  ApiVersion:
    Type: AWS::Lambda::Version
    Properties:
      FunctionName: !Ref Api
"""
TOKEN = "apsr_s3cr3t-value"
URL = "https://platform.example.com"
VARIABLES = {"AP_RUNTIME_TOKEN": TOKEN, "AP_API_URL": URL}
HANDED = [
    {"ParameterKey": "ApRuntimeToken", "ParameterValue": TOKEN},
    {"ParameterKey": "ApApiUrl", "ParameterValue": URL},
]
ALL = ("Stage", "ApRuntimeToken", "ApApiUrl")
HANDED_MARK = workload.HANDED


def without_template(request: dict) -> dict:
    return {key: value for key, value in request.items() if key != "TemplateBody"}


def aliased(served: str) -> str:
    """The release with an alias that serves `served`."""
    return f"""{UNUSED}  Live:
    Type: AWS::Lambda::Alias
    Properties:
      Name: live
      FunctionName: !Ref Api
      FunctionVersion: {served}
{GLOBALS}"""


class HandoverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        self.calls: list[list[str]] = []
        self.requests: list[dict] = []
        self.files: list[Path] = []
        self.modes: list[int] = []

    def answer(self, action, args, parameters, live):
        if action == "describe-stacks":
            rows = [{"ParameterKey": p, "ParameterValue": "x"} for p in parameters]

            return {
                "Stacks": [{"Parameters": rows, "Capabilities": ["CAPABILITY_IAM"]}]
            }

        if action == "get-template":
            return {"TemplateBody": live}

        if action == "update-stack":
            source = args[args.index("--cli-input-json") + 1]
            path = Path(source.removeprefix("file://"))
            self.files.append(path)
            self.modes.append(path.stat().st_mode & 0o777)
            self.requests.append(json.loads(path.read_text()))

        return {}

    def apply(
        self,
        release=DECLARED,
        parameters=ALL,
        live=BARE,
        variables=VARIABLES,
        refuse="",
        reason="",
        **options,
    ):
        (self.root / "template.yaml").write_text(release)

        def run(args, cwd=None, env=None):
            self.calls.append(args[1:])

            if args[2] == refuse:
                raise DeployError(f"aws cloudformation failed: {refuse} {reason}")

            return json.dumps(self.answer(args[2], args, parameters, live))

        ctx = Context(
            repo_root=self.root, branch="develop", next_version="1.2.0", stage="dev"
        )

        with mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            LambdaTarget(**options).apply_environment(ctx, variables)

    def actions(self) -> list[str]:
        return [call[1] for call in self.calls]

    def test_the_target_honours_the_dispatched_contract(self):
        self.assertTrue(applies_environment(LambdaTarget))

    def test_the_stack_takes_the_values_and_keeps_everything_else(self):
        self.apply()

        self.assertEqual(
            self.actions(),
            [
                "describe-stacks",
                "describe-stacks",
                "get-template",
                "update-stack",
                "wait",
            ],
        )
        self.assertEqual(
            [without_template(request) for request in self.requests],
            [
                {
                    "StackName": "shop-dev",
                    "Parameters": [
                        {"ParameterKey": "Stage", "UsePreviousValue": True},
                        *HANDED,
                    ],
                    "Capabilities": ["CAPABILITY_AUTO_EXPAND", "CAPABILITY_IAM"],
                }
            ],
        )

    def test_an_update_marks_the_functions_so_the_alias_moves(self):
        marks = []

        for _ in range(2):
            self.apply(live=DECLARED)
            template = json.loads(self.requests[-1]["TemplateBody"])
            variables = template["Globals"]["Function"]["Environment"]["Variables"]
            marks.append(variables[HANDED_MARK])

        self.assertNotEqual(*marks)

    def test_a_stack_that_already_has_the_values_is_left_as_it_is(self):
        self.apply(refuse="update-stack", reason="No updates are to be performed.")

        self.assertNotIn("wait", self.actions())

    def test_a_refused_update_fails(self):
        with self.assertRaisesRegex(DeployError, "AccessDenied"):
            self.apply(refuse="update-stack", reason="AccessDenied")

    def test_any_other_variable_needs_its_own_parameter(self):
        name = workload.parameter("DATABASE_URL")

        with self.assertRaisesRegex(DeployError, f"{name} \\(DATABASE_URL\\)"):
            self.apply(variables={**VARIABLES, "DATABASE_URL": "postgres://x"})

        self.assertEqual(self.requests, [])

    def test_a_name_lambda_does_not_take_is_refused(self):
        with self.assertRaisesRegex(DeployError, "not a name Lambda takes"):
            self.apply(variables={"NOT-A-NAME": "x"})

    def test_a_live_template_without_the_parameters_gets_them(self):
        self.apply(parameters=("Stage",))

        request = self.requests[0]
        template = json.loads(request["TemplateBody"])

        self.assertNotIn(TOKEN, request["TemplateBody"])
        self.assertTrue(template["Parameters"]["ApRuntimeToken"]["NoEcho"])
        variables = template["Globals"]["Function"]["Environment"]["Variables"]
        variables.pop(HANDED_MARK)

        self.assertEqual(
            variables,
            {
                "AP_RUNTIME_TOKEN": {"Ref": "ApRuntimeToken"},
                "AP_API_URL": {"Ref": "ApApiUrl"},
            },
        )
        self.assertEqual(
            template["Resources"]["Api"]["Properties"]["Role"],
            {"Fn::GetAtt": ["Role", "Arn"]},
        )

    def test_a_live_template_kept_as_json_is_wired_too(self):
        live = {"Resources": {"Fn": {"Type": "AWS::Lambda::Function"}}}

        self.apply(parameters=("Stage",), live=live)

        template = json.loads(self.requests[0]["TemplateBody"])

        self.assertIn("Environment", template["Resources"]["Fn"]["Properties"])

    def test_a_release_that_would_drop_the_values_is_refused_before_any_write(self):
        with self.assertRaisesRegex(DeployError, "does not declare ApRuntimeToken"):
            self.apply(release=BARE)

        self.assertNotIn("update-stack", self.actions())

    def test_a_release_that_declares_them_without_using_them_is_refused(self):
        with self.assertRaisesRegex(DeployError, "Api: AP_RUNTIME_TOKEN from ApRunt"):
            self.apply(release=UNUSED)

        self.assertEqual(self.requests, [])

    def test_a_function_that_misses_what_the_others_use_is_named(self):
        with self.assertRaisesRegex(DeployError, "Globals: Worker: AP_RUNTIME_TOKEN"):
            self.apply(release=UNUSED + WORKER + GLOBALS)

        self.assertEqual(self.requests, [])

    def test_a_missing_stack_is_refused(self):
        with self.assertRaisesRegex(DeployError, "shop-dev was not found"):
            self.apply(refuse="describe-stacks")

    def test_a_live_template_over_the_inline_limit_is_refused(self):
        live = BARE + "Description: " + "x" * 52_000 + "\n"

        with self.assertRaisesRegex(DeployError, "51200 bytes"):
            self.apply(parameters=("Stage",), live=live)

    def test_a_live_template_without_a_function_is_refused(self):
        with self.assertRaisesRegex(DeployError, "has no Lambda function"):
            self.apply(parameters=("Stage",), live=NO_FUNCTION)

    def test_a_version_the_release_keeps_is_refused(self):
        with self.assertRaisesRegex(DeployError, "keeps ApiVersion on a Lambda"):
            self.apply(release=UNUSED + VERSION + GLOBALS, live=BARE + VERSION)

        self.assertNotIn("update-stack", self.actions())

    def test_a_release_that_publishes_another_version_is_accepted(self):
        renamed = VERSION.replace("ApiVersion", "ApiVersion2")

        for release in (DECLARED, UNUSED + renamed + GLOBALS):
            with self.subTest(release):
                self.apply(release=release, live=BARE + VERSION)

        self.assertEqual(len(self.requests), 2)

    def test_an_alias_fixed_on_a_version_is_refused(self):
        for served in (
            "'3'",
            "3",
            "!Ref Stage",
            '!Sub "${Stage}"',
            "!If [Pin, '3', !GetAtt Api.Version.Version]",
        ):
            with self.subTest(served), self.assertRaisesRegex(DeployError, "Live"):
                self.apply(release=aliased(served))

        self.assertNotIn("update-stack", self.actions())

    def test_an_alias_that_follows_the_function_is_kept(self):
        for served in (
            "$LATEST",
            "!GetAtt Api.Version.Version",
            "!If [Pin, $LATEST, !GetAtt Api.Version.Version]",
        ):
            with self.subTest(served):
                self.apply(release=aliased(served))

        self.assertEqual(len(self.requests), 3)

    def test_a_release_without_a_function_updates_nothing(self):
        self.apply(release=NO_FUNCTION)

        self.assertNotIn("update-stack", self.actions())

    def test_no_variable_calls_nothing(self):
        self.apply(variables={})

        self.assertEqual(self.calls, [])

    def test_a_scope_on_another_ones_stack_is_refused(self):
        with self.assertRaisesRegex(DeployError, "shares the stack"):
            self.apply(main_scope="prod", shared_scopes=["dev"])

    def test_an_update_that_does_not_complete_fails(self):
        with self.assertRaisesRegex(DeployError, "wait"):
            self.apply(refuse="wait")

    def test_the_values_stay_off_the_command_line_and_the_file_goes_away(self):
        self.apply()

        self.assertNotIn(TOKEN, json.dumps(self.calls))
        self.assertFalse(self.files[0].exists())

        if os.name == "posix":
            self.assertEqual(self.modes, [0o600])


if __name__ == "__main__":
    unittest.main()
