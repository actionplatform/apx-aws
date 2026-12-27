import re
import unittest
from unittest import mock

import yaml
from action_platform.core.exception import DeployError

from apx_aws.lambda_.deploy.limits import stack_name
from apx_aws.lambda_.tools import cli
from apx_aws.shared.account.connect import template_of
from apx_aws.shared.naming.grants import AMPLIFY, LAMBDA
from apx_aws.shared.naming.installation import key_of
from apx_aws.shared.naming.naming import AppRef, Prefix, prefix_for


class ConnectStackTest(unittest.TestCase):
    def setUp(self):
        self.texts = {
            service: template_of(service).read_text() for service in (LAMBDA, AMPLIFY)
        }

    def test_each_target_has_its_own_role_path_and_policy(self):
        for service, text in self.texts.items():
            self.assertIn(
                f'"ap-${{Installation}}-${{OrganizationCode}}-{service.slug}"', text
            )
            self.assertIn(
                f'"/action-platform/${{Installation}}/${{Organization}}/{service.name}/"',
                text,
            )
            self.assertIn(f"PolicyName: {service.slug}", text)

        self.assertNotIn("amplify:", self.texts[LAMBDA])

        for other in ("lambda:", "s3:", "cloudformation:", "iam:CreateRole"):
            self.assertNotIn(other, self.texts[AMPLIFY])

    def test_a_role_trusts_the_apps_of_its_organization_alone(self):
        for text in self.texts.values():
            self.assertIn('"${Host}:sub": "org:${Organization}:project:*"', text)
            self.assertIn(
                '"aws:RequestTag/action-platform:prefix": "ap-${Organization}-*"', text
            )
            self.assertNotIn(":platform:", text)

    def test_the_oidc_provider_outlives_the_stack(self):
        for text in self.texts.values():
            provider = text.split("  Provider:\n", 1)[1].split("\n\n", 1)[0]

            self.assertIn("DeletionPolicy: Retain", provider)
            self.assertIn("UpdateReplacePolicy: Retain", provider)

    def test_amplify_apps_and_branches_are_scoped_by_the_prefix_tag(self):
        text = self.texts[AMPLIFY]

        for sid in (
            "AmplifyCreateAppWithItsOwnPrefix",
            "AmplifyCreateBranchWithItsOwnPrefix",
            "AmplifyOwnAppsAndBranches",
            "AmplifyDeploymentsAndJobs",
            "ReadinessSimulatesItself",
        ):
            self.assertIn(f"Sid: {sid}", text)

        self.assertIn(
            'aws:ResourceTag/action-platform:prefix: "${aws:PrincipalTag/action-platform:prefix}"',
            text,
        )


class GrantForTest(unittest.TestCase):
    URL = "https://platform.example.com"

    def test_the_stack_names_platform_organization_and_service(self):
        grant = cli.grant_for(f"{self.URL}/", "acme", "amplify")

        self.assertEqual(
            grant.stack, f"action-platform-{key_of(self.URL)}-acme-amplify-deploy"
        )

    def test_another_service_or_a_bad_organization_is_refused(self):
        for organization, service in (("acme", "ssm"), ("Acme/x", "lambda")):
            with self.assertRaises(DeployError):
                cli.grant_for(self.URL, organization, service)


class ProviderOfTest(unittest.TestCase):
    def test_the_provider_another_stack_made_is_reused(self):
        arn = "arn:aws:iam::123456789012:oidc-provider/platform.example.com"
        listed = {"OpenIDConnectProviderList": [{"Arn": arn}]}

        with mock.patch.object(cli.shell, "aws", return_value=listed):
            self.assertEqual(cli.provider_of("https://platform.example.com/"), arn)
            self.assertEqual(cli.provider_of("https://other.example.com"), "")


class Tagless(yaml.SafeLoader):
    pass


Tagless.add_multi_constructor(
    "!",
    lambda loader, suffix, node: (
        loader.construct_sequence(node)
        if isinstance(node, yaml.SequenceNode)
        else loader.construct_scalar(node)
    ),
)


