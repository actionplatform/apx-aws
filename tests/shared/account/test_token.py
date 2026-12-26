"""The token asked from the platform the CLI is logged in to."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import ActionPlatformError, DeployError

from apx_aws.shared.account import credentials

AUDIENCE = "sts.amazonaws.com"
ROLE = "arn:aws:iam::2:role/own"
NOTHING = "nothing can sign an identity token here"


class Client:
    def __init__(self, refusal: str = "") -> None:
        self.refusal = refusal
        self.asked: list[tuple] = []

    def answer(self, *asked) -> dict:
        self.asked.append(asked)

        if self.refusal:
            raise ActionPlatformError(self.refusal)

        return {"token": "signed"}


class AudienceOnly(Client):
    def identity_token(self, audience):
        return self.answer(audience)


class WithIds(Client):
    def identity_token(self, audience, project_id=None, app_id=None):
        return self.answer(audience, project_id, app_id)


class Scoped(Client):
    def identity_token(
        self, audience, project_id=None, app_id=None, scope=None, version=None
    ):
        return self.answer(audience, project_id, app_id, scope, version)


def link_to(registry_id: str = "registry-1"):
    project = SimpleNamespace(
        id="project-1",
        apps=[SimpleNamespace(id="app-1", registry_id="registry-1")],
    )

    return SimpleNamespace(
        app=SimpleNamespace(id=registry_id, name="shop"),
        server="https://platform.test",
        remote=SimpleNamespace(projects=lambda: [project]),
    )


def deploy_context(stage: str = "prod", tag: str = "v1.2.0") -> Context:
    return Context(repo_root=Path("."), stage=stage, tag=tag)


class PlatformTokenTest(unittest.TestCase):
    def ask(self, client: Client, ctx: Context, link=None) -> str:
        remote = SimpleNamespace(from_credentials=lambda: client)

        with (
            mock.patch.object(credentials, "Remote", remote),
            mock.patch.object(credentials, "linked", return_value=link),
            mock.patch.object(
                credentials, "exchange", side_effect=lambda token, *_: token
            ),
        ):
            return credentials.assume_role(ctx, ROLE, "s", None)

    def test_a_scoped_client_sends_the_ids_the_scope_and_the_release(self):
        client = Scoped()

        self.assertEqual(self.ask(client, deploy_context(), link_to()), "signed")
        self.assertEqual(
            client.asked, [(AUDIENCE, "project-1", "app-1", "prod", "v1.2.0")]
        )

    def test_a_deploy_of_no_release_sends_no_version(self):
        client = Scoped()

        self.ask(client, deploy_context(tag=""), link_to())

        self.assertIsNone(client.asked[0][-1])

    def test_a_client_taking_ids_is_sent_the_ids(self):
        client = WithIds()

        self.ask(client, deploy_context(), link_to())

        self.assertEqual(client.asked, [(AUDIENCE, "project-1", "app-1")])

    def test_an_older_client_is_sent_the_audience(self):
        client = AudienceOnly()

        self.assertEqual(self.ask(client, deploy_context()), "signed")
        self.assertEqual(client.asked, [(AUDIENCE,)])

    def test_a_checkout_that_is_no_app_says_so(self):
        client = Scoped()

        with self.assertRaisesRegex(DeployError, f"{NOTHING}.*no app"):
            self.ask(client, deploy_context())

        self.assertEqual(client.asked, [])

    def test_an_app_in_no_project_says_so(self):
        with self.assertRaisesRegex(DeployError, f"{NOTHING}.*shop has no project"):
            self.ask(Scoped(), deploy_context(), link_to("registry-2"))

    def test_a_deploy_without_a_scope_says_so(self):
        with self.assertRaisesRegex(DeployError, f"{NOTHING}.*no scope"):
            self.ask(Scoped(), deploy_context(stage=""), link_to())

    def test_a_refusal_carries_the_platforms_reason(self):
        client = Scoped(refusal="403: prod is frozen")

        with self.assertRaisesRegex(DeployError, f"{NOTHING}: 403: prod is frozen"):
            self.ask(client, deploy_context(), link_to())


if __name__ == "__main__":
    unittest.main()
