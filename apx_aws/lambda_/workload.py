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


def missing(template_text: str, values: dict[str, str]) -> list[str]:
    """The parameters in `values` that template.yaml does not declare: CloudFormation refuses an override for one."""
    return [name for name in values if not declared(template_text, name)]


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
