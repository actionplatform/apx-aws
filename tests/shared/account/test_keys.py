"""An exchange STS refuses because it could not read the platform's keys is asked again, then reported as temporary."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.core.secrets import SecretBackendError
from botocore.exceptions import ClientError

from apx_aws.amplify.checks.account import account_checks
from apx_aws.rds.session import AssumedRole as DatabaseRole
from apx_aws.rds.session import RoleRefused
from apx_aws.rds.settings import RdsSettings
from apx_aws.shared.account import keys
from apx_aws.shared.account.sts import exchange
from apx_aws.shared.runtime import shell
from apx_aws.shared.secrets.session import AssumedRole
from apx_aws.ssm.settings import SsmSettings

ROLE = "arn:aws:iam::123456789012:role/action-platform/ActionPlatformSecrets"
UNREAD = "Couldn't retrieve verification key from your identity provider"
REFUSED = f"aws sts failed: An error occurred (InvalidIdentityToken) when calling the AssumeRoleWithWebIdentity operation: {UNREAD}"
FOUND = {
    "Credentials": {
        "AccessKeyId": "ASIA",
        "SecretAccessKey": "s",
        "SessionToken": "t",
    }
}


class KeysCase(unittest.TestCase):
    def setUp(self) -> None:
        self.asked = 0
        self.slept: list[float] = []
        self.enterContext(mock.patch.object(keys.time, "sleep", self.slept.append))

    def failing(self, error: Exception, times: int, found: Any) -> Any:
        def ask(*_: Any, **__: Any) -> Any:
            self.asked += 1

            if self.asked <= times:
                raise error

            return found

        return ask


class ExchangeTest(KeysCase):
    def exchange(self, error: str, times: int) -> dict[str, str]:
        run = self.failing(DeployError(error), times, json.dumps(FOUND))

        with mock.patch.multiple(shell, run=run, require=lambda t, h: [t]):
            return exchange("jwt", ROLE, "session", "us-east-1")

    def test_keys_read_on_a_later_try_give_the_credentials(self):
        found = self.exchange(REFUSED, 2)

        self.assertEqual(found["AWS_SESSION_TOKEN"], "t")
        self.assertEqual(self.slept, list(keys.PAUSES[:2]))

    def test_keys_never_read_are_reported_as_temporary(self):
        with self.assertRaisesRegex(DeployError, f"usually temporary.*{UNREAD}"):
            self.exchange(REFUSED, 99)

        self.assertEqual(self.asked, len(keys.PAUSES) + 1)

    def test_any_other_refusal_stops_at_once(self):
        with self.assertRaisesRegex(DeployError, "^AccessDenied$"):
            self.exchange("AccessDenied", 99)

        self.assertEqual((self.asked, self.slept), (1, []))


class ClientTest(KeysCase):
    def sts(self, times: int) -> Any:
        error = ClientError(
            {"Error": {"Code": "InvalidIdentityToken", "Message": UNREAD}},
            "AssumeRoleWithWebIdentity",
        )

        return mock.Mock(
            assume_role_with_web_identity=self.failing(error, times, FOUND)
        )

    def secrets(self, times: int) -> dict[str, str]:
        settings = SsmSettings.parse({"role": ROLE})

        return AssumedRole(
            settings, lambda _: "jwt", lambda *_, **__: self.sts(times)
        ).credentials()

    def databases(self, times: int) -> dict[str, str]:
        settings = RdsSettings.parse({"account": "123456789012", "region": "eu-west-1"})
        role = DatabaseRole(settings, lambda _: "jwt", lambda *_, **__: self.sts(times))

        with (
            mock.patch("apx_aws.rds.session.key_from", return_value="k1"),
            mock.patch("apx_aws.rds.session.organization_of", return_value="acme"),
        ):
            return role.credentials

    def test_secrets_and_databases_ask_again(self):
        for ask in (self.secrets, self.databases):
            with self.subTest(ask.__name__):
                self.asked = 0
                self.assertEqual(ask(1)["aws_session_token"], "t")
                self.assertEqual(self.asked, 2)

    def test_secrets_and_databases_say_it_is_temporary(self):
        for ask, error in (
            (self.secrets, SecretBackendError),
            (self.databases, RoleRefused),
        ):
            self.asked = 0

            with (
                self.subTest(ask.__name__),
                self.assertRaisesRegex(error, "usually temporary"),
            ):
                ask(99)


class FixTest(KeysCase):
    def test_readiness_does_not_ask_to_connect_a_connected_account(self):
        folder = self.enterContext(TemporaryDirectory())
        ctx = Context(repo_root=Path(folder), identity=lambda _: "jwt")

        for error, fix in ((REFUSED, "check again"), ("AccessDenied", "connect the")):
            with mock.patch(
                "apx_aws.amplify.checks.account.access_of",
                side_effect=DeployError(error),
            ):
                check = account_checks(ctx, mock.Mock())[0]

            self.assertFalse(check.ok)
            self.assertTrue(check.fix.startswith(fix), check.fix)

    def test_the_fix_names_the_keys_only_when_they_were_not_read(self):
        self.assertNotIn("connected", keys.fix_for(REFUSED, "other"))
        self.assertIn("jwks.json", keys.fix_for(REFUSED, "other"))
        self.assertEqual(keys.fix_for("AccessDenied", "other"), "other")


if __name__ == "__main__":
    unittest.main()
