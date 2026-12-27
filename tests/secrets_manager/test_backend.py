from __future__ import annotations

import base64
import json
import unittest
from datetime import datetime, timezone
from typing import Any
from unittest import mock

import boto3
from action_platform.core.secrets import SecretBackendError, SecretRef
from botocore.stub import Stubber

from apx_aws.secrets_manager import CONNECT_TEMPLATE, SecretsManagerBackend
from apx_aws.secrets_manager.settings import SecretsManagerSettings
from apx_aws.shared.naming.grants import SECRETS_MANAGER, Grant
from apx_aws.shared.naming.installation import key_of

ISSUER = "https://platform.example.com"
KEY = key_of(ISSUER)
ACCOUNT = "123456789012"
GRANT = Grant(SECRETS_MANAGER, KEY, "acme")
ROLE = GRANT.arn(ACCOUNT)
ROOT = f"ap-{KEY}/acme/secretsmanager"
REF = SecretRef("app1", "prod", "DB_URL")
NAME = f"{ROOT}/app1/prod/DB_URL"
VERSION = "11111111-2222-3333-4444-555555555555"
WHEN = datetime(2026, 12, 1, tzinfo=timezone.utc)
CREDENTIALS = {
    "Credentials": {
        "AccessKeyId": "ASIAEXAMPLEEXAMPLE00",
        "SecretAccessKey": "secret-access-key-example",
        "SessionToken": "session-token-example",
        "Expiration": datetime(2030, 1, 1, tzinfo=timezone.utc),
    }
}
CREATE = {
    "Name": NAME,
    "SecretString": "postgres://x",
    "Tags": [
        {"Key": "action-platform:managed-by", "Value": "action-platform"},
        {"Key": "action-platform:app", "Value": "app1"},
        {"Key": "action-platform:scope", "Value": "prod"},
    ],
}
PUT = {"SecretId": NAME, "SecretString": "postgres://x"}
SCHEDULED = "InvalidRequestException"
GONE = "ResourceNotFoundException"


def token(_audience: str) -> str:
    body = json.dumps({"iss": ISSUER, "sub": "org:acme:platform:secrets"}).encode()

    return f"header.{base64.urlsafe_b64encode(body).decode().rstrip('=')}.signature"


class Clients:
    def __init__(self) -> None:
        keys = {"aws_access_key_id": "x", "aws_secret_access_key": "x"}
        self.sts = boto3.client("sts", region_name="us-east-1", **keys)
        self.sm = boto3.client("secretsmanager", region_name="us-east-1", **keys)
        self.made: list[str] = []
        self.sts_stub = Stubber(self.sts)
        self.sm_stub = Stubber(self.sm)

    def make(self, service: str, **_: Any) -> Any:
        self.made.append(service)

        return self.sts if service == "sts" else self.sm

    def assumes(self, role: str = ROLE) -> None:
        self.sts_stub.add_response(
            "assume_role_with_web_identity",
            CREDENTIALS,
            {
                "RoleArn": role,
                "RoleSessionName": "action-platform-secrets",
                "WebIdentityToken": token(""),
                "DurationSeconds": 3600,
            },
        )

    def __enter__(self) -> Clients:
        self.sts_stub.activate()
        self.sm_stub.activate()

        return self

    def __exit__(self, *_: object) -> None:
        self.sts_stub.assert_no_pending_responses()
        self.sm_stub.assert_no_pending_responses()
        self.sts_stub.deactivate()
        self.sm_stub.deactivate()


class Case(unittest.TestCase):
    def setUp(self):
        self.clients = self.enterContext(Clients())
        self.backend = SecretsManagerBackend(
            {"account": ACCOUNT}, token, self.clients.make
        )
        self.stub = self.clients.sm_stub
        self.slept: list[float] = []

    def assumed(self) -> None:
        self.clients.assumes()
        self.backend.store.sleep = self.slept.append

    def scheduled(self) -> None:
        self.stub.add_response(
            "describe_secret", {"Name": NAME, "DeletedDate": WHEN}, {"SecretId": NAME}
        )


