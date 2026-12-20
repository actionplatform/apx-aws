"""Readiness for the runtime template.yaml runs against the language version the app declares."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from action_platform.core.context import Check
from action_platform.core.language_runtime import (
    LANGUAGES,
    configured,
    parsed,
    version,
)

from apx_aws.lambda_.abc import Readiness
from apx_aws.lambda_.checks.template import project_of
from apx_aws.lambda_.deploy.spec import Spec


def managed(pattern: str) -> Callable[[Spec], str | None]:
    """The template's `Runtime:` identifier when it matches `pattern`."""
    runtime = re.compile(rf"^\s*Runtime:\s*({pattern})\s*$", re.MULTILINE)

    def found(spec: Spec) -> str | None:
        match = runtime.search(spec.template.text)

        return match.group(1) if match else None

    return found


def self_contained(language: str, runtime: str) -> Callable[[Spec], str | None]:
    """`runtime` for an app in `language` the overlay publishes self-contained on `provided.al2023`."""
    provided = managed(r"provided\.al2023")

    def found(spec: Spec) -> str | None:
        if provided(spec) is None or project_of(spec).get("language") != language:
            return None

        return runtime

    return found


@dataclass(frozen=True)
class Runtime:
    check: str
    language: str
    runtime: Callable[[Spec], str | None]


RUNTIMES = (
    Runtime("python", "python", managed(r"python\d+\.\d+")),
    Runtime("node", "node", managed(r"nodejs\d+\.x")),
    Runtime("java", "java", managed(r"java\d+(?:\.al2023)?")),
    Runtime("dotnet", "csharp", self_contained("csharp", "dotnet10")),
)
TEMPLATE_RUNTIME = managed(r"\S+")


class RuntimeCheck(Readiness):
    """With `[project] runtime` set, whether template.yaml runs it (`runtime.template`); without it, whether the template's runtime runs the language version the app declares (`runtime.<language>`), None for an app none of `RUNTIMES` covers."""

    id = "runtime"

    def run(self, spec: Spec) -> Check | None:
        wanted = configured(parsed(spec.files, "platform.toml"))

        if wanted is not None:
            return self.pinned(spec, wanted)

        for row in RUNTIMES:
            runtime = row.runtime(spec)

            if runtime is not None:
                return self.compare(spec, row, runtime)

        return None

    def pinned(self, spec: Spec, wanted: str) -> Check:
        check = f"{self.id}.template"
        have = TEMPLATE_RUNTIME(spec)

        if have == wanted:
            return Check(check, True, f"template.yaml runs {wanted}")

        return Check(
            check,
            False,
            f"template.yaml runs {have or 'no Runtime'}, but platform.toml's [project] runtime is {wanted}",
            fix=f"change the runtime from the app's Settings › Runtime, which rewrites template.yaml, or set `Runtime: {wanted}` in it",
        )

    def compare(self, spec: Spec, row: Runtime, runtime: str) -> Check:
        check = f"{self.id}.{row.check}"
        language = LANGUAGES[row.language]
        have = version(runtime, language.parts)
        declared = language.declared(spec.files)
        wanted = version(declared, language.parts) if declared else None

        if have is None or wanted is None or wanted <= have:
            return Check(check, True, f"{runtime} runs the app's {language.label}")

        need = ".".join(map(str, wanted))
        ceiling = ".".join(map(str, have))

        return Check(
            check,
            False,
            f"the app needs {language.label} {need}, but aws/lambda builds and runs it on {runtime}",
            fix=f"lower {language.files} to {ceiling}, or deploy this app with docker",
        )
