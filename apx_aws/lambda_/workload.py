"""The values the platform hands the deployed function (`AP_RUNTIME_TOKEN`, `AP_API_URL`) as template parameters `sam deploy` reads from a file only the deploy's user can read, removed once the deploy ends: never on the command line, in the job log or in an error."""

from __future__ import annotations

import json
import os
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


SERVERLESS = "AWS::Serverless::Function"
RAW = "AWS::Lambda::Function"
BUILT = Path(".aws-sam") / "build" / "template.yaml"
DECLARATIONS = {
    "ApRuntimeToken": {"Type": "String", "Default": "", "NoEcho": True},
    "ApApiUrl": {"Type": "String", "Default": ""},
}


class Unpatchable(ValueError):
    """The template has Lambda functions but no place the runtime variables can go."""


def _intrinsic(value: dict) -> bool:
    if len(value) != 1:
        return False

    key = str(next(iter(value)))

    return key == "Ref" or key.startswith("Fn::")


def _section(parent: dict, key: str, where: str) -> dict:
    value = parent.setdefault(key, {})

    if value is None:
        value = parent[key] = {}

    if not isinstance(value, dict) or _intrinsic(value):
        raise Unpatchable(f"{where}.{key} is not a mapping")

    return value


def _variables(owner: dict, where: str) -> None:
    variables = _section(
        _section(owner, "Environment", where), "Variables", f"{where}.Environment"
    )

    for variable, name in PARAMETERS.items():
        variables.setdefault(variable, {"Ref": name})


def functions(template: dict) -> dict[str, str]:
    """Every Lambda function of the template, by logical id, with its resource type."""
    resources = template.get("Resources")

    if not isinstance(resources, dict):
        return {}

    return {
        name: resource["Type"]
        for name, resource in resources.items()
        if isinstance(resource, dict) and resource.get("Type") in (SERVERLESS, RAW)
    }


def inject(template: dict) -> list[str]:
    """`template` with the runtime parameters and the functions' variables added where absent, an app's own declarations kept; the functions it covers."""
    found = functions(template)

    if not found:
        return []

    declared = _section(template, "Parameters", "template")

    for name, declaration in DECLARATIONS.items():
        declared.setdefault(name, dict(declaration))

    if SERVERLESS in found.values():
        globals_ = _section(template, "Globals", "template")
        _variables(_section(globals_, "Function", "Globals"), "Globals.Function")

    for name, kind in found.items():
        if kind != RAW:
            continue

        properties = _section(template["Resources"][name], "Properties", name)
        _variables(properties, f"{name}.Properties")

    return sorted(found)


def patch(path: Path) -> list[str]:
    """The built template at `path` rewritten with `inject`; it holds references only, never a value."""
    from samcli.yamlhelper import yaml_dump, yaml_parse

    try:
        template = yaml_parse(path.read_text(encoding="utf-8"))
    except Exception as e:
        raise Unpatchable(
            f"{path.name} cannot be read: {str(e).splitlines()[0][:200]}"
        ) from None

    if not isinstance(template, dict):
        raise Unpatchable(f"{path.name} is not a mapping")

    covered = inject(template)

    if covered:
        path.write_text(yaml_dump(template), encoding="utf-8")

    return covered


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
