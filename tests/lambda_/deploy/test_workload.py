import json
import os
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from samcli.yamlhelper import yaml_parse
from samtranslator.parser.parser import Parser
from samtranslator.translator.translator import Translator

from apx_aws.lambda_.deploy import deployment as target_module
from apx_aws.lambda_.deploy import workload
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.runtime import health, shell

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "us-east-1"
"""
SERVERLESS = """Transform: AWS::Serverless-2016-10-31
Parameters:
  Stage:
    Type: String
Resources:
  Api:
    Type: AWS::Serverless::Function
    Properties:
      FunctionName: !Sub "${AWS::StackName}-api"
      Role: !GetAtt Role.Arn
      Environment:
        Variables:
          SCOPE: !Ref Stage
"""
GLOBALS = """Transform: AWS::Serverless-2016-10-31
Globals:
  Function:
    Timeout: 30
    Environment:
      Variables:
        PORT: "8080"
Resources:
  Api:
    Type: AWS::Serverless::Function
    Properties:
      Handler: run.sh
"""
RAW = """Resources:
  Worker:
    Type: AWS::Lambda::Function
    Properties:
      Role: !GetAtt Role.Arn
  Queue:
    Type: AWS::SQS::Queue
"""
DECLARED = """Transform: AWS::Serverless-2016-10-31
Parameters:
  ApRuntimeToken:
    Type: String
    NoEcho: true
  ApApiUrl:
    Type: String
    Default: https://own.example.com
Resources:
  Api:
    Type: AWS::Serverless::Function
    Properties:
      Environment:
        Variables:
          AP_RUNTIME_TOKEN: !Ref ApRuntimeToken
          AP_API_URL: !Ref ApApiUrl
"""
NO_FUNCTION = """Resources:
  Bucket:
    Type: AWS::S3::Bucket
"""
UNPATCHABLE = RAW.replace(
    "      Role: !GetAtt Role.Arn\n", "      Environment: !Ref Env\n"
)
TOKEN = "apsr_s3cr3t-value"
URL = "https://platform.example.com"
VARIABLES = {"AP_RUNTIME_TOKEN": TOKEN, "AP_API_URL": URL}
REFS = {
    "AP_RUNTIME_TOKEN": {"Ref": "ApRuntimeToken"},
    "AP_API_URL": {"Ref": "ApApiUrl"},
}
MARK = "5f0c"
MARKED = {**REFS, workload.HANDED: MARK}


FIXED_HASH = f"""Transform: AWS::Serverless-2016-10-31
Resources:
  Api:
    Type: AWS::Serverless::Function
    Properties:
      Handler: app.handler
      Runtime: python3.13
      CodeUri: s3://bucket/key
      AutoPublishAlias: live
      AutoPublishCodeSha256: {"a" * 64}