class PutTest(Case):
    def setUp(self):
        super().setUp()
        self.assumed()

    def test_an_existing_secret_gets_a_new_version(self):
        self.stub.add_response("put_secret_value", {"VersionId": VERSION}, PUT)

        self.assertEqual(self.backend.put(REF, "postgres://x").version, VERSION)

    def test_a_new_name_is_created_with_its_tags(self):
        self.stub.add_client_error("put_secret_value", GONE, expected_params=PUT)
        self.stub.add_response("create_secret", {"VersionId": VERSION}, CREATE)

        self.assertEqual(self.backend.put(REF, "postgres://x").version, VERSION)

    def test_a_deleted_name_is_restored_and_written(self):
        self.stub.add_client_error("put_secret_value", SCHEDULED, expected_params=PUT)
        self.scheduled()
        self.stub.add_response("restore_secret", {}, {"SecretId": NAME})
        self.stub.add_response("put_secret_value", {"VersionId": VERSION}, PUT)

        self.assertEqual(self.backend.put(REF, "postgres://x").version, VERSION)
        self.assertEqual(len(self.slept), 1)

    def test_a_secret_created_meanwhile_is_written(self):
        self.stub.add_client_error("put_secret_value", GONE)
        self.stub.add_client_error("create_secret", "ResourceExistsException")
        self.stub.add_response("put_secret_value", {"VersionId": VERSION}, PUT)

        self.assertEqual(self.backend.put(REF, "postgres://x").version, VERSION)

    def test_a_refusal_names_the_code_without_the_value(self):
        self.stub.add_client_error("put_secret_value", "AccessDeniedException", "no")

        with self.assertRaisesRegex(
            SecretBackendError, "AccessDeniedException"
        ) as caught:
            self.backend.put(REF, "hunter2-secret")

        self.assertNotIn("hunter2-secret", str(caught.exception))

    def test_it_stops_retrying(self):
        for _ in range(4):
            self.stub.add_client_error("put_secret_value", SCHEDULED)
            self.scheduled()
            self.stub.add_response("restore_secret", {}, {"SecretId": NAME})

        self.stub.add_client_error("put_secret_value", SCHEDULED)

        with self.assertRaisesRegex(SecretBackendError, SCHEDULED):
            self.backend.put(REF, "postgres://x")


class ReadAndDeleteTest(Case):
    def setUp(self):
        super().setUp()
        self.assumed()

    def test_get_reads_the_text_value(self):
        self.stub.add_response(
            "get_secret_value", {"SecretString": "postgres://x"}, {"SecretId": NAME}
        )

        self.assertEqual(self.backend.get(REF), "postgres://x")

    def test_get_of_a_missing_or_deleted_secret_is_no_value(self):
        self.stub.add_client_error("get_secret_value", GONE)
        self.stub.add_client_error("get_secret_value", SCHEDULED)
        self.scheduled()

        for _ in range(2):
            with self.assertRaisesRegex(SecretBackendError, "no value for DB_URL"):
                self.backend.get(REF)

    def test_delete_keeps_a_recovery_window(self):
        self.stub.add_response(
            "delete_secret", {}, {"SecretId": NAME, "RecoveryWindowInDays": 30}
        )

        self.backend.delete(REF)

    def test_delete_of_nothing_or_of_a_deleted_secret_is_not_an_error(self):
        self.stub.add_client_error("delete_secret", GONE)
        self.stub.add_client_error("delete_secret", SCHEDULED)
        self.scheduled()

        self.backend.delete(REF)
        self.backend.delete(REF)

    def test_another_invalid_request_on_delete_is_an_error(self):
        self.stub.add_client_error("delete_secret", SCHEDULED, "has replicas")
        self.stub.add_response("describe_secret", {"Name": NAME}, {"SecretId": NAME})

        with self.assertRaisesRegex(SecretBackendError, "has replicas"):
            self.backend.delete(REF)

    def test_list_keeps_only_what_sits_right_under_the_scope(self):
        path = f"{ROOT}/app1/prod/"
        asked = {"Filters": [{"Key": "name", "Values": [path]}], "MaxResults": 100}
        self.stub.add_response(
            "list_secrets",
            {
                "SecretList": [
                    {
                        "Name": NAME,
                        "LastChangedDate": WHEN,
                        "SecretVersionsToStages": {VERSION: ["AWSCURRENT"]},
                    },
                    {"Name": f"{path}a/b"},
                ],
                "NextToken": "page2",
            },
            asked,
        )
        self.stub.add_response(
            "list_secrets",
            {"SecretList": [{"Name": f"{path}API_KEY"}]},
            {**asked, "NextToken": "page2"},
        )

        found = self.backend.list("app1", "prod")

        self.assertEqual([m.ref.name for m in found], ["DB_URL", "API_KEY"])
        self.assertEqual((found[0].version, found[0].updated_at), (VERSION, WHEN))

    def test_metadata_of_a_deleted_secret_is_none(self):
        self.scheduled()

        self.assertIsNone(self.backend.metadata(REF))

    def test_metadata_reads_the_current_version(self):
        self.stub.add_response(
            "describe_secret",
            {"Name": NAME, "VersionIdsToStages": {VERSION: ["AWSCURRENT"]}},
            {"SecretId": NAME},
        )

        self.assertEqual(self.backend.metadata(REF).version, VERSION)


