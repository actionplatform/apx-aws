import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context

from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.lambda_.deploy.versions import stale
from apx_aws.shared.runtime import health, shell

SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "shop-dev"
region = "us-east-1"

[prod.deploy.parameters]
stack_name = "shop-prod"
region = "us-east-1"
"""


def live(version, weights=None):
    return {"version": version, "weights": weights or {}}


class StaleTest(unittest.TestCase):
    def test_versions_below_live_that_no_alias_serves_go(self):
        self.assertEqual(
            stale(["1", "2", "3", "4"], [live("4")], False), ["1", "2", "3"]
        )

    def test_prod_keeps_the_version_just_below_live(self):
        self.assertEqual(stale(["1", "2", "3", "4"], [live("4")], True), ["1", "2"])

    def test_weighted_and_aliased_versions_stay(self):
        aliases = [live("3", {"2": 0.1}), live("1")]

        self.assertEqual(stale(["1", "2", "3", "4"], aliases, False), [])

    def test_live_is_the_highest_version_an_alias_serves(self):
        aliases = [live("2"), live("4")]

        self.assertEqual(stale(["1", "2", "3", "4", "5"], aliases, False), ["1", "3"])

    def test_nothing_goes_without_a_numbered_alias(self):
        self.assertEqual(stale(["1", "2"], [], False), [])
        self.assertEqual(stale(["1", "2"], [live("$LATEST")], False), [])


class PruneDeployTest(unittest.TestCase):
    def setUp(self):
        for patcher in (
            mock.patch.object(health, "get", lambda url: 200),
            mock.patch.object(
                shell, "require", lambda tool, hint: [f"/usr/bin/{tool}"]
            ),
            mock.patch.object(shell, "run", self.fake_run),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        (self.root / "template.yaml").write_text("Resources: {}\n")
        self.functions = {
            "shop-prod": {"versions": ["1", "2", "3", "4"], "aliases": [live("4")]},
            "shop-prod-worker": {"versions": ["1", "2", "3"], "aliases": [live("3")]},
            "shop-prod-cron": {"versions": ["1", "2"], "aliases": []},
        }
        self.failing: set[str] = set()

    def fake_run(self, args, cwd=None, env=None):
        key = " ".join(args[1:3])
        name = (
            args[args.index("--function-name") + 1] if "--function-name" in args else ""
        )

        if name in self.failing:
            raise shell.DeployError("AccessDeniedException")

        if name and name not in self.functions:
            raise shell.DeployError("ResourceNotFoundException")

        if key == "cloudformation list-stack-resources":
            return json.dumps(
                {
                    "StackResourceSummaries": [
                        {
                            "ResourceType": "AWS::Lambda::Function",
                            "PhysicalResourceId": f,
                        }
                        for f in self.functions
                    ]
                    + [
                        {
                            "ResourceType": "AWS::Lambda::Version",
                            "PhysicalResourceId": "x",
                        }
                    ]
                }
            )

        if key == "lambda list-aliases":
            return json.dumps(
                {
                    "Aliases": [
                        {"Name": "live", "FunctionVersion": a["version"]}
                        for a in self.functions[name]["aliases"]
                    ]
                }
            )

        if key == "lambda list-versions-by-function":
            return json.dumps(
                {
                    "Versions": [{"Version": "$LATEST"}]
                    + [{"Version": v} for v in self.functions[name]["versions"]]
                }
            )

        if key == "lambda delete-function":
            self.functions[name]["versions"].remove(args[args.index("--qualifier") + 1])

        return "{}"

    def deploy(self, stage="prod", **options):
        ctx = Context(repo_root=self.root, stage=stage, next_version="1.2.0")

        return LambdaTarget(**options).deploy(ctx)

    def test_versions_stay_without_the_option(self):
        self.assertTrue(self.deploy(function="shop-prod").ok)
        self.assertEqual(self.functions["shop-prod"]["versions"], ["1", "2", "3", "4"])

    def test_prod_prunes_every_aliased_function_and_keeps_the_previous_version(self):
        self.assertTrue(self.deploy(function="shop-prod", prune_versions=True).ok)
        self.assertEqual(self.functions["shop-prod"]["versions"], ["3", "4"])
        self.assertEqual(self.functions["shop-prod-worker"]["versions"], ["2", "3"])
        self.assertEqual(self.functions["shop-prod-cron"]["versions"], ["1", "2"])

    def test_outside_prod_only_live_stays(self):
        self.functions = {
            "shop-dev": {"versions": ["1", "2", "3"], "aliases": [live("3")]}
        }

        self.assertTrue(self.deploy("dev", function="shop-dev", prune_versions=True).ok)
        self.assertEqual(self.functions["shop-dev"]["versions"], ["3"])

    def test_a_failure_on_one_function_neither_fails_the_deploy_nor_stops_the_rest(
        self,
    ):
        self.failing = {"shop-prod"}

        self.assertTrue(self.deploy(prune_versions=True).ok)
        self.assertEqual(self.functions["shop-prod"]["versions"], ["1", "2", "3", "4"])
        self.assertEqual(self.functions["shop-prod-worker"]["versions"], ["2", "3"])
