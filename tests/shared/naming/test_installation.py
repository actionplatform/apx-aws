import unittest

from apx_aws.shared.account.account import Connected
from apx_aws.shared.naming.installation import key_in, key_of, own_role
from apx_aws.shared.naming.naming import Prefix

DEPLOY = "arn:aws:iam::123456789012:role/action-platform/ActionPlatformDeploy"
SECRETS = "arn:aws:iam::123456789012:role/action-platform/ActionPlatformSecrets"
KEY = "3f3d86cd07ab"


class KeyTest(unittest.TestCase):
    def test_the_key_is_stable(self):
        for issuer in (
            "https://platform.example.com",
            "https://platform.example.com/",
            "https://Platform.Example.com",
        ):
            self.assertEqual(key_of(issuer), KEY)

    def test_each_issuer_has_its_own_key_and_none_has_none(self):
        self.assertNotEqual(key_of("https://other.example.com"), KEY)
        self.assertEqual(key_of(""), "")


class RoleTest(unittest.TestCase):
    def test_a_connect_role_made_before_has_an_own_counterpart(self):
        for role in (DEPLOY, SECRETS):
            self.assertEqual(own_role(role, KEY), f"{role}-{KEY}")
            self.assertEqual(key_in(f"{role}-{KEY}"), KEY)
            self.assertEqual(key_in(role), "")

    def test_any_other_role_has_none(self):
        self.assertEqual(own_role("arn:aws:iam::123456789012:role/mine", KEY), "")
        self.assertEqual(own_role(f"{DEPLOY}-{KEY}", KEY), "")
        self.assertEqual(own_role(DEPLOY, ""), "")

    def test_the_boundary_is_the_one_of_the_roles_stack(self):
        boundary = (
            "arn:aws:iam::123456789012:policy/action-platform/ActionPlatformAppBoundary"
        )

        self.assertEqual(Connected(DEPLOY, Prefix("p")).boundary, boundary)
        self.assertEqual(
            Connected(f"{DEPLOY}-{KEY}", Prefix("p")).boundary, f"{boundary}-{KEY}"
        )
