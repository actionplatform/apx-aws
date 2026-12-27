from __future__ import annotations

import unittest
from datetime import datetime, timezone
from importlib.metadata import entry_points
from typing import Any
from unittest import mock

import boto3
from action_platform.core.secrets import SecretBackendError, SecretRef
from botocore.stub import ANY, Stubber

from apx_aws.ssm import CONNECT_TEMPLATE, SsmBackend
from apx_aws.ssm.check import ConnectionCheck
from apx_aws.ssm.session import AwsUnavailable
from apx_aws.ssm.settings import SsmSettings

ROLE = "arn:aws:iam::123456789012:role/action-platform/ActionPlatformSecrets"
SETTINGS = {"role": ROLE, "region": "eu-west-1", "account": "123456789012"}
REF = SecretRef("app1", "prod", "DB_URL")
NAME = "/action-platform/app1/prod/DB_URL"
CREDENTIALS = {
    "Credentials": {
        "AccessKeyId": "ASIAEXAMPLEEXAMPLE00",
        "SecretAccessKey": "secret-access-key-example",
        "SessionToken": "session-token-example",
        "Expiration": datetime(2030, 1, 1, tzinfo=timezone.utc),
    }
}
TAGGED = {
    "ResourceType": "Parameter",
    "ResourceId": NAME,
    "Tags": [
        {"Key": "action-platform:managed-by", "Value": "action-platform"},
        {"Key": "action-platform:app", "Value": "app1"},
        {"Key": "action-platform:scope", "Value": "prod"},
    ],
}
ANY_PUT = {
    "Name": NAME,
    "Value": ANY,
    "Type": "SecureString",
    "Overwrite": True,
    "Tier": "Standard",
}
WHEN = datetime(2026, 12, 1, tzinfo=timezone.utc)


def token(_audience: str) -> str:
    return "header.eyJzdWIiOiJvcmc6YWNtZTpwcm9qZWN0OmNvcmU6YXBwOndlYiJ9.signature"


class Clients:
    def __init__(self) -> None:
        self.sts = boto3.client(
            "sts",
            region_name="eu-west-1",
            aws_access_key_id="x",
            aws_secret_access_key="x",
        )
        self.ssm = boto3.client(
            "ssm",
            region_name="eu-west-1",
            aws_access_key_id="x",
            aws_secret_access_key="x",
        )
        self.made: list[tuple[str, dict[str, Any]]] = []
        self.sts_stub = Stubber(self.sts)
        self.ssm_stub = Stubber(self.ssm)

    def make(self, service: str, **kwargs: Any) -> Any:
        self.made.append((service, kwargs))

        return self.sts if service == "sts" else self.ssm

    def assumes(self) -> None:
        self.sts_stub.add_response(
            "assume_role_with_web_identity",
            CREDENTIALS,
            {
                "RoleArn": ROLE,
                "RoleSessionName": "action-platform-secrets",
                "WebIdentityToken": token("sts.amazonaws.com"),
                "DurationSeconds": 3600,
            },
        )

    def __enter__(self) -> Clients:
        self.sts_stub.activate()
        self.ssm_stub.activate()

        return self

    def __exit__(self, *_: object) -> None:
        self.sts_stub.assert_no_pending_responses()
        self.ssm_stub.assert_no_pending_responses()
        self.sts_stub.deactivate()
        self.ssm_stub.deactivate()


