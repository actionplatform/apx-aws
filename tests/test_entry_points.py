"""Installing the package registers every service under the platform's entry-point groups."""

import unittest
from importlib.metadata import entry_points

from apx_aws.amplify import AwsAmplifyPlugin
from apx_aws.amplify.deploy.target import AmplifyTarget
from apx_aws.lambda_ import AwsLambdaPlugin
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.rds import RdsProvider
from apx_aws.secrets_manager import SecretsManagerBackend
from apx_aws.ssm import SsmBackend

EXPECTED = {
    "action_platform.plugins": {
        "aws-lambda": AwsLambdaPlugin,
        "aws-amplify": AwsAmplifyPlugin,
    },
    "action_platform.deploy_target": {
        "aws/lambda": LambdaTarget,
        "aws/amplify": AmplifyTarget,
    },
    "action_platform.secret_backend": {
        "aws-ssm": SsmBackend,
        "aws-secrets-manager": SecretsManagerBackend,
    },
    "action_platform.database_provider": {"aws-rds": RdsProvider},
}


class EntryPointsTest(unittest.TestCase):
    def test_every_service_is_registered_in_its_group(self):
        for group, expected in EXPECTED.items():
            found = entry_points(group=group)

            for name, cls in expected.items():
                with self.subTest(group=group, name=name):
                    self.assertIs(found[name].load(), cls)

    def test_the_secrets_connect_template_ships_with_the_package(self):
        for backend in (SsmBackend, SecretsManagerBackend):
            self.assertTrue(backend.connect_template.is_file())
