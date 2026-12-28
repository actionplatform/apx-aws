import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from apx_aws.lambda_.deploy import sam
from apx_aws.lambda_.deploy.sam import SamCli
from apx_aws.shared.runtime import shell


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        (self.root / "Makefile").write_text("build-ApiFunction:\n\tap-build package\n")
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str] | None] = []
        self.template = "      Runtime: nodejs26.x\n"
        self.configuration: dict = {}

    def build(self, tools: dict[str, str], env=None) -> list[str]:
        def run(args, cwd=None, env=None):
            self.calls.append([Path(args[0]).name, *args[1:]])
            self.envs.append(env)
            return ""

        with (
            mock.patch.object(sam.shutil, "which", tools.get),
            mock.patch.multiple(
                shell, run=run, require=lambda tool, hint: [f"/usr/bin/{tool}"]
            ),
        ):
            SamCli(
                SimpleNamespace(
                    root=self.root,
                    template=SimpleNamespace(
                        text=self.template,
                        language=self.configuration.get("project", {}).get(
                            "language", ""
                        ),
                    ),
                    context=SimpleNamespace(configuration=self.configuration),
                ),
                SimpleNamespace(env=env),
            ).build()

        return self.calls[0]

    def test_sam_build_runs_the_makefile_where_make_is(self):
        tools = {"make": "/usr/bin/make", "ap-build": "/usr/bin/ap-build"}

        self.assertEqual(self.build(tools), ["sam", "build"])

    def test_without_make_ap_build_stands_in_for_sam_build(self):
        tools = {"ap-build": "C:/py/Scripts/ap-build.exe"}

        self.assertEqual(self.build(tools), ["ap-build.exe", "sam-build"])

    def test_without_make_or_ap_build_sam_build_still_runs(self):
        self.assertEqual(self.build({}), ["sam", "build"])

    def test_a_template_without_a_makefile_keeps_sam_build(self):
        (self.root / "Makefile").unlink()

        self.assertEqual(
            self.build({"ap-build": "/usr/bin/ap-build"}), ["sam", "build"]
        )

    def test_python_dependencies_target_the_functions_runtime(self):
        self.template = "      Runtime: python3.12\n"

        self.build({"make": "/usr/bin/make"}, env={"AWS_REGION": "us-east-1"})

        self.assertEqual(self.envs[0], {"AWS_REGION": "us-east-1", "AP_PYTHON": "3.12"})

    def test_python_runtime_without_granted_env_starts_from_the_process_env(self):
        self.template = "      Runtime: python3.13\n"

        with mock.patch.dict(sam.os.environ, {"AP_PYTHON": "3.14"}, clear=True):
            self.build({"make": "/usr/bin/make"})

        self.assertEqual(self.envs[0], {"AP_PYTHON": "3.13"})

    def test_the_configured_runtime_comes_before_the_template(self):
        self.template = "      Runtime: python3.13\n"
        self.configuration = {"project": {"runtime": "python3.12"}}

        self.build({"make": "/usr/bin/make"}, env={"AWS_REGION": "us-east-1"})

        self.assertEqual(self.envs[0], {"AWS_REGION": "us-east-1", "AP_PYTHON": "3.12"})

    def test_ap_build_is_handed_the_language_and_the_build_table(self):
        self.configuration = {
            "project": {"language": "go"},
            "build": {"main": "./cmd/api", "test": "", "retries": 2},
        }

        self.build({"make": "/usr/bin/make"}, env={"AWS_REGION": "us-east-1"})

        self.assertEqual(
            self.envs[0],
            {
                "AWS_REGION": "us-east-1",
                "AP_LANGUAGE": "go",
                "AP_BUILD_MAIN": "./cmd/api",
                "AP_BUILD_TEST": "",
            },
        )

    def test_other_runtimes_keep_the_env_as_given(self):
        self.build({"make": "/usr/bin/make"})

        self.assertIsNone(self.envs[0])


class StreamTest(unittest.TestCase):
    def test_sam_and_ap_build_stream_whatever_their_extension(self):
        streamed = []

        def stream(args, cwd=None, env=None):
            streamed.append(args[0])
            return SimpleNamespace(ok=True, output="")

        with mock.patch.object(shell, "stream", stream):
            shell.run(["C:/aws/sam.cmd", "build"])
            shell.run(["C:/py/Scripts/ap-build.exe", "sam-build"])

        self.assertEqual(streamed, ["C:/aws/sam.cmd", "C:/py/Scripts/ap-build.exe"])
