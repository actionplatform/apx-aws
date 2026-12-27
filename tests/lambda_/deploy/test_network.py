import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.abc.network import Network, Origin
from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from samcli.yamlhelper import yaml_parse
from samtranslator.translator.transform import transform

from apx_aws.amplify.deploy.target import AmplifyTarget
from apx_aws.lambda_.deploy import network, workload
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.runtime import health, shell

VPC = Network("aws-vpc", "us-east-1", ("subnet-1", "subnet-2"), ("sg-1",))
CONFIG = {"SubnetIds": ["subnet-1", "subnet-2"], "SecurityGroupIds": ["sg-1"]}
OWN = {"SubnetIds": ["subnet-9"], "SecurityGroupIds": ["sg-9"]}
POLICY = "AWSLambdaVPCAccessExecutionRole"
SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "us-east-1"
"""
SERVERLESS = """Transform: AWS::Serverless-2016-10-31
Resources:
  Api:
    Type: AWS::Serverless::Function
    Properties:
      Handler: run.sh
      Runtime: python3.12
      CodeUri: s3://bucket/key
      AutoPublishAlias: live
  Other:
    Type: AWS::Serverless::Function
    Properties:
      Handler: run.sh
      Runtime: python3.12
      CodeUri: s3://bucket/key
      VpcConfig:
        SubnetIds: [subnet-9]
        SecurityGroupIds: [sg-9]
"""
GLOBALS = """Transform: AWS::Serverless-2016-10-31
Globals:
  Function:
    VpcConfig:
      SubnetIds: [subnet-9]
      SecurityGroupIds: [sg-9]
Resources:
  Api:
    Type: AWS::Serverless::Function
"""
RAW = """Resources:
  Worker:
    Type: AWS::Lambda::Function
    Properties:
      Role: !GetAtt Role.Arn
  Elsewhere:
    Type: AWS::Lambda::Function
    Properties:
      Role: arn:aws:iam::123456789012:role/elsewhere
  Role:
    Type: AWS::IAM::Role
    Properties:
      ManagedPolicyArns: [arn:aws:iam::aws:policy/Own]