class CheckTest(Case):
    def test_assumes_writes_reads_and_deletes_at_once(self):
        self.clients.assumes()
        name = f"{ROOT}/_check/probe"
        self.stub.add_client_error("put_secret_value", GONE)
        self.stub.add_response("create_secret", {"VersionId": VERSION})
        self.stub.add_response("get_secret_value", {"SecretString": "probe"})
        self.stub.add_response(
            "delete_secret",
            {},
            {"SecretId": name, "ForceDeleteWithoutRecovery": True},
        )

        with mock.patch("secrets.token_hex", return_value="probe"):
            found = self.backend.check()

        self.assertEqual(found.status, "connected")
        self.assertEqual(
            found.steps,
            [("assume role", True), ("write", True), ("read", True), ("delete", True)],
        )


class InputTest(Case):
    def test_a_custom_role_is_the_one_asked_and_stays_under_the_organization(self):
        role = "arn:aws:iam::123456789012:role/mine"
        self.clients.assumes(role)
        backend = SecretsManagerBackend({"role": role}, token, self.clients.make)

        self.assertEqual(backend.name_of(REF), NAME)

    def test_bad_input_is_refused_before_any_call(self):
        with self.assertRaisesRegex(SecretBackendError, "secret name"):
            self.backend.get(SecretRef("app1", "prod", "DB URL"))

        with self.assertRaisesRegex(SecretBackendError, "65536"):
            self.backend.put(REF, "x" * 65537)

        with self.assertRaisesRegex(SecretBackendError, "ActionPlatformSecretsManager"):
            SecretsManagerSettings.parse({})

        self.assertEqual(self.clients.made, [])


class ConnectTest(unittest.TestCase):
    def test_the_form_asks_only_for_the_account(self):
        (option,) = SecretsManagerBackend.options

        self.assertEqual((option.key, option.required), ("account", True))
        self.assertIn("GRANT=secretsmanager-secrets", option.action_copy)
        self.assertIn("backends/aws-secrets-manager/connect.yaml", option.action_copy)

    def test_the_stack_is_keyed_and_scoped_to_its_own_secrets(self):
        text = CONNECT_TEMPLATE.read_text(encoding="utf-8")

        self.assertIn(
            '"ap-${Installation}-${OrganizationCode}-secretsmanager-secrets"', text
        )
        self.assertIn('"${Host}:sub": "org:${Organization}:platform:secrets"', text)
        self.assertIn(
            "secret:ap-${Installation}/${Organization}/secretsmanager/*", text
        )
        self.assertIn("secretsmanager:ForceDeleteWithoutRecovery", text)
        self.assertNotIn("Organizations", text)
        self.assertNotIn("ssm:", text)