class ConnectTaggingTest(unittest.TestCase):
    def setUp(self):
        template, amplify = (
            yaml.load(template_of(service).read_text(), Loader=Tagless)
            for service in (LAMBDA, AMPLIFY)
        )
        self.statements = {
            s["Sid"]: s
            for found in (amplify, template)
            for s in found["Resources"]["DeployRole"]["Properties"]["Policies"][0][
                "PolicyDocument"
            ]["Statement"]
        }
        self.version = template["Outputs"]["TemplateVersion"]["Value"]
        self.resources = template["Resources"]

    def actions(self, sid: str) -> list[str]:
        found = self.statements[sid]["Action"]

        return found if isinstance(found, list) else [found]

    def test_every_service_tags_only_the_apps_own_resources(self):
        for sid, action, owned in (
            (
                "TagOwnStacks",
                "cloudformation:TagResource",
                ":stack/${!aws:PrincipalTag/action-platform:prefix}-*",
            ),
            (
                "TagOwnFunctions",
                "lambda:TagResource",
                ":function:${!aws:PrincipalTag/action-platform:prefix}-*",
            ),
            (
                "TagOwnLogs",
                "logs:TagResource",
                ":log-group:/aws/lambda/${!aws:PrincipalTag/action-platform:prefix}-*",
            ),
            (
                "TagExecutionRoleWithItsOwnPrefix",
                "iam:TagRole",
                "/${!aws:PrincipalTag/action-platform:prefix}/*",
            ),
        ):
            with self.subTest(sid=sid):
                self.assertIn(action, self.actions(sid))
                self.assertTrue(self.statements[sid]["Resource"].endswith(owned))

    def test_tags_through_apis_amplify_and_the_tagging_api_carry_the_own_prefix(self):
        own = "${aws:PrincipalTag/action-platform:prefix}"

        for sid, action in (
            ("TagApisWithItsOwnPrefix", "apigateway:PUT"),
            ("TagWithItsOwnPrefix", "tag:TagResources"),
            ("AmplifyTagOwnAppsAndBranches", "amplify:TagResource"),
        ):
            with self.subTest(sid=sid):
                self.assertIn(action, self.actions(sid))
                self.assertEqual(
                    self.statements[sid]["Condition"]["StringEquals"][
                        "aws:RequestTag/action-platform:prefix"
                    ],
                    own,
                )

    def test_amplify_retags_only_what_already_carries_its_prefix(self):
        statement = self.statements["AmplifyTagOwnAppsAndBranches"]

        self.assertEqual(
            statement["Condition"]["StringEqualsIfExists"][
                "aws:ResourceTag/action-platform:prefix"
            ],
            "${aws:PrincipalTag/action-platform:prefix}",
        )
        self.assertNotIn(
            "amplify:TagResource", self.actions("AmplifyCreateAppWithItsOwnPrefix")
        )

    def test_amplify_reads_the_domains_of_its_own_apps_only(self):
        statement = self.statements["AmplifyOwnAppsAndBranches"]

        self.assertIn(
            "amplify:ListDomainAssociations", self.actions("AmplifyOwnAppsAndBranches")
        )
        self.assertEqual(
            statement["Condition"]["StringEquals"][
                "aws:ResourceTag/action-platform:prefix"
            ],
            "${aws:PrincipalTag/action-platform:prefix}",
        )

    def test_the_prefix_tag_cannot_be_removed(self):
        self.assertEqual(
            self.statements["UntagAllButThePrefix"]["Condition"],
            {"ForAllValues:StringNotEquals": {"aws:TagKeys": "action-platform:prefix"}},
        )

    def test_only_the_platforms_certificates_can_be_deleted(self):
        statement = self.statements["DeletePlatformCertificates"]

        self.assertEqual(
            self.actions("DeletePlatformCertificates"), ["acm:DeleteCertificate"]
        )
        self.assertEqual(
            statement["Condition"]["StringEquals"],
            {"aws:ResourceTag/action-platform:managed-by": "action-platform"},
        )
        self.assertNotIn("acm:DeleteCertificate", self.actions("DomainCertificates"))

    def test_a_function_can_be_put_in_a_vpc(self):
        boundary = self.resources["Boundary"]["Properties"]["PolicyDocument"]
        capped = {s["Sid"]: s for s in boundary["Statement"]}["JoinVpc"]

        self.assertEqual(
            set(capped["Action"]),
            {
                "ec2:CreateNetworkInterface",
                "ec2:DescribeNetworkInterfaces",
                "ec2:DescribeSubnets",
                "ec2:DeleteNetworkInterface",
                "ec2:AssignPrivateIpAddresses",
                "ec2:UnassignPrivateIpAddresses",
            },
        )
        self.assertEqual(
            set(self.actions("PutFunctionsInVpc")),
            {
                "ec2:DescribeNetworkInterfaces",
                "ec2:DescribeSecurityGroups",
                "ec2:DescribeSubnets",
                "ec2:DescribeVpcs",
                "ec2:GetSecurityGroupsForVpc",
            },
        )

    def test_the_template_version_says_the_policy_changed(self):
        self.assertEqual(self.version, "14")

    def test_the_role_and_provider_name_the_organization_but_never_a_prefix(self):
        for name in ("DeployRole", "Provider"):
            with self.subTest(name):
                tags = {
                    t["Key"]: t["Value"]
                    for t in self.resources[name]["Properties"]["Tags"]
                }

                self.assertEqual(tags["action-platform:organization"], "Organization")
                self.assertEqual(tags["action-platform:managed-by"], "action-platform")
                self.assertNotIn("action-platform:prefix", tags)


