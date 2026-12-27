from __future__ import annotations

import base64
import json
import re
import unittest
from datetime import datetime, timezone
from importlib.resources import files
from typing import Any
from unittest import mock

import boto3
import yaml
from action_platform.database_provider import DatabaseProviderError, DatabaseSpec
from botocore.stub import ANY, Stubber

from apx_aws.rds import RdsProvider
from apx_aws.rds.naming import identifier_of, tags_of
from apx_aws.rds.settings import RdsSettings
from apx_aws.rds.state import state_of
from apx_aws.shared.naming.grants import RDS, Grant, digest_of
from apx_aws.shared.naming.installation import key_of

ISSUER = "https://platform.example.com"
KEY = key_of(ISSUER)
ACCOUNT = "123456789012"
ROLE = Grant(RDS, KEY, "acme").arn(ACCOUNT)
OLD_ROLE = f"arn:aws:iam::{ACCOUNT}:role/action-platform/ActionPlatformDatabases-{KEY}"
PASSWORD = "not-a-real-password"
SPEC = DatabaseSpec("acme", "shop", "api", "prod", "shop_prod", "app", PASSWORD)
NAME = identifier_of(SPEC, KEY)
HOST = f"{NAME}.example.eu-west-1.rds.amazonaws.com"
TAGS = [{"Key": k, "Value": v} for k, v in tags_of(SPEC, NAME).items()]
NETWORK = {"subnet_group": "apps", "security_groups": "sg-0a1, sg-0b2"}
CREATED = {
    "DBInstanceIdentifier": NAME,
    "DBInstanceClass": "db.t4g.micro",
    "Engine": "postgres",
    "EngineVersion": "17",
    "DBName": "shop_prod",
    "MasterUsername": "app",
    "MasterUserPassword": PASSWORD,
    "AllocatedStorage": 20,
    "StorageType": "gp3",
    "StorageEncrypted": True,
    "DeletionProtection": True,
    "PubliclyAccessible": False,
    "CopyTagsToSnapshot": True,
    "Tags": TAGS,
}


def issued(_audience: str) -> str:
    body = json.dumps({"iss": ISSUER, "sub": "org:acme:platform:databases"}).encode()

    return f"header.{base64.urlsafe_b64encode(body).decode().rstrip('=')}.signature"


def spec(**changes: Any) -> DatabaseSpec:
    return DatabaseSpec(**{**vars(SPEC), **changes})


def instance(status: str = "available", **changes: Any) -> dict[str, Any]:
    return {
        "DBInstanceIdentifier": NAME,
        "DBInstanceStatus": status,
        "DBName": "shop_prod",
        "MasterUsername": "app",
        "DeletionProtection": True,
        "Endpoint": {"Address": HOST, "Port": 5432},
        "TagList": TAGS,
        **changes,
    }


class ProviderCase(unittest.TestCase):
    def setUp(self):
        self.stubs: dict[str, Stubber] = {}

        for service in ("sts", "rds", "ec2"):
            client = boto3.client(
                service,
                region_name="eu-west-1",
                aws_access_key_id="x",
                aws_secret_access_key="x",
            )
            self.stubs[service] = self.enterContext(Stubber(client))

        self.made: list[tuple[str, dict[str, Any]]] = []
        self.rds = self.stubs["rds"]
        self.provider = self.connected()

    def tearDown(self):
        for stub in self.stubs.values():
            stub.assert_no_pending_responses()

    def connected(self, identity: Any = issued, **settings: str) -> RdsProvider:
        return RdsProvider(
            {"account": ACCOUNT, "region": "eu-west-1", **settings}, identity, self.make
        )

    def regions(self) -> list[str]:
        return [
            kwargs["region_name"] for service, kwargs in self.made if service == "rds"
        ]

    def make(self, service: str, **kwargs: Any) -> Any:
        self.made.append((service, kwargs))

        return self.stubs[service].client

    def assumes(self) -> None:
        self.stubs["sts"].add_response(
            "assume_role_with_web_identity",
            {
                "Credentials": {
                    "AccessKeyId": "ASIAEXAMPLEEXAMPLE00",
                    "SecretAccessKey": "secret-access-key-example",
                    "SessionToken": "session-token-example",
                    "Expiration": datetime(2030, 1, 1, tzinfo=timezone.utc),
                }
            },
            {
                "RoleArn": ROLE,
                "RoleSessionName": "action-platform-databases",
                "WebIdentityToken": issued(""),
                "DurationSeconds": 3600,
            },
        )

    def finds(self, found: dict[str, Any] | None, name: str = NAME) -> None:
        asked = {"DBInstanceIdentifier": name}

        if found is None:
            self.rds.add_client_error(
                "describe_db_instances", "DBInstanceNotFound", expected_params=asked
            )
        else:
            self.rds.add_response(
                "describe_db_instances", {"DBInstances": [found]}, asked
            )

    def protects(self, on: bool) -> None:
        self.rds.add_response(
            "modify_db_instance",
            {},
            {
                "DBInstanceIdentifier": NAME,
                "DeletionProtection": on,
                "ApplyImmediately": True,
            },
        )