class SettingsTest(unittest.TestCase):
    def test_defaults_to_us_east_1_and_the_standard_tier(self):
        found = SsmSettings.parse({"role": ROLE})

        self.assertEqual(found, SsmSettings(ROLE, "us-east-1", "Standard"))
        self.assertEqual(found.limit, 4096)

    def test_the_advanced_tier_holds_8_kb(self):
        found = SsmSettings.parse({**SETTINGS, "tier": "Advanced"})

        self.assertEqual((found.tier, found.limit), ("Advanced", 8192))

    def test_a_missing_or_malformed_role_is_refused(self):
        for role in ("", "12345", "arn:aws:iam::1:role/x"):
            with self.assertRaisesRegex(SecretBackendError, "ActionPlatformSecrets"):
                SsmSettings.parse({"role": role})

    def test_the_account_id_names_the_connect_stack_role(self):
        for settings in (
            {"account": "123456789012"},
            {"account": " 123456789012 ", "role": ""},
            {"role": "123456789012"},
            {"account": ROLE},
        ):
            self.assertEqual(SsmSettings.parse(settings).role, ROLE)

    def test_a_role_given_wins_over_the_account(self):
        other = "arn:aws:iam::210987654321:role/mine"
        found = SsmSettings.parse({"account": "123456789012", "role": other})

        self.assertEqual(found.role, other)

    def test_a_bad_region_or_tier_is_refused(self):
        with self.assertRaisesRegex(SecretBackendError, "region"):
            SsmSettings.parse({**SETTINGS, "region": "moon"})

        with self.assertRaisesRegex(SecretBackendError, "tier"):
            SsmSettings.parse({**SETTINGS, "tier": "premium"})