"""


def translated(template: dict) -> dict:
    """The resources SAM makes of `template`."""
    with mock.patch.dict(os.environ, {"AWS_DEFAULT_REGION": "us-east-1"}):
        return Translator({}, Parser()).translate(template, {})["Resources"]


class MarkedCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            mock.patch.object(workload.secrets, "token_hex", return_value=MARK)
        )


class InjectTest(MarkedCase):
    def injected(self, text: str) -> tuple[dict, list[str]]:
        template = yaml_parse(text)

        return template, workload.inject(template, VARIABLES)

    def test_every_variable_becomes_a_template_parameter(self):
        found = workload.parameters({**VARIABLES, "DATABASE_URL": "x"})
        name = workload.parameter("DATABASE_URL")

        self.assertEqual(found, {"ApRuntimeToken": TOKEN, "ApApiUrl": URL, name: "x"})
        self.assertRegex(name, r"^ApEnvDatabaseUrl[0-9a-f]{6}$")

    def test_names_that_differ_only_in_underscores_do_not_meet(self):
        self.assertNotEqual(workload.parameter("A_B"), workload.parameter("A__B"))

    def test_a_name_lambda_refuses_is_refused(self):
        for name in ("", "_PRIVATE", "1ST", "WITH-DASH", "LINE\n"):
            with self.subTest(name), self.assertRaises(workload.Unpatchable):
                workload.parameter(name)

    def test_any_other_variable_is_hidden(self):
        template = yaml_parse(SERVERLESS)
        workload.inject(template, ["DATABASE_URL"])
        name = workload.parameter("DATABASE_URL")

        self.assertEqual(
            template["Parameters"][name],
            {"Type": "String", "Default": "", "NoEcho": True},
        )
        self.assertEqual(
            template["Globals"]["Function"]["Environment"]["Variables"],
            {"DATABASE_URL": {"Ref": name}, workload.HANDED: MARK},
        )
        self.assertNotIn("ApRuntimeToken", template["Parameters"])

    def test_a_sam_function_without_globals_gets_them(self):
        template, covered = self.injected(SERVERLESS)

        self.assertEqual(covered, ["Api"])
        self.assertEqual(
            template["Globals"]["Function"]["Environment"]["Variables"], MARKED
        )
        self.assertEqual(
            template["Parameters"]["ApRuntimeToken"],
            {"Type": "String", "Default": "", "NoEcho": True},
        )
        self.assertEqual(
            template["Parameters"]["ApApiUrl"], {"Type": "String", "Default": ""}
        )
        self.assertEqual(
            template["Resources"]["Api"]["Properties"]["Role"],
            {"Fn::GetAtt": ["Role", "Arn"]},
        )

    def test_a_fixed_code_hash_does_not_hold_the_version_back(self):
        published = []

        for mark in ("5f0c", "9a1b"):
            template = yaml_parse(FIXED_HASH)

            with mock.patch.object(workload.secrets, "token_hex", return_value=mark):
                workload.inject(template, VARIABLES)

            resources = translated(template)
            alias = resources["ApiAliaslive"]["Properties"]["FunctionVersion"]
            published.append(alias["Fn::GetAtt"][0])

        self.assertNotEqual(*published)

    def test_existing_globals_keep_their_own_variables(self):
        template, _ = self.injected(GLOBALS)
        function = template["Globals"]["Function"]

        self.assertEqual(function["Timeout"], 30)
        self.assertEqual(
            function["Environment"]["Variables"], {"PORT": "8080", **MARKED}
        )

    def test_a_raw_lambda_function_gets_them_on_its_own_properties(self):
        template, covered = self.injected(RAW)
        worker = template["Resources"]["Worker"]["Properties"]

        self.assertEqual(covered, ["Worker"])
        self.assertNotIn("Globals", template)
        self.assertEqual(worker["Environment"]["Variables"], REFS)

    def test_an_app_that_declared_them_keeps_its_own(self):
        template, _ = self.injected(DECLARED)
        api = template["Resources"]["Api"]["Properties"]

        self.assertEqual(
            template["Parameters"]["ApRuntimeToken"],
            {"Type": "String", "NoEcho": True},
        )
        self.assertEqual(
            template["Parameters"]["ApApiUrl"]["Default"], "https://own.example.com"
        )
        self.assertEqual(api["Environment"]["Variables"], REFS)

    def test_a_template_without_a_function_is_left_alone(self):
        template, covered = self.injected(NO_FUNCTION)

        self.assertEqual(covered, [])
        self.assertEqual(template, yaml_parse(NO_FUNCTION))

    def test_a_function_whose_environment_is_not_a_mapping_cannot_be_patched(self):
        with self.assertRaises(workload.Unpatchable) as raised:
            self.injected(UNPATCHABLE)

        self.assertIn("Worker.Properties.Environment", str(raised.exception))

    def test_the_overrides_file_is_private_and_gone_afterwards(self):
        with workload.overrides_file({"ApRuntimeToken": TOKEN}) as source:
            path = Path(source.removeprefix("file://"))
            mode = stat.S_IMODE(path.stat().st_mode)
            content = json.loads(path.read_text(encoding="utf-8"))

        self.assertTrue(source.endswith(".yaml"))
        self.assertEqual(content, {"ApRuntimeToken": TOKEN})
        self.assertFalse(path.exists())

        if os.name == "posix":
            self.assertEqual(mode, 0o600)

    def test_the_overrides_file_is_gone_after_an_error(self):
        with self.assertRaises(DeployError):
            with workload.overrides_file({"ApRuntimeToken": TOKEN}) as source:
                path = Path(source.removeprefix("file://"))

                raise DeployError("sam deploy failed")

        self.assertFalse(path.exists())


class UnusedTest(unittest.TestCase):
    NAMES = ("AP_API_URL",)

    def unused(self, own: object = None, inherited: object = None, **resource):
        template = {
            "Globals": {"Function": {"Environment": {"Variables": inherited}}},
            "Resources": {
                "Api": {
                    "Type": workload.SERVERLESS,
                    "Properties": {"Environment": {"Variables": own}},
                    **resource,
                }
            },
        }

        return workload.unused(template, self.NAMES)

    def test_a_reference_at_any_depth_uses_the_parameter(self):
        for value in (
            {"Ref": "ApApiUrl"},
            {"Fn::Sub": "${ApApiUrl}/v1"},
            {"Fn::Sub": ["${ApApiUrl}/${Path}", {"Path": "v1"}]},
            {"Fn::Sub": ["${Url}/v1", {"Url": {"Ref": "ApApiUrl"}}]},
            {"Fn::If": ["Prod", {"Ref": "ApApiUrl"}, "https://dev.example.com"]},
        ):
            with self.subTest(value):
                self.assertEqual(self.unused({"AP_API_URL": value}), {})
                self.assertEqual(self.unused(inherited={"AP_API_URL": value}), {})

    def test_anything_else_does_not(self):
        for variables in (
            None,
            {},
            {"OTHER": {"Ref": "ApApiUrl"}},
            {"AP_API_URL": "ApApiUrl"},
            {"AP_API_URL": {"Ref": "Other"}},
            {"AP_API_URL": {"Fn::Sub": "${!ApApiUrl}"}},
        ):
            with self.subTest(variables):
                self.assertEqual(self.unused(variables), {"Api": ["AP_API_URL"]})

    def test_the_value_of_the_function_wins_over_the_inherited_one(self):
        inherited = {"AP_API_URL": {"Ref": "ApApiUrl"}}

        self.assertEqual(
            self.unused({"AP_API_URL": "https://own.example.com"}, inherited),
            {"Api": ["AP_API_URL"]},
        )

    def test_a_function_that_inherits_nothing_needs_its_own(self):
        inherited = {"AP_API_URL": {"Ref": "ApApiUrl"}}

        for alone in (
            {"IgnoreGlobals": "*"},
            {"IgnoreGlobals": ["Environment"]},
            {"Type": workload.RAW},
        ):
            with self.subTest(alone):
                self.assertEqual(
                    self.unused(inherited=inherited, **alone), {"Api": ["AP_API_URL"]}
                )


class EnvironmentTest(MarkedCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(health, "get", lambda url: 200)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        self.write(SERVERLESS)
        self.addCleanup(self.tmp.cleanup)
        self.calls: list[list[str]] = []
        self.files: list[dict] = []
        self.deployed: list[dict] = []
        self.logged: list[str] = []
        self.build_output: str | None = None

    def write(self, text: str) -> None:
        (self.root / "template.yaml").write_text(text)

    def ctx(self):
        return Context(
            repo_root=self.root, branch="develop", next_version="1.2.0", stage="dev"
        )

    def built(self, args: list[str]) -> None:
        path = self.root / workload.BUILT
        path.parent.mkdir(parents=True, exist_ok=True)
        source = (self.root / "template.yaml").read_text()
        path.write_text(source if self.build_output is None else self.build_output)

    def received(self, args: list[str]) -> None:
        for source in [a for a in args if a.startswith("file://")]:
            path = Path(source.removeprefix("file://"))
            self.files.append(json.loads(path.read_text(encoding="utf-8")))

        if "--template-file" in args:
            path = Path(args[args.index("--template-file") + 1])
            self.deployed.append(yaml_parse(path.read_text(encoding="utf-8")))

    def run_sam(self, fail: bool = False):
        def run(args, cwd=None, env=None):
            self.calls.append(list(args))

            if args[1:2] == ["build"]:
                self.built(args)

            if args[1:2] == ["deploy"]:
                self.received(args)

                if fail:
                    raise DeployError(f"sam deploy failed: {' '.join(args)[-300:]}")

            return "{}"

        return mock.patch.multiple(
            shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        )

    def deploy(self, target: LambdaTarget, fail: bool = False):
        with (
            self.run_sam(fail),
            mock.patch.object(target_module, "emit", self.logged.append),
        ):
            return target.deploy(self.ctx())

    def handed(self) -> LambdaTarget:
        target = LambdaTarget()
        target.environment(self.ctx(), dict(VARIABLES))

        return target

    def sam_deploy(self) -> list[str]:
        return next(c for c in self.calls if c[1:2] == ["deploy"])

    def sam_deployed(self) -> bool:
        return any(c[1:2] == ["deploy"] for c in self.calls)

    def assert_no_secret(self, *texts: str) -> None:
        for text in [*texts, *self.logged]:
            self.assertNotIn(TOKEN, text)

    def test_the_built_template_is_patched_and_deployed_the_tracked_one_untouched(
        self,
    ):
        result = self.deploy(self.handed())
        args = self.sam_deploy()
        built = self.root / workload.BUILT
        variables = self.deployed[0]["Globals"]["Function"]["Environment"]

        self.assertTrue(result.ok)
        self.assertEqual((self.root / "template.yaml").read_text(), SERVERLESS)
        self.assertEqual(args[args.index("--template-file") + 1], str(built))
        self.assertEqual(variables["Variables"], MARKED)
        self.assertNotIn(TOKEN, built.read_text())
        self.assertNotIn(URL, built.read_text())

    def test_the_values_reach_sam_deploy_through_a_file_not_argv(self):
        self.deploy(self.handed())
        args = self.sam_deploy()
        at = args.index("--parameter-overrides")

        self.assertEqual(self.files, [{"ApRuntimeToken": TOKEN, "ApApiUrl": URL}])
        self.assertTrue(args[at + 2].startswith("file://"))
        self.assertNotIn(TOKEN, " ".join(args))
        self.assertFalse(Path(args[at + 2].removeprefix("file://")).exists())

    def test_the_database_url_reaches_the_function_through_the_file(self):
        target = LambdaTarget()
        target.environment(self.ctx(), {"DATABASE_URL": TOKEN})

        self.assertTrue(self.deploy(target).ok)

        name = workload.parameter("DATABASE_URL")
        environment = self.deployed[0]["Globals"]["Function"]["Environment"]

        self.assertEqual(self.files, [{name: TOKEN}])
        self.assertEqual(
            environment["Variables"],
            {"DATABASE_URL": {"Ref": name}, workload.HANDED: MARK},
        )
        self.assert_no_secret((self.root / workload.BUILT).read_text())
        self.assert_no_secret(" ".join(self.sam_deploy()))

    def test_an_app_that_declared_them_deploys_as_before(self):
        self.write(DECLARED)

        result = self.deploy(self.handed())
        deployed = self.deployed[0]

        self.assertTrue(result.ok)
        self.assertEqual(self.files, [{"ApRuntimeToken": TOKEN, "ApApiUrl": URL}])
        self.assertEqual(
            deployed["Resources"]["Api"]["Properties"]["Environment"]["Variables"],
            REFS,
        )
        self.assertEqual(
            deployed["Parameters"]["ApApiUrl"]["Default"], "https://own.example.com"
        )

    def test_a_template_without_a_function_hands_nothing_and_says_so(self):
        self.write(NO_FUNCTION)

        self.assertTrue(self.deploy(self.handed()).ok)
        self.assertEqual(self.files, [])
        self.assertNotIn("--template-file", self.sam_deploy())
        self.assertTrue(any("no Lambda function" in line for line in self.logged))

    def test_an_unreadable_built_template_fails_before_sam_deploy(self):
        self.build_output = "Resources: [unclosed\n"
        target = self.handed()

        with self.assertRaises(DeployError) as raised:
            self.deploy(target)

        self.assertIn("cannot be read", str(raised.exception))
        self.assertFalse(self.sam_deployed())
        self.assert_no_secret(str(raised.exception))
        self.assertEqual(target._workload, {})

    def test_a_function_that_cannot_be_patched_fails_naming_it(self):
        self.write(UNPATCHABLE)

        with self.assertRaises(DeployError) as raised:
            self.deploy(self.handed())

        self.assertIn("Worker.Properties.Environment", str(raised.exception))
        self.assertFalse(self.sam_deployed())
        self.assert_no_secret(str(raised.exception))

    def test_the_values_are_handed_once(self):
        target = self.handed()

        self.deploy(target)
        self.calls.clear()
        self.deploy(target)

        self.assertFalse(any(a.startswith("file://") for a in self.sam_deploy()))

    def test_without_environment_nothing_is_handed_or_patched(self):
        self.deploy(LambdaTarget())

        self.assertEqual(self.files, [])
        self.assertNotIn("--template-file", self.sam_deploy())
        self.assertNotIn("ApRuntimeToken", (self.root / workload.BUILT).read_text())

    def test_a_dry_run_hands_nothing(self):
        target = LambdaTarget()

        with self.run_sam():
            target.preflight(self.ctx())

        self.assertEqual(self.files, [])
        self.assertEqual(target._workload, {})

    def test_a_failed_deploy_leaks_the_token_nowhere(self):
        target = self.handed()

        result = self.deploy(target, fail=True)

        self.assertFalse(result.ok)
        self.assert_no_secret(result.error or "")
        self.assertEqual(target._workload, {})

    def test_the_built_template_deploy_keeps_the_repositorys_samconfig(self):
        (self.root / "samconfig.toml").write_text(
            SAMCONFIG
            + 'resolve_s3 = true\ncapabilities = "CAPABILITY_IAM"\n'
            + '[prod.deploy.parameters]\nstack_name = "shop-prod"\nregion = "us-east-1"\nresolve_s3 = true\n'
        )

        self.deploy(self.handed())
        args = self.sam_deploy()

        self.assertEqual(
            args[args.index("--config-file") + 1],
            str((self.root / "samconfig.toml").resolve()),
        )
        self.assertIn("--template-file", args)
        self.assertNotIn("--resolve-s3", args)
        self.assertNotIn("--capabilities", args)