class SettingsTest(unittest.TestCase):
    def test_only_the_account_is_needed(self):
        self.assertEqual(
            RdsSettings.parse({"account": f" {ACCOUNT} ", "region": ""}),
            RdsSettings(ACCOUNT, "us-east-1", "db.t4g.micro", "", ()),
        )

    def test_a_malformed_setting_is_refused(self):
        for key, value in (
            ("account", "12"),
            ("region", "moon"),
            ("instance_class", "small"),
            ("subnet_group", "a/b"),
            ("security_groups", "sg-0a1, 0.0.0.0/0"),
        ):
            with self.subTest(key), self.assertRaises(DatabaseProviderError):
                RdsSettings.parse({"account": ACCOUNT, key: value})

    def test_no_option_is_a_secret(self):
        asked = (*RdsProvider.options, *RdsProvider.asked("private"))

        self.assertEqual({option.kind for option in asked}, {"text"})

    def test_the_connection_asks_only_for_the_account(self):
        self.assertEqual([o.key for o in RdsProvider.options], ["account"])
        self.assertEqual(
            [o.key for o in RdsProvider.asked("private")],
            ["region", "instance_class", "subnet_group", "security_groups"],
        )
        self.assertFalse(any(o.required for o in RdsProvider.asked("private")))

    def test_a_database_settles_on_the_defaults_and_refuses_a_malformed_value(self):
        provider = RdsProvider({"account": ACCOUNT})

        self.assertEqual(
            provider.settle("private", {}),
            {"region": "us-east-1", "instance_class": "db.t4g.micro"},
        )

        with self.assertRaisesRegex(DatabaseProviderError, "moon"):
            provider.settle("private", {"region": "moon"})


class NamingTest(unittest.TestCase):
    def test_a_name_is_one_rds_takes(self):
        for found in (
            SPEC,
            spec(app="a" * 60, scope="b" * 60),
            spec(app="Web--API", scope="feature/1_x"),
            spec(app="a" * 33, scope="prod"),
        ):
            name = identifier_of(found, KEY)

            with self.subTest(name):
                self.assertRegex(name, r"^[a-z]([a-z0-9]|-(?!-|$)){0,62}$")
                self.assertTrue(name.startswith(f"ap-{KEY}-"))

    def test_two_databases_never_share_a_name(self):
        names = {
            identifier_of(found, KEY)
            for found in (
                SPEC,
                spec(organization="other"),
                spec(project="other"),
                spec(app="api-prod", scope="x"),
                spec(app="api", scope="prod-x"),
            )
        }

        self.assertEqual(len(names), 5)


class StateTest(unittest.TestCase):
    def test_a_status_reads_as_a_state(self):
        for status, host, expected in (
            ("creating", "", "pending"),
            ("available", "", "pending"),
            ("available", HOST, "ready"),
            ("backing-up", HOST, "ready"),
            ("rebooting", HOST, "pending"),
            ("incompatible-network", "", "error"),
            ("storage-full", HOST, "error"),
            ("deleting", HOST, "error"),
        ):
            with self.subTest(status, host=host):
                self.assertEqual(state_of(status, host), expected)