class BackendTest(unittest.TestCase):
    def setUp(self):
        self.clients = self.enterContext(Clients())
        self.backend = SsmBackend(SETTINGS, token, self.clients.make)

    def test_is_registered_under_its_slug(self):
        found = entry_points(group="action_platform.secret_backend")

        self.assertIs(found["aws-ssm"].load(), SsmBackend)

    def test_put_writes_a_secure_string_with_the_assumed_credentials(self):
        self.clients.assumes()
        self.clients.ssm_stub.add_response(
            "put_parameter",
            {"Version": 3, "Tier": "Standard"},
            {
                "Name": NAME,
                "Value": "postgres://x",
                "Type": "SecureString",
                "Overwrite": True,
                "Tier": "Standard",
            },
        )
        self.clients.ssm_stub.add_response("add_tags_to_resource", {}, {**TAGGED})

        found = self.backend.put(REF, "postgres://x")

        self.assertEqual(found.version, "3")
        self.assertEqual(
            self.clients.made[1][1]["aws_session_token"], "session-token-example"
        )
        self.assertEqual(self.clients.made[1][1]["region_name"], "eu-west-1")

    def test_a_refused_tag_call_keeps_the_written_value(self):
        self.clients.assumes()
        self.clients.ssm_stub.add_response(
            "put_parameter", {"Version": 4, "Tier": "Standard"}, ANY_PUT
        )
        self.clients.ssm_stub.add_client_error(
            "add_tags_to_resource", "AccessDeniedException", "denied", 400, TAGGED
        )

        with self.assertLogs("apx_aws.ssm.store", "WARNING") as logged:
            found = self.backend.put(REF, "postgres://x")

        self.assertEqual(found.version, "4")
        self.assertIn("AccessDeniedException", logged.output[0])

    def test_a_value_over_the_tier_limit_is_refused_before_any_call(self):
        with self.assertRaisesRegex(SecretBackendError, "4096") as caught:
            self.backend.put(REF, "x" * 4097)

        self.assertNotIn("xxxx", str(caught.exception))
        self.assertEqual(self.clients.made, [])

    def test_get_decrypts_the_value(self):
        self.clients.assumes()
        self.clients.ssm_stub.add_response(
            "get_parameter",
            {"Parameter": {"Name": NAME, "Value": "postgres://x", "Version": 3}},
            {"Name": NAME, "WithDecryption": True},
        )

        self.assertEqual(self.backend.get(REF), "postgres://x")

    def test_get_of_a_missing_parameter_is_an_error(self):
        self.clients.assumes()
        self.clients.ssm_stub.add_client_error("get_parameter", "ParameterNotFound")

        with self.assertRaisesRegex(SecretBackendError, "no value for DB_URL in prod"):
            self.backend.get(REF)

    def test_delete_of_a_missing_parameter_is_not_an_error(self):
        self.clients.assumes()
        self.clients.ssm_stub.add_client_error("delete_parameter", "ParameterNotFound")

        self.backend.delete(REF)

    def test_an_aws_refusal_names_the_code_without_the_value(self):
        self.clients.assumes()
        self.clients.ssm_stub.add_client_error(
            "put_parameter", "AccessDeniedException", "not allowed"
        )

        with self.assertRaisesRegex(
            SecretBackendError, "AccessDeniedException"
        ) as caught:
            self.backend.put(REF, "hunter2-secret")

        self.assertNotIn("hunter2-secret", str(caught.exception))

    def test_list_reads_every_page_under_the_scope_without_values(self):
        self.clients.assumes()
        path = [
            {
                "Key": "Path",
                "Option": "OneLevel",
                "Values": ["/action-platform/app1/prod"],
            }
        ]
        self.clients.ssm_stub.add_response(
            "describe_parameters",
            {
                "Parameters": [{"Name": NAME, "Version": 2, "LastModifiedDate": WHEN}],
                "NextToken": "page2",
            },
            {"ParameterFilters": path, "MaxResults": 50},
        )
        self.clients.ssm_stub.add_response(
            "describe_parameters",
            {
                "Parameters": [
                    {"Name": "/action-platform/app1/prod/API_KEY", "Version": 1}
                ]
            },
            {"ParameterFilters": path, "MaxResults": 50, "NextToken": "page2"},
        )

        found = self.backend.list("app1", "prod")

        self.assertEqual([m.ref.name for m in found], ["DB_URL", "API_KEY"])
        self.assertEqual([m.version for m in found], ["2", "1"])
        self.assertEqual(found[0].updated_at, WHEN)

    def test_metadata_is_none_when_nothing_is_there(self):
        self.clients.assumes()
        self.clients.ssm_stub.add_response(
            "describe_parameters",
            {"Parameters": []},
            {"ParameterFilters": [{"Key": "Name", "Values": [NAME]}], "MaxResults": 50},
        )

        self.assertIsNone(self.backend.metadata(REF))

    def test_a_name_parameter_store_cannot_hold_is_refused(self):
        with self.assertRaisesRegex(SecretBackendError, "name"):
            self.backend.get(SecretRef("app1", "prod", "DB URL"))

    def test_credentials_are_assumed_once_per_backend(self):
        self.clients.assumes()

        for _ in range(2):
            self.clients.ssm_stub.add_client_error(
                "delete_parameter", "ParameterNotFound"
            )
            self.backend.delete(REF)

        self.assertEqual([s for s, _ in self.clients.made], ["sts", "ssm"])


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.clients = self.enterContext(Clients())

    def check(self, identity: Any = token) -> Any:
        backend = SsmBackend(SETTINGS, identity, self.clients.make)

        return ConnectionCheck(
            backend.role, "Standard", lambda: "/action-platform/_check/probe"
        ).run()

    def probe(self, read: str | None = None) -> None:
        name = "/action-platform/_check/probe"
        stub = self.clients.ssm_stub
        stub.add_response(
            "put_parameter",
            {"Version": 1},
            {
                "Name": name,
                "Value": ANY,
                "Type": "SecureString",
                "Overwrite": True,
                "Tier": "Standard",
            },
        )

        if read is None:
            stub.add_client_error("get_parameter", "AccessDeniedException", "denied")

            return

        stub.add_response("get_parameter", {"Parameter": {"Name": name, "Value": read}})
        stub.add_response("delete_parameter", {}, {"Name": name})

    def test_assumes_writes_reads_and_deletes(self):
        self.clients.assumes()

        with mock.patch("secrets.token_hex", return_value="probe-value"):
            self.probe(read="probe-value")
            found = self.check()

        self.assertEqual(found.status, "connected")
        self.assertEqual(
            found.steps,
            [("assume role", True), ("write", True), ("read", True), ("delete", True)],
        )

    def test_a_refused_assume_is_unauthorized_and_names_the_subject(self):
        self.clients.sts_stub.add_client_error(
            "assume_role_with_web_identity",
            "AccessDenied",
            "Not authorized to perform sts:AssumeRoleWithWebIdentity",
        )

        found = self.check()

        self.assertEqual(found.status, "unauthorized")
        self.assertIn("org:acme:project:core:app:web", found.detail)
        self.assertEqual(found.steps, [("assume role", False)])

    def test_a_refused_read_stops_at_that_step(self):
        self.clients.assumes()
        self.probe()

        found = self.check()

        self.assertEqual(found.status, "unauthorized")
        self.assertEqual(found.steps[-1], ("read", False))

    def test_a_different_value_read_back_is_an_error_and_still_deletes(self):
        self.clients.assumes()

        with mock.patch("secrets.token_hex", return_value="probe-value"):
            self.probe(read="other")
            found = self.check()

        self.assertEqual(found.status, "error")
        self.assertEqual(found.steps[-2:], [("read", False), ("delete", True)])

    def test_without_an_identity_the_assume_step_fails(self):
        found = self.check(identity=None)

        self.assertEqual(found.status, "error")
        self.assertEqual(found.steps, [("assume role", False)])


