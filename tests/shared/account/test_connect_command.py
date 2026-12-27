import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from apx_aws.rds import RdsProvider
from apx_aws.secrets_manager import SecretsManagerBackend
from apx_aws.shared.account.connect import connect_command
from apx_aws.shared.naming.grants import AMPLIFY, LAMBDA, SSM, Grant, digest_of
from apx_aws.shared.naming.installation import key_of
from apx_aws.ssm import SsmBackend

FAKE = Path(__file__).with_name("fake_aws.py")
OURS = "https://platform.example.com"
OTHER = "https://other.example.com"
KEY = key_of(OURS)
COMMANDS = {
    "lambda-deploy": connect_command(LAMBDA),
    "amplify-deploy": connect_command(AMPLIFY),
    "ssm-secrets": SsmBackend.options[0].action_copy,
    "secretsmanager-secrets": SecretsManagerBackend.options[0].action_copy,
    "rds-database": RdsProvider.options[0].action_copy,
}


def named(grant: str, organization: str = "acme") -> str:
    return f"action-platform-{KEY}-{organization}-{grant}"


def provider(url: str) -> str:
    return f"arn:aws:iam::123456789012:oidc-provider/{url.removeprefix('https://')}"


def stack(issuer: str, status: str = "UPDATE_COMPLETE", **more: str) -> dict:
    parameters = {"IssuerUrl": issuer, "OidcProviderArn": "", **more}
    own = "" if parameters["OidcProviderArn"] else provider(issuer)

    return {"status": status, "parameters": parameters, "provider": own}


@unittest.skipIf(sys.platform == "win32", "CloudShell runs bash")
class ConnectCommandTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.account = self.root / "account.json"

        for tool in ("aws", "curl"):
            script = self.root / tool
            line = shlex.join([sys.executable, str(FAKE), tool])
            script.write_text(f'#!/bin/sh\nexec {line} "$@"\n')
            script.chmod(0o755)

    def paste(self, command: str, organization: str = "acme", issuer: str = OURS):
        filled = command.replace("{issuer}", issuer).replace(
            "{organization}", organization
        )
        env = {
            **os.environ,
            "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}",
            "FAKE_ACCOUNT": str(self.account),
        }

        return subprocess.run(
            ["bash", "-c", filled],
            capture_output=True,
            text=True,
            cwd=self.root,
            env=env,
        )

    def given(self, stacks: dict, **more: object) -> None:
        providers = [s["provider"] for s in stacks.values() if s["provider"]]
        state = {"stacks": stacks, "providers": providers, "calls": [], **more}
        self.account.write_text(json.dumps(state))

    def state(self) -> dict:
        return json.loads(self.account.read_text())

    def called(self, *words: str) -> list[list[str]]:
        return [c for c in self.state()["calls"] if c[1 : 1 + len(words)] == [*words]]

    def connected(self, command: str, **kwargs: str) -> dict:
        done = self.paste(command, **kwargs)

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip().splitlines()[-1], "123456789012")

        return self.state()["stacks"]

    def test_each_grant_gets_a_stack_of_its_own(self):
        for name, command in COMMANDS.items():
            with self.subTest(name):
                self.given({})
                stacks = self.connected(command)

                self.assertEqual(list(stacks), [named(name)])
                found = stacks[named(name)]["parameters"]
                self.assertEqual(found["Installation"], KEY)
                self.assertEqual(found["IssuerUrl"], OURS)
                self.assertEqual(found["Organization"], "acme")
                self.assertEqual(found["OrganizationCode"], "acme")
                self.assertEqual(self.state()["providers"], [provider(OURS)])

    def test_a_long_organization_is_coded_as_the_plugin_codes_it(self):
        organization = "a-very-long-organization-slug-for-a-role"
        grant = Grant(SSM, KEY, organization)
        self.given({})
        stacks = self.connected(COMMANDS["ssm-secrets"], organization=organization)
        found = stacks[grant.stack]["parameters"]

        self.assertEqual(found["OrganizationCode"], grant.code)
        self.assertLessEqual(len(grant.role_name), 64)

    def test_the_database_stack_is_told_the_organizations_hash(self):
        self.given({})
        stacks = self.connected(COMMANDS["rds-database"])

        self.assertEqual(
            stacks[named("rds-database")]["parameters"]["OrganizationHash"],
            digest_of("acme", 8),
        )

    def test_stacks_of_other_platforms_organizations_and_older_names_stay(self):
        others = {
            "action-platform-connect": stack(OURS),
            "action-platform-secrets": stack(OURS),
            "action-platform-databases": stack(OTHER),
        }
        self.given(others)

        for organization in ("acme", "beta"):
            for command in COMMANDS.values():
                stacks = self.connected(command, organization=organization)

        self.assertEqual({k: stacks[k] for k in others}, others)
        self.assertEqual(len(stacks), len(others) + 2 * len(COMMANDS))

    def test_the_connect_stacks_share_the_provider_of_the_platform(self):
        self.given({})

        for command in [*COMMANDS.values(), *COMMANDS.values()]:
            stacks = self.connected(command)

        first, *others = stacks.values()
        self.assertEqual(first["provider"], provider(OURS))

        for other in others:
            self.assertEqual(other["parameters"]["OidcProviderArn"], provider(OURS))

        self.assertEqual(self.state()["providers"], [provider(OURS)])

    def test_its_own_provider_given_back_as_a_parameter_is_dropped(self):
        for name, command in COMMANDS.items():
            with self.subTest(name):
                mine = stack(OURS)
                mine["parameters"]["OidcProviderArn"] = provider(OURS)
                self.given({named(name): mine})
                stacks = self.connected(command)

                self.assertEqual(stacks[named(name)]["provider"], provider(OURS))

    def test_a_provider_the_account_lost_is_created_after_the_deploy(self):
        for name, command in COMMANDS.items():
            with self.subTest(name):
                self.given({named(name): stack(OURS, OidcProviderArn=provider(OURS))})
                self.connected(command)

                self.assertEqual(self.state()["providers"], [provider(OURS)])

    def test_a_first_deploy_left_rolled_back_is_deleted(self):
        for name, command in COMMANDS.items():
            with self.subTest(name):
                failed = stack(OURS, "ROLLBACK_COMPLETE")
                self.given({named(name): {**failed, "provider": ""}})
                stacks = self.connected(command)

                self.assertEqual(stacks[named(name)]["status"], "CREATE_COMPLETE")
                self.assertTrue(self.called("cloudformation", "wait"))

    def test_any_failed_step_stops_the_command(self):
        for name, command in COMMANDS.items():
            for broken in (
                {"offline": True},
                {"refused": ["cloudformation describe-stacks"]},
                {"refused": ["cloudformation describe-stack-resources"]},
                {"refused": ["iam list-open-id-connect-providers"]},
            ):
                with self.subTest(name, broken=broken):
                    mine = stack(OURS, OidcProviderArn="")
                    self.given({named(name): {**mine, "provider": ""}}, **broken)
                    done = self.paste(command)

                    self.assertNotEqual(done.returncode, 0)
                    self.assertNotIn("123456789012", done.stdout)
                    self.assertFalse(self.called("cloudformation", "deploy"))

    def test_a_failed_deploy_prints_no_account(self):
        for name, command in COMMANDS.items():
            with self.subTest(name):
                self.given({}, refused=["cloudformation deploy"])
                done = self.paste(command)

                self.assertNotEqual(done.returncode, 0)
                self.assertNotIn("123456789012", done.stdout)