"""


class AttachTest(unittest.TestCase):
    def setUp(self):
        self.logged: list[str] = []
        patcher = mock.patch.object(network, "emit", self.logged.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def attached(self, text: str) -> tuple[dict, list[str]]:
        template = yaml_parse(text)

        return template, network.attach(template, VPC)

    def translated(self, template: dict) -> dict:
        with mock.patch.dict("os.environ", {"AWS_DEFAULT_REGION": "us-east-1"}):
            return transform(template, {}, mock.Mock(load=lambda: {}))["Resources"]

    def versions(self, resources: dict) -> list[str]:
        return [k for k, v in resources.items() if v["Type"] == "AWS::Lambda::Version"]

    def test_a_sam_function_joins_and_one_with_its_own_keeps_it(self):
        template, joined = self.attached(SERVERLESS)
        resources = self.translated(template)

        self.assertEqual(joined, ["Api"])
        self.assertEqual(resources["Api"]["Properties"]["VpcConfig"], CONFIG)
        self.assertEqual(resources["Other"]["Properties"]["VpcConfig"], OWN)
        self.assertIn(
            POLICY, str(resources["ApiRole"]["Properties"]["ManagedPolicyArns"])
        )

    def test_joining_alone_publishes_a_version_the_alias_moves_to(self):
        before = self.translated(yaml_parse(SERVERLESS))
        after = self.translated(self.attached(SERVERLESS)[0])

        self.assertNotEqual(self.versions(before), self.versions(after))

    def test_a_network_the_globals_declare_is_the_functions_own(self):
        template, joined = self.attached(GLOBALS)

        self.assertEqual(joined, [])
        self.assertNotIn("VpcConfig", str(template["Resources"]))

    def test_a_raw_function_joins_and_its_role_may_create_interfaces(self):
        template, joined = self.attached(RAW)
        resources = template["Resources"]
        policies = resources["Role"]["Properties"]["ManagedPolicyArns"]

        self.assertEqual(joined, ["Elsewhere", "Worker"])
        self.assertEqual(resources["Worker"]["Properties"]["VpcConfig"], CONFIG)
        self.assertEqual(
            policies,
            ["arn:aws:iam::aws:policy/Own", {"Fn::Sub": network.POLICY_ARN}],
        )
        self.assertEqual(len(self.logged), 1)
        self.assertIn("the role of Elsewhere", self.logged[0])

    def test_attaching_twice_changes_nothing_more(self):
        template, _ = self.attached(RAW)

        self.assertEqual(network.attach(template, VPC), [])
        self.assertEqual(
            len(template["Resources"]["Role"]["Properties"]["ManagedPolicyArns"]), 2
        )

    def test_a_refused_permission_says_to_connect_again(self):
        refused = "role does not have permissions to call CreateNetworkInterface on EC2"

        self.assertIn("press Connect AWS again", network.explained(refused))
        self.assertEqual(network.explained("other"), "other")


class OriginTest(unittest.TestCase):
    def test_only_lambda_joins_a_vpc_and_neither_has_fixed_addresses(self):
        self.assertEqual(
            LambdaTarget.origin({}, {}), Origin("aws/lambda", joins="aws-vpc")
        )
        self.assertEqual(AmplifyTarget.origin({}, {}), Origin("aws/amplify"))
        self.assertEqual(LambdaTarget.addresses({}, {}), ())
        self.assertEqual(AmplifyTarget.addresses({}, {}), ())


class DeployTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(health, "get", lambda url: 200)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.built = self.root / workload.BUILT
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        (self.root / "template.yaml").write_text(SERVERLESS)
        self.calls: list[list[str]] = []

    def run_tool(self, args, cwd=None, env=None):
        self.calls.append(list(args))

        if args[1:2] == ["build"]:
            self.built.parent.mkdir(parents=True, exist_ok=True)
            self.built.write_text((self.root / "template.yaml").read_text())

        return "{}"

    def deploy(self, found: Network | None, variables: dict[str, str] | None = None):
        target = LambdaTarget()
        ctx = Context(
            repo_root=self.root,
            branch="develop",
            next_version="1.2.0",
            stage="dev",
            network=found,
        )
        target.environment(ctx, variables or {})

        with mock.patch.multiple(
            shell, run=self.run_tool, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            return target.deploy(ctx)

    def test_the_built_template_joins_and_the_tracked_one_stays(self):
        result = self.deploy(VPC, {"AP_API_URL": "https://platform.example.com"})
        built = yaml_parse(self.built.read_text())

        self.assertTrue(result.ok)
        self.assertEqual(built["Resources"]["Api"]["Properties"]["VpcConfig"], CONFIG)
        self.assertIn("ApApiUrl", built["Parameters"])
        self.assertEqual((self.root / "template.yaml").read_text(), SERVERLESS)

    def test_the_next_deploy_without_a_network_leaves_it(self):
        self.deploy(VPC)
        self.deploy(None)

        self.assertEqual(self.built.read_text(), SERVERLESS)

    def test_a_network_of_another_kind_is_not_joined(self):
        self.deploy(Network("other"))

        self.assertEqual(self.built.read_text(), SERVERLESS)

    def test_a_network_it_cannot_join_is_refused_before_the_build(self):
        for found, reason in (
            (Network("aws-vpc", "sa-east-1", ("subnet-1",), ("sg-1",)), "sa-east-1"),
            (Network("aws-vpc", "us-east-1"), "names no subnets"),
        ):
            with self.subTest(reason), self.assertRaisesRegex(DeployError, reason):
                self.deploy(found)

        self.assertFalse(any(call[1:2] == ["build"] for call in self.calls))