class ConnectTest(unittest.TestCase):
    def test_the_connect_form_is_one_account_field_with_the_cloudshell_button(self):
        (option,) = SsmBackend.options

        self.assertEqual((option.key, option.required), ("account", True))
        self.assertEqual(option.action_label, "Connect AWS")
        self.assertIn("console.aws.amazon.com/cloudshell", option.action_url)

    def test_the_command_deploys_the_secrets_stack_served_by_the_platform(self):
        command = SsmBackend.options[0].action_copy

        self.assertIn(
            "curl -fsSL {issuer}/api/v1/services/secrets/backends/aws-ssm/connect.yaml",
            command,
        )
        self.assertIn("--stack-name action-platform-secrets", command)
        self.assertIn("IssuerUrl={issuer} Organization={organization}", command)
        self.assertIn('"OidcProviderArn=$OIDC"', command)
        self.assertIn("list-open-id-connect-providers", command)
        self.assertTrue(
            command.endswith(
                "aws sts get-caller-identity --query Account --output text"
            )
        )

    def test_a_stack_that_owns_no_provider_reuses_the_one_in_the_account(self):
        command = SsmBackend.options[0].action_copy
        owned = command.index("describe-stack-resources")
        listed = command.index("list-open-id-connect-providers")

        self.assertLess(command.index("OidcProviderArn"), owned)
        self.assertLess(owned, listed)
        self.assertIn("LogicalResourceId=='Provider'", command)

    def test_a_stack_left_rolled_back_is_deleted_before_the_deploy(self):
        command = SsmBackend.options[0].action_copy

        self.assertIn("!= ROLLBACK_COMPLETE", command)
        self.assertLess(
            command.index("delete-stack"), command.index("cloudformation deploy")
        )
        self.assertLess(
            command.index("stack-delete-complete"),
            command.index("cloudformation deploy"),
        )

    def test_the_command_never_names_the_lambda_stack(self):
        self.assertNotIn("action-platform-connect ", SsmBackend.options[0].action_copy)


class PackagingTest(unittest.TestCase):
    def test_the_connect_stack_ships_with_the_package(self):
        text = CONNECT_TEMPLATE.read_text(encoding="utf-8")

        self.assertIn("RoleName: ActionPlatformSecrets", text)
        self.assertIn("OidcProviderArn", text)
        self.assertIn("parameter/action-platform/*", text)
        self.assertEqual(SsmBackend.connect_template, CONNECT_TEMPLATE)

    def test_the_role_and_provider_name_the_organization_but_never_a_prefix(self):
        text = CONNECT_TEMPLATE.read_text(encoding="utf-8")

        self.assertEqual(text.count("Key: action-platform:organization"), 2)
        self.assertEqual(text.count("Value: !Ref Organization"), 2)
        self.assertNotIn("action-platform:prefix", text)

    def test_the_role_trusts_only_the_secrets_subject_of_each_organization(self):
        text = CONNECT_TEMPLATE.read_text(encoding="utf-8")

        trust = text.split("AssumeRolePolicyDocument", 1)[1].split("Tags:", 1)[0]

        self.assertIn('"${Host}:sub": ["org:${Trusted}:platform:secrets"]', trust)
        self.assertIn("""- ':platform:secrets", "org:'""", trust)
        self.assertNotIn("StringLike", trust)
        self.assertNotIn(":*", trust)

    def test_without_boto3_the_backend_says_how_to_install_it(self):
        with mock.patch.dict("sys.modules", {"boto3": None}):
            backend = SsmBackend(SETTINGS, token)

            with self.assertRaisesRegex(AwsUnavailable, r"action-platform\[aws\]"):
                backend.get(REF)
