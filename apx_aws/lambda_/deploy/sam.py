"""The SAM CLI on the repository: build, deploy with the scope's stack, overrides and tags, delete, validate. Its output streams to the job log (`shell.run`). Without `make` (Windows), `ap-build sam-build` stands in for `sam build`: the same `ap-build package` the Makefile runs."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path

from action_platform.core.language_runtime import configured

from apx_aws.lambda_.abc import Sam
from apx_aws.lambda_.checks.runtime import managed
from apx_aws.lambda_.deploy import workload
from apx_aws.lambda_.deploy.spec import TEMPLATE, Spec
from apx_aws.shared.abc import Access
from apx_aws.shared.runtime import shell

HINT = "pip install aws-sam-cli"
PYTHON = re.compile(r"python\d+\.\d+")
PYTHON_RUNTIME = managed(PYTHON.pattern)


def python_runtime(spec: Spec) -> str | None:
    """The Python runtime the build targets: `[project] runtime` of the app's configuration, else template.yaml's."""
    wanted = configured(spec.context.configuration)

    if wanted and PYTHON.fullmatch(wanted):
        return wanted

    return PYTHON_RUNTIME(spec)


def build_variables(spec: Spec) -> dict[str, str]:
    """What `ap-build` reads of the app's configuration: its language, its `[build]` table and the Python runtime."""
    build = spec.context.configuration.get("build") or {}
    found = {
        f"AP_BUILD_{key.upper()}": value
        for key, value in build.items()
        if isinstance(value, str)
    }
    language = spec.template.language
    runtime = python_runtime(spec)

    if language:
        found["AP_LANGUAGE"] = language

    if runtime:
        found["AP_PYTHON"] = runtime.removeprefix("python")

    return found


class SamCli(Sam):
    def __init__(self, spec: Spec, access: Access) -> None:
        self.spec = spec
        self.env = access.env

    def _sam(self) -> list[str]:
        return shell.require("sam", HINT)

    def build(self) -> None:
        builder = shutil.which("ap-build")

        env = self._build_env()

        if (
            builder
            and not shutil.which("make")
            and (self.spec.root / "Makefile").is_file()
        ):
            shell.run([builder, "sam-build"], cwd=self.spec.root, env=env)
            return

        shell.run([*self._sam(), "build"], cwd=self.spec.root, env=env)

    def _build_env(self) -> dict[str, str] | None:
        found = build_variables(self.spec)

        if not found:
            return self.env

        return {**(self.env or os.environ), **found}

    def deploy(self, parameters: dict[str, str] | None = None) -> None:
        """`parameters` reach the template through a short-lived file named after the other overrides, never through the command line."""
        if not parameters:
            shell.run(self._deploy_args(), cwd=self.spec.root, env=self.env)
            return

        with workload.overrides_file(parameters) as source:
            shell.run(self._deploy_args(source), cwd=self.spec.root, env=self.env)

    def _deploy_args(self, source: str | None = None) -> list[str]:
        args = [
            *self._sam(),
            "deploy",
            "--no-confirm-changeset",
            "--no-fail-on-empty-changeset",
            "--stack-name",
            self.spec.stack,
        ]

        if self.spec.config_env != "default" and self.spec.config.exists:
            args += ["--config-env", self.spec.config_env]

        if self.spec.region:
            args += ["--region", self.spec.region]

        args += self.spec.args.capabilities
        args += self.spec.args.artifacts
        overrides = list(self.spec.args.overrides)

        if source:
            overrides = (overrides or ["--parameter-overrides"]) + [source]
            args += ["--template-file", str(self.spec.root / workload.BUILT)]
            config = self.spec.root / self.spec.options.config

            if config.is_file():
                args += ["--config-file", str(config.resolve())]

        args += overrides
        args += self.spec.args.tags

        return args

    def delete(self) -> None:
        args = [*self._sam(), "delete", "--no-prompts", "--stack-name", self.spec.stack]

        if self.spec.region:
            args += ["--region", self.spec.region]

        shell.run(args, cwd=self.spec.root, env=self.env)

    def validate(self) -> None:
        """`sam validate --lint` where the repository is when it is on disk, else on template.yaml alone, so a readiness check never downloads the release."""
        args = [*shell.require("sam", ""), "validate", "--lint"]

        if self.spec.local is not None:
            shell.run(args, cwd=self.spec.local, env=self.env)
            return

        with tempfile.TemporaryDirectory(prefix="apx-sam-") as folder:
            (Path(folder) / TEMPLATE).write_text(
                self.spec.template.text, encoding="utf-8"
            )
            shell.run(args, cwd=Path(folder), env=self.env)
