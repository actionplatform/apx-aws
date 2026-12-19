import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from cookiecutter.main import cookiecutter

from apx_aws.lambda_.spec import PARAMETERS
from apx_aws.lambda_.workload import PARAMETERS as WORKLOAD

OVERLAYS = Path(__file__).resolve().parents[2] / "apx_aws" / "lambda_" / "overlays"
OVERLAY = OVERLAYS / "cloud" / "aws" / "lambda"
RUNTIMES = {
    "python": "python3.14",
    "node": "nodejs26.x",
    "go": "provided.al2023",
    "java": "java25",
    "kotlin": "java25",
    "php": "provided.al2023",
    "rust": "provided.al2023",
    "csharp": "provided.al2023",
}


class OverlayTest(unittest.TestCase):
    def render(self, language: str, runtime: str = "") -> str:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = cookiecutter(
            str(OVERLAY),
            no_input=True,
            output_dir=tmp.name,
            extra_context={
                "project_name": "demo",
                "language": language,
                "type": "web",
                "ci": "github",
                "runtime": runtime,
            },
        )

        return (Path(out) / "template.yaml").read_text(encoding="utf-8")

    def test_the_index_and_the_overlay_list_the_same_languages(self):
        index = json.loads((OVERLAYS / "index.json").read_text())
        context = json.loads((OVERLAY / "cookiecutter.json").read_text())

        self.assertEqual(index["clouds"][0]["languages"], context["language"])
        self.assertEqual(set(context["language"]), set(RUNTIMES))

    def test_every_language_gets_its_runtime(self):
        for language, runtime in RUNTIMES.items():
            with self.subTest(language=language):
                template = self.render(language)

                self.assertIn(f"Runtime: {runtime}", template)

                if runtime == "provided.al2023":
                    self.assertIn("Handler: bootstrap", template)
                    self.assertNotIn("AWS_LAMBDA_EXEC_WRAPPER", template)
                else:
                    self.assertIn("Handler: run.sh", template)
                    self.assertIn("AWS_LAMBDA_EXEC_WRAPPER: /opt/bootstrap", template)

    def test_the_project_runtime_replaces_the_default(self):
        template = self.render("python", "python3.12")

        self.assertIn("Runtime: python3.12", template)
        self.assertNotIn("python3.14", template)

    def test_the_api_and_its_domain_carry_every_label_and_the_function_its_description(
        self,
    ):
        template = self.render("python")

        self.assertEqual(
            template.count("action-platform:managed-by: action-platform"), 2
        )

        for key in (
            "Name",
            "action-platform:organization",
            "action-platform:project",
            "action-platform:app",
            "action-platform:scope",
            "action-platform:release",
            "action-platform:repository",
            "action-platform:prefix",
        ):
            with self.subTest(key=key):
                self.assertEqual(template.count(f"        {key}: !Ref "), 2)

        self.assertIn(
            "${ActionPlatformApp} (${ActionPlatformProject}) · ${Stage} · managed by Action Platform",
            template,
        )

    def test_the_template_declares_every_parameter_the_target_passes(self):
        template = self.render("node")

        for name in PARAMETERS:
            with self.subTest(name=name):
                self.assertIn(f"  {name}:\n    Type: String\n    Default: ''", template)

    def test_the_function_gets_the_runtime_token_and_api_url_in_every_language(self):
        for language in RUNTIMES:
            with self.subTest(language=language):
                template = self.render(language)

                for name in WORKLOAD.values():
                    self.assertIn(
                        f"  {name}:\n    Type: String\n    Default: ''", template
                    )

                self.assertIn(
                    "ApRuntimeToken:\n    Type: String\n    Default: ''\n    NoEcho: true",
                    template,
                )
                self.assertNotIn(
                    "ApApiUrl:\n    Type: String\n    Default: ''\n    NoEcho", template
                )
                self.assertIn(
                    "          AP_RUNTIME_TOKEN: !Ref ApRuntimeToken\n", template
                )
                self.assertIn("          AP_API_URL: !Ref ApApiUrl\n", template)

    def test_the_architecture_parameter_picks_the_function_arch_and_its_adapter(self):
        template = self.render("node")

        self.assertIn("  Architecture:\n    Type: String\n    Default: arm64", template)
        self.assertIn("AllowedValues: [arm64, x86_64]", template)
        self.assertIn("Architectures: [!Ref Architecture]", template)
        self.assertIn("IsArm64: !Equals [!Ref Architecture, arm64]", template)
        self.assertIn("layer:LambdaAdapterLayerArm64:25", template)
        self.assertIn("layer:LambdaAdapterLayerX86:25", template)

    def test_cfn_lint_leaves_the_runtime_list_to_the_runtime_checks(self):
        for language in ("node", "python", "go"):
            self.assertIn(
                "Metadata:\n  cfn-lint:\n    config:\n      ignore_checks:\n        - E3030\n",
                self.render(language),
            )


class DeployWorkflowTest(unittest.TestCase):
    def test_a_deploy_is_dispatched_never_started_by_a_push(self):
        workflow = next(OVERLAY.glob("*/.github/workflows/deploy.yml")).read_text(
            encoding="utf-8"
        )
        trigger = workflow.split("permissions:")[0]

        self.assertIn("workflow_dispatch:", trigger)
        self.assertNotIn("push:", trigger)
        self.assertIn("version:", trigger)
        self.assertIn("registry:", trigger)
