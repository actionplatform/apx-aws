"""The values the platform hands the deployed function (`AP_RUNTIME_TOKEN`, `AP_API_URL`) as template parameters `sam deploy` reads from a file only the deploy's user can read, removed once the deploy ends: never on the command line, in the job log or in an error."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

PARAMETERS = {"AP_RUNTIME_TOKEN": "ApRuntimeToken", "AP_API_URL": "ApApiUrl"}


def parameters(variables: dict[str, str]) -> dict[str, str]:
    """The template parameter each known variable becomes; any other variable is left out."""
    return {
        PARAMETERS[name]: value
        for name, value in variables.items()
        if name in PARAMETERS
    }


def declared(template_text: str, name: str) -> bool:
    return re.search(rf"^\s+{re.escape(name)}:\s*$", template_text, re.M) is not None


def mapped(template_text: str, variable: str, name: str) -> bool:
    pattern = rf"^\s+{re.escape(variable)}:\s*!Ref\s+{re.escape(name)}\s*$"

    return re.search(pattern, template_text, re.M) is not None


def missing(template_text: str, values: dict[str, str]) -> list[str]:
    """What template.yaml lacks to take `values`: a parameter it does not declare, or one the function's environment does not map."""
    absent: list[str] = []

    for variable, name in PARAMETERS.items():
        if name not in values:
            continue

        if not declared(template_text, name):
            absent.append(f"the {name} parameter")

        if not mapped(template_text, variable, name):
            absent.append(
                f"{variable}: !Ref {name} under the function's Environment.Variables"
            )

    return absent


@contextmanager
def overrides_file(values: dict[str, str]) -> Iterator[str]:
    """`file://<path>` for `--parameter-overrides`: a YAML file created with mode 0600, deleted on the way out whatever happens."""
    fd, path = tempfile.mkstemp(prefix="apx-sam-", suffix=".yaml")

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(values, out)

        yield "file://" + Path(path).as_posix()
    finally:
        with suppress(FileNotFoundError):
            os.unlink(path)