class EnsureTest(ProviderCase):
    def test_a_missing_instance_is_created_and_pending(self):
        self.assumes()
        self.finds(None)
        self.rds.add_response(
            "create_db_instance",
            {"DBInstance": instance("creating", Endpoint={})},
            CREATED,
        )

        found = self.provider.ensure(SPEC)

        self.assertEqual((found.external_ref, found.state), (NAME, "pending"))
        self.assertTrue(found.tls)
        self.assertEqual(self.made[1][1]["aws_session_token"], "session-token-example")
        self.assertEqual(self.made[1][1]["region_name"], "eu-west-1")

    def test_the_connection_places_and_sizes_the_instance(self):
        self.provider = self.connected(**NETWORK, instance_class="db.t4g.small")
        self.assumes()
        self.finds(None)
        self.rds.add_response(
            "create_db_instance",
            {"DBInstance": instance("creating")},
            {
                **CREATED,
                "DBInstanceClass": "db.t4g.small",
                "DBSubnetGroupName": "apps",
                "VpcSecurityGroupIds": ["sg-0a1", "sg-0b2"],
            },
        )

        self.provider.ensure(SPEC)

    def test_the_database_s_own_options_win_over_the_connection(self):
        self.provider = self.connected(**NETWORK, instance_class="db.t4g.small")
        self.assumes()
        self.finds(None)
        self.rds.add_response(
            "create_db_instance",
            {"DBInstance": instance("creating")},
            {
                **CREATED,
                "DBInstanceClass": "db.t4g.large",
                "DBSubnetGroupName": "other",
                "VpcSecurityGroupIds": ["sg-0c3"],
            },
        )

        self.provider.ensure(
            spec(
                options={
                    "region": "sa-east-1",
                    "instance_class": "db.t4g.large",
                    "subnet_group": "other",
                    "security_groups": "sg-0c3",
                }
            )
        )

        self.assertEqual(self.regions(), ["sa-east-1"])

    def test_two_databases_of_a_connection_live_in_their_own_regions(self):
        self.assumes()

        for region in ("sa-east-1", "eu-west-1", "sa-east-1"):
            self.finds(instance())
            self.provider.status(spec(options={"region": region}))

        self.assertEqual(self.regions(), ["sa-east-1", "eu-west-1"])

    def test_an_existing_instance_is_answered_untouched(self):
        self.assumes()
        self.finds(instance())
        self.finds(instance())

        first = self.provider.ensure(SPEC)
        again = self.provider.ensure(spec(external_ref=first.external_ref))

        self.assertEqual(first, again)
        self.assertEqual((first.state, first.host), ("ready", HOST))
        self.assertEqual(
            self.provider.url(SPEC, first),
            f"postgresql://app:{PASSWORD}@{HOST}:5432/shop_prod?sslmode=require",
        )

    def test_an_instance_that_is_gone_is_not_created_again(self):
        self.assumes()
        self.finds(None)

        found = self.provider.ensure(spec(external_ref=NAME))

        self.assertEqual(found.state, "error")

    def test_an_instance_another_call_created_first_is_answered(self):
        self.assumes()
        self.finds(None)
        self.rds.add_client_error("create_db_instance", "DBInstanceAlreadyExists")
        self.finds(instance("creating"))

        self.assertEqual(self.provider.ensure(SPEC).state, "pending")

    def test_an_instance_that_is_not_the_one_wanted_is_refused(self):
        for found, reason in (
            (instance(TagList=[]), "tags"),
            (instance("deleting"), "being deleted"),
            (instance(MasterUsername="other"), "username"),
        ):
            with self.subTest(reason):
                self.provider = self.connected()
                self.assumes()
                self.finds(found)

                with self.assertRaisesRegex(DatabaseProviderError, reason):
                    self.provider.ensure(SPEC)

    def test_what_rds_cannot_hold_is_refused_before_any_call(self):
        for changes in (
            {"engine": "mysql"},
            {"version": "14"},
            {"version": "latest"},
            {"password": "short"},
            {"password": "holds/a/slash"},
            {"password": "holds a space"},
        ):
            with self.subTest(changes):
                with self.assertRaises(DatabaseProviderError) as caught:
                    self.provider.ensure(spec(**changes))

                self.assertNotIn(
                    changes.get("password", PASSWORD), str(caught.exception)
                )

        self.assertEqual(self.made, [])

    def test_a_refused_create_names_the_code_without_the_password(self):
        self.assumes()
        self.finds(None)
        self.rds.add_client_error(
            "create_db_instance", "InstanceQuotaExceeded", "too many"
        )

        with self.assertRaisesRegex(
            DatabaseProviderError, "InstanceQuotaExceeded"
        ) as caught:
            self.provider.ensure(SPEC)

        self.assertNotIn(PASSWORD, str(caught.exception))


