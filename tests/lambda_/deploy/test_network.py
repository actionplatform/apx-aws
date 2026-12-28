import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.abc.network import Network, Origin
from action_platform.core.context import Check, Context
from action_platform.core.exception import DeployError
from samcli.yamlhelper import yaml_parse
from samtranslator.translator.transform import transform

from apx_aws.amplify.deploy.target import AmplifyTarget
from apx_aws.lambda_.checks.network import NetworkCheck
from apx_aws.lambda_.checks.permissions import statements_of
from apx_aws.lambda_.deploy import network, workload
from apx_aws.lambda_.deploy.readiness import ReadinessGates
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
            return transform(
                template,
                {},
                mock.Mock(
                    load=lambda: {
                        POLICY: f"arn:aws:iam::aws:policy/service-role/{POLICY}"
                    }
                ),
            )["Resources"]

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

    def test_values_handed_again_publish_a_version(self):
        def handed():
            template = yaml_parse(SERVERLESS)
            workload.inject(template, ["DATABASE_URL"])

            return self.versions(self.translated(template))

        self.assertNotEqual(handed(), handed())

    def test_the_version_follows_the_network_and_nothing_else(self):
        joined = self.versions(self.translated(self.attached(SERVERLESS)[0]))
        tagged = self.translated(
            self.attached(
                SERVERLESS.replace(
                    "      AutoPublishAlias: live\n",
                    "      AutoPublishAlias: live\n      Tags: {team: a}\n",
                )
            )[0]
        )
        moved = yaml_parse(SERVERLESS)
        network.attach(moved, replace(VPC, security_groups=("sg-2",)))

        self.assertEqual(joined, self.versions(tagged))
        self.assertNotEqual(joined, self.versions(self.translated(moved)))

    def test_a_function_that_left_keeps_the_role_it_had(self):
        joined = self.translated(self.attached(SERVERLESS)[0])
        left = yaml_parse(SERVERLESS)
        network.keep(left, {"Api"})
        after = self.translated(left)

        self.assertEqual(joined["ApiRole"], after["ApiRole"])
        self.assertNotIn("VpcConfig", after["Api"]["Properties"])
        self.assertNotEqual(self.versions(joined), self.versions(after))

    def test_a_policy_kept_joins_the_ones_the_function_names(self):
        for given, kept in (
            ("Policies: Own", ["Own", POLICY]),
            ("Policies: [Own]", ["Own", POLICY]),
            (f"Policies: [{POLICY}]", [POLICY]),
        ):
            template = yaml_parse(
                SERVERLESS.replace("AutoPublishAlias: live", given, 1)
            )
            network.keep(template, {"Api"})

            with self.subTest(given):
                self.assertEqual(
                    template["Resources"]["Api"]["Properties"]["Policies"], kept
                )

    def test_a_raw_function_that_left_keeps_the_policy_on_its_role(self):
        template = yaml_parse(RAW)
        network.keep(template, {"Worker"})
        resources = template["Resources"]

        self.assertIn(POLICY, str(resources["Role"]["Properties"]["ManagedPolicyArns"]))
        self.assertNotIn("VpcConfig", resources["Worker"]["Properties"])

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