ACCOUNT = "123456789012"
TAG = "aws:PrincipalTag/action-platform:prefix"


def name_patterns(template: dict) -> list[str]:
    documents = [
        template["Resources"]["Boundary"]["Properties"]["PolicyDocument"],
        template["Resources"]["DeployRole"]["Properties"]["Policies"][0][
            "PolicyDocument"
        ],
    ]
    found = []

    for document in documents:
        for statement in document["Statement"]:
            resources = statement.get("Resource")
            resources = resources if isinstance(resources, list) else [resources]
            found += [r for r in resources if isinstance(r, str) and TAG in r]

    return found


def allows(pattern: str, prefix: str, arn: str) -> bool:
    filled = (
        pattern.replace("${!" + TAG + "}", prefix)
        .replace("${" + TAG + "}", prefix)
        .replace("${AWS::AccountId}", ACCOUNT)
    )
    expression = "".join(
        ".*" if c == "*" else "." if c == "?" else re.escape(c) for c in filled
    )

    return re.fullmatch(expression, arn) is not None


def arns_of(prefix: Prefix, scope: str = "prod") -> list[str]:
    stack = stack_name(prefix, scope)
    region = f"us-east-1:{ACCOUNT}"

    return [
        f"arn:aws:cloudformation:{region}:stack/{stack}/0a1b2c3d",
        f"arn:aws:lambda:{region}:function:{stack}-api",
        f"arn:aws:logs:{region}:log-group:/aws/lambda/{stack}-api:*",
        f"arn:aws:dynamodb:{region}:table/{stack}-orders",
        f"arn:aws:s3:::{stack}-assets/index.html",
        f"arn:aws:sqs:{region}:{stack}-jobs",
        f"arn:aws:iam::{ACCOUNT}:role/action-platform/{prefix.value}/{stack}-Role",
    ]


def new(organization: str, app: str) -> Prefix:
    return prefix_for(AppRef(organization, "any", app), "")


def legacy(organization: str, project: str, app: str) -> Prefix:
    ref = AppRef(organization, project, app)

    return prefix_for(ref, ref.legacy_prefix)


class PrefixCollisionTest(unittest.TestCase):
    def setUp(self):
        self.patterns = name_patterns(
            yaml.load(template_of(LAMBDA).read_text(), Loader=Tagless)
        )

    def reaches(self, session: Prefix, arn: str) -> bool:
        return any(allows(p, session.value, arn) for p in self.patterns)

    def assert_apart(self, one: Prefix, other: Prefix):
        for session, owner in ((one, other), (other, one)):
            for arn in arns_of(owner):
                with self.subTest(session=session.value, arn=arn):
                    self.assertFalse(self.reaches(session, arn))

    def test_every_name_pattern_ends_on_the_prefix_and_a_separator(self):
        self.assertTrue(self.patterns)

        for pattern in self.patterns:
            with self.subTest(pattern=pattern):
                self.assertRegex(pattern, r"prefix\}[-/]")

    def test_an_app_reaches_every_resource_it_names(self):
        for session in (new("acme", "web"), legacy("acme", "shop", "web")):
            for arn in arns_of(session):
                with self.subTest(arn=arn):
                    self.assertTrue(self.reaches(session, arn))

    def test_web_and_web_x_stay_apart(self):
        self.assert_apart(new("acme", "web"), new("acme", "web-x"))

    def test_a_new_app_and_names_made_before_starting_like_it_stay_apart(self):
        self.assert_apart(new("acme", "web"), legacy("acme", "web", "x"))

    def test_a_legacy_prefix_and_the_new_app_spelling_it_stay_apart(self):
        self.assert_apart(legacy("acme", "shop", "web"), new("acme", "shop-web"))
        self.assert_apart(legacy("acme", "shop", "web"), new("acme", "shop-web-x"))

    def test_one_organization_does_not_reach_another_starting_like_it(self):
        self.assert_apart(new("acme", "x-web"), new("acme-x", "web"))