class DeleteTest(ProviderCase):
    def setUp(self):
        super().setUp()
        self.assumes()
        self.provider.sleep = mock.Mock()

    def deletes(self) -> dict[str, Any]:
        return {
            "DBInstanceIdentifier": NAME,
            "SkipFinalSnapshot": False,
            "FinalDBSnapshotIdentifier": ANY,
        }

    def test_it_waits_for_protection_to_go_and_takes_a_final_snapshot(self):
        self.finds(instance())
        self.protects(False)
        self.finds(instance("modifying"))
        self.finds(instance(DeletionProtection=False))
        self.rds.add_response("delete_db_instance", {}, self.deletes())

        with self.assertLogs("apx_aws.rds.provider", "INFO") as logged:
            self.provider.delete(spec(external_ref=NAME))

        self.assertTrue(re.search(rf"{NAME}-final-\d{{14}}$", logged.output[0]))
        self.provider.sleep.assert_called_once()

    def test_an_instance_gone_or_going_is_not_an_error(self):
        for found in (None, instance("deleting")):
            self.finds(found)
            self.provider.delete(SPEC)

    def test_a_refused_delete_is_protected_again(self):
        self.finds(instance())
        self.protects(False)
        self.finds(instance(DeletionProtection=False))
        self.rds.add_client_error("delete_db_instance", "SnapshotQuotaExceeded")
        self.protects(True)

        with self.assertRaisesRegex(DatabaseProviderError, "SnapshotQuotaExceeded"):
            self.provider.delete(SPEC)

    def test_protection_that_never_goes_stops_the_delete(self):
        self.finds(instance())
        self.protects(False)
        self.finds(instance())
        self.protects(True)

        with mock.patch("apx_aws.rds.instances.ATTEMPTS", 1):
            with self.assertRaisesRegex(DatabaseProviderError, "deletion protection"):
                self.provider.delete(SPEC)

    def test_an_instance_without_a_possible_snapshot_is_kept(self):
        for status in ("failed", "incompatible-network", "creating"):
            with self.subTest(status):
                self.finds(instance(status))

                with self.assertRaisesRegex(DatabaseProviderError, status[:5]):
                    self.provider.delete(SPEC)

    def test_an_instance_the_platform_did_not_create_is_kept(self):
        for ref in ("", NAME):
            with self.subTest(ref):
                self.finds(instance(TagList=[]))

                with self.assertRaises(DatabaseProviderError):
                    self.provider.delete(spec(external_ref=ref))


