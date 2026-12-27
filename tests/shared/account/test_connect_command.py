import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from apx_aws.rds import RdsProvider
from apx_aws.shared.account.connect import connect_command
from apx_aws.shared.naming.installation import key_of
from apx_aws.ssm import SsmBackend

FAKE = Path(__file__).with_name("fake_aws.py")
OURS = "https://platform.example.com"
OTHER = "https://other.example.com"
KEY = key_of(OURS)
COMMANDS = {
    "action-platform-connect": connect_command(),
    "action-platform-secrets": SsmBackend.options[0].action_copy,
    "action-platform-databases": RdsProvider.options[0].action_copy,
}


def provider(url: str) -> str:
    return f"arn:aws:iam::123456789012:oidc-provider/{url.removeprefix('https://')}"


def stack(issuer: str, status: str = "UPDATE_COMPLETE", **more: str) -> dict:
    parameters = {
        "IssuerUrl": issuer,
        "Organization": "acme",
        "Organizations": "",
        "OidcProviderArn": "",
        **more,
    }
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

    def test_an_account_without_a_stack_gets_the_platforms_own(self):
        for name, command in COMMANDS.items():
            with self.subTest(name):
                self.given({})
                stacks = self.connected(command)

                self.assertEqual(list(stacks), [f"{name}-{KEY}"])
                found = stacks[f"{name}-{KEY}"]["parameters"]
                self.assertEqual(found["Installation"], KEY)
                self.assertEqual(found["IssuerUrl"], OURS)
                self.assertEqual(self.state()["providers"], [provider(OURS)])

    def test_a_stack_of_another_platform_is_never_touched(self):
        for name, command in COMMANDS.items():
            for status in ("UPDATE_COMPLETE", "ROLLBACK_COMPLETE"):
                with self.subTest(name, status=status):
                    other = stack(OTHER, status)
                    self.given({name: other})
                    stacks = self.connected(command)

                    self.assertEqual(stacks[name], other)
                    self.assertEqual(
                        stacks[f"{name}-{KEY}"]["parameters"]["IssuerUrl"], OURS
                    )
                    self.assertIn(provider(OTHER), self.state()["providers"])

    def test_the_platforms_old_stack_is_updated_in_place_with_its_names(self):
        for name, command in COMMANDS.items():
            with self.subTest(name):
                self.given({name: stack(OURS)})
                stacks = self.connected(command, organization="beta")

                self.assertEqual(list(stacks), [name])
                found = stacks[name]
                self.assertEqual(found["parameters"]["Installation"], "")
                self.assertEqual(found["parameters"]["Organizations"], "acme")
                self.assertEqual(found["provider"], provider(OURS))

    def test_organizations_of_one_platform_share_its_stack(self):
        for name, command in COMMANDS.items():
            with self.subTest(name):
                self.given({name: stack(OTHER)})

                for organization in ("acme", "beta", "gamma", "beta"):
                    stacks = self.connected(command, organization=organization)

                found = stacks[f"{name}-{KEY}"]["parameters"]
                self.assertEqual(len(stacks), 2)
                self.assertEqual(found["Organization"], "beta")
                self.assertEqual(found["Organizations"], "acme,gamma")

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
                self.given({name: mine})
                stacks = self.connected(command)

                self.assertEqual(stacks[name]["provider"], provider(OURS))

    def test_a_provider_the_account_lost_is_created_after_the_deploy(self):
        for name, command in COMMANDS.items():
            with self.subTest(name):
                self.given({name: stack(OURS, OidcProviderArn=provider(OURS))})
                self.connected(command)

                self.assertEqual(self.state()["providers"], [provider(OURS)])

    def test_a_first_deploy_left_rolled_back_is_deleted(self):
        for name, command in COMMANDS.items():
            with self.subTest(name):
                failed = stack(OURS, "ROLLBACK_COMPLETE")
                self.given({f"{name}-{KEY}": {**failed, "provider": ""}})
                stacks = self.connected(command)

                self.assertEqual(stacks[f"{name}-{KEY}"]["status"], "CREATE_COMPLETE")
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
                    self.given({name: {**mine, "provider": ""}}, **broken)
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