class UsableTest(unittest.TestCase):
    def usable(self, subnets: dict[str, str]) -> tuple[str, ...]:
        answer = {
            "Subnets": [
                {"SubnetId": name, "AvailabilityZoneId": zone}
                for name, zone in subnets.items()
            ]
        }

        with mock.patch.object(shell, "aws", return_value=answer) as called:
            found = network.usable(
                replace(VPC, subnets=tuple(subnets)), "us-east-1", {"KEY": "x"}
            )

        self.assertEqual(
            called.call_args.args, ("ec2", "describe-subnets", "--subnet-ids", *subnets)
        )

        return found.subnets

    def test_the_zone_aws_says_not_to_use_is_left_out(self):
        self.assertEqual(
            self.usable({"a": "use1-az1", "b": "use1-az3", "c": "use1-az2"}),
            ("a", "c"),
        )

        with self.assertRaisesRegex(DeployError, "no subnet a Lambda function can use"):
            self.usable({"b": "use1-az3"})

    def test_the_limit_of_lambda_keeps_every_zone(self):
        crowded = {f"a{i:02}": "use1-az1" for i in range(20)}

        found = self.usable({**crowded, "z": "use1-az2"})

        self.assertEqual(len(found), 16)
        self.assertIn("z", found)

    def test_a_refused_read_says_to_connect_again(self):
        error = DeployError("not authorized to perform: ec2:DescribeSubnets")

        with (
            mock.patch.object(shell, "aws", side_effect=error),
            self.assertRaisesRegex(DeployError, "press Connect AWS again"),
        ):
            network.usable(VPC, "us-east-1", None)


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
        self.outputs: dict[str, str] = {}

    def answer(self, args: list[str]) -> dict:
        if args[1:3] == ["ec2", "describe-subnets"]:
            return {
                "Subnets": [
                    {"SubnetId": "subnet-1", "AvailabilityZoneId": "use1-az1"},
                    {"SubnetId": "subnet-2", "AvailabilityZoneId": "use1-az2"},
                ]
            }

        if args[1:3] == ["cloudformation", "describe-stacks"]:
            outputs = [
                {"OutputKey": k, "OutputValue": v} for k, v in self.outputs.items()
            ]

            return {"Stacks": [{"StackStatus": "UPDATE_COMPLETE", "Outputs": outputs}]}

        return {}

    def run_tool(self, args, cwd=None, env=None):
        self.calls.append(list(args))

        if args[1:2] == ["build"]:
            self.built.parent.mkdir(parents=True, exist_ok=True)
            self.built.write_text((self.root / "template.yaml").read_text())

        if args[1:2] == ["deploy"]:
            deployed = yaml_parse(self.built.read_text())
            self.outputs = {
                key: found["Value"]
                for key, found in (deployed.get("Outputs") or {}).items()
            }

        return json.dumps(self.answer(args))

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

    def test_the_deploys_after_it_leave_and_keep_the_policy(self):
        self.deploy(VPC)

        for _ in range(2):
            self.deploy(None)
            built = yaml_parse(self.built.read_text())
            api = built["Resources"]["Api"]["Properties"]

            self.assertNotIn("VpcConfig", api)
            self.assertNotIn("Environment", api)
            self.assertEqual(api["Policies"], [POLICY])
            self.assertEqual(self.outputs, {network.JOINED: "Api"})

    def test_a_function_that_never_joined_is_left_alone(self):
        self.deploy(None)

        self.assertEqual(self.built.read_text(), SERVERLESS)
        self.assertFalse(any(call[1:2] == ["ec2"] for call in self.calls))

    def test_joining_warns_about_the_internet(self):
        with mock.patch.object(network, "emit") as logged:
            self.deploy(VPC)

        self.assertIn("loses outbound internet", logged.call_args.args[0])

    def test_readiness_simulates_what_a_vpc_needs_only_with_a_network(self):
        for found, simulated in ((VPC, True), (None, False)):
            ctx = Context(
                repo_root=self.root,
                branch="develop",
                next_version="1.2.0",
                stage="dev",
                network=found,
            )
            spec = LambdaTarget().spec(ctx)
            wanted = statements_of(spec, "123456789012", "us-east-1")

            with self.subTest(simulated):
                self.assertEqual(
                    (list(network.DEPLOYER_ACTIONS), ["*"]) in wanted, simulated
                )

    def test_readiness_warns_about_a_vpc_in_another_region(self):
        for found, answered in (
            (None, None),
            (Network("other", "sa-east-1"), None),
            (Network("aws-vpc", "us-east-1"), (True, "error")),
            (Network("aws-vpc", "sa-east-1"), (False, "warning")),
        ):
            ctx = Context(
                repo_root=self.root,
                branch="develop",
                next_version="1.2.0",
                stage="dev",
                network=found,
            )
            check = NetworkCheck().run(LambdaTarget().spec(ctx))

            with self.subTest(found):
                self.assertEqual(check and (check.ok, check.severity), answered)

    def test_the_warning_does_not_stop_the_checks_after_it(self):
        ctx = Context(
            repo_root=self.root,
            branch="develop",
            next_version="1.2.0",
            stage="dev",
            network=Network("aws-vpc", "sa-east-1"),
        )

        with mock.patch(
            "apx_aws.lambda_.checks.tooling.ToolCheck.run",
            return_value=Check("tool.x", True, "installed"),
        ):
            checks, passed = ReadinessGates(LambdaTarget())._static(
                LambdaTarget().spec(ctx)
            )

        self.assertTrue(passed)
        self.assertIn("aws.network", [check.id for check in checks])

    def test_a_network_of_another_kind_is_not_joined(self):
        self.deploy(Network("other"))

        self.assertEqual(self.built.read_text(), SERVERLESS)

    def test_a_network_it_cannot_join_is_refused_before_the_build(self):
        for found, reason in (
            (Network("aws-vpc", "sa-east-1", ("subnet-1",), ("sg-1",)), "sa-east-1"),
            (Network("aws-vpc", "us-east-1"), "names no subnets"),
            (replace(VPC, security_groups=tuple("123456")), "Lambda takes 5"),
        ):
            with self.subTest(reason), self.assertRaisesRegex(DeployError, reason):
                self.deploy(found)

        self.assertFalse(any(call[1:2] == ["build"] for call in self.calls))