class CheckTest(ProviderCase):
    def test_it_reads_and_finds_the_network(self):
        self.provider = self.connected(**NETWORK)
        self.assumes()
        self.finds(None, f"ap-{KEY}-{digest_of('acme', 8)}-check")
        self.rds.add_response(
            "describe_db_subnet_groups",
            {"DBSubnetGroups": [{"VpcId": "vpc-1"}]},
            {"DBSubnetGroupName": "apps"},
        )
        self.stubs["ec2"].add_response(
            "describe_security_groups",
            {"SecurityGroups": []},
            {"GroupIds": ["sg-0a1", "sg-0b2"]},
        )

        steps = self.provider.check()

        self.assertEqual(
            [step.name for step in steps],
            ["assume role", "read databases", "subnet group", "security groups"],
        )
        self.assertTrue(all(step.ok for step in steps))

    def test_it_stops_at_the_first_failure(self):
        self.provider = self.connected(**NETWORK)
        self.assumes()
        self.rds.add_client_error("describe_db_instances", "AccessDenied", "denied")

        steps = self.provider.check()

        self.assertEqual([step.ok for step in steps], [True, False])
        self.assertIn("AccessDenied", steps[-1].detail)

    def test_a_refused_role_names_the_subject(self):
        for _ in range(2):
            self.stubs["sts"].add_client_error(
                "assume_role_with_web_identity",
                "AccessDenied",
                "Not authorized to perform sts:AssumeRoleWithWebIdentity",
            )

        (step,) = self.provider.check()

        self.assertFalse(step.ok)
        self.assertIn("org:acme:platform:databases", step.detail)

    def test_the_role_a_stack_made_before_gave_still_answers(self):
        self.stubs["sts"].add_client_error(
            "assume_role_with_web_identity",
            "AccessDenied",
            "Not authorized to perform sts:AssumeRoleWithWebIdentity",
        )
        self.stubs["sts"].add_response(
            "assume_role_with_web_identity",
            {
                "Credentials": {
                    "AccessKeyId": "ASIAEXAMPLEEXAMPLE00",
                    "SecretAccessKey": "secret-access-key-example",
                    "SessionToken": "session-token-example",
                    "Expiration": datetime(2030, 1, 1, tzinfo=timezone.utc),
                }
            },
            {
                "RoleArn": OLD_ROLE,
                "RoleSessionName": "action-platform-databases",
                "WebIdentityToken": issued(""),
                "DurationSeconds": 3600,
            },
        )
        self.provider.role.client("rds")

        self.assertEqual(self.provider.role.arn, OLD_ROLE)

    def test_without_an_identity_nothing_is_called(self):
        self.provider = self.connected(identity=None)

        (step,) = self.provider.check()

        self.assertFalse(step.ok)
        self.assertIn("identity token", step.detail)
        self.assertEqual(self.made, [])


class ConnectTemplateTest(unittest.TestCase):
    def setUp(self):
        text = (files("apx_aws.rds") / "connect.yaml").read_text(encoding="utf-8")
        loader = type("Loader", (yaml.SafeLoader,), {})
        loader.add_multi_constructor(
            "!",
            lambda load, _tag, node: (
                load.construct_scalar(node)
                if isinstance(node, yaml.ScalarNode)
                else load.construct_sequence(node, deep=True)
            ),
        )
        role = yaml.load(text, loader)["Resources"]["DatabasesRole"]["Properties"]
        self.trust = role["AssumeRolePolicyDocument"][0]
        policy = role["Policies"][0]["PolicyDocument"]
        self.statements = {found["Sid"]: found for found in policy["Statement"]}

    def test_the_role_trusts_only_the_databases_subject(self):
        self.assertIn(
            '"${Host}:sub": "org:${Organization}:platform:databases"', self.trust
        )
        self.assertNotIn("StringLike", self.trust)

    def test_one_organization_never_writes_another_organizations_databases(self):
        for sid, statement in self.statements.items():
            resources = statement["Resource"]
            resources = [resources] if isinstance(resources, str) else resources
            tagged = statement.get("Condition", {}).get("StringEquals", {})

            if sid in {"CheckNetwork", "CreateWithDefaultGroups", "RdsServiceRole"}:
                continue

            with self.subTest(sid):
                for resource in resources:
                    if ":snapshot:" in resource:
                        continue

                    self.assertTrue(
                        "ap-${Installation}-${OrganizationHash}-*" in resource
                        or "aws:ResourceTag/action-platform:organization" in tagged
                    )

    def test_an_instance_is_created_only_private_and_encrypted(self):
        found = self.statements["CreatePrivateEncrypted"]["Condition"]["Bool"]

        self.assertEqual(
            found, {"rds:StorageEncrypted": "true", "rds:PubliclyAccessible": "false"}
        )

    def test_nothing_changes_the_network_and_writes_stay_on_own_names(self):
        for sid, statement in self.statements.items():
            actions = statement["Action"]
            resources = statement["Resource"]
            actions = [actions] if isinstance(actions, str) else actions
            resources = [resources] if isinstance(resources, str) else resources

            with self.subTest(sid):
                self.assertFalse(any("*" in action for action in actions))

                for action in actions:
                    if action.startswith("ec2:"):
                        self.assertTrue(action.startswith("ec2:Describe"))

                if sid in {"DeleteOwnDatabases", "FinalSnapshot", "TagOwnDatabases"}:
                    self.assertTrue(all(":ap-${Installation}-" in r for r in resources))
