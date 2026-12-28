"""The values the platform hands the deployed function (`AP_RUNTIME_TOKEN`, `AP_API_URL`, `DATABASE_URL`) as template parameters `sam deploy` reads from a file only the deploy's user can read, removed once the deploy ends: never on the command line, in the job log or in an error."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from pathlib import Path

PARAMETERS = {"AP_RUNTIME_TOKEN": "ApRuntimeToken", "AP_API_URL": "ApApiUrl"}


VARIABLE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


class Unpatchable(ValueError):
    """The template has Lambda functions but no place the handed variables can go."""


def parameter(variable: str) -> str:
    """The template parameter `variable` becomes: letters and digits only, one per name."""
    known = PARAMETERS.get(variable)

    if known:
        return known

    if not VARIABLE.fullmatch(variable):
        raise Unpatchable(f"{variable!r} is not a name Lambda takes for a variable")

    words = "".join(word.capitalize() for word in variable.split("_"))
    digest = hashlib.sha256(variable.encode()).hexdigest()[:6]

    return f"ApEnv{words}{digest}"


def parameters(variables: Mapping[str, str]) -> dict[str, str]:
    """The template parameter each variable becomes, with its value."""
    return {parameter(name): value for name, value in variables.items()}


SERVERLESS = "AWS::Serverless::Function"
RAW = "AWS::Lambda::Function"
VERSION = "AWS::Lambda::Version"
ALIAS = "AWS::Lambda::Alias"
LATEST = "$LATEST"
BUILT = Path(".aws-sam") / "build" / "template.yaml"
PLAIN = {"AP_API_URL"}
HANDED = "AP_HANDED"
CODE_HASH = "AutoPublishCodeSha256"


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


def _declaration(variable: str) -> dict:
    declaration = {"Type": "String", "Default": ""}

    if variable in PLAIN:
        return declaration

    return {**declaration, "NoEcho": True}


def _variables(owner: dict, where: str, names: Iterable[str]) -> None:
    variables = _section(
        _section(owner, "Environment", where), "Variables", f"{where}.Environment"
    )

    for name in names:
        variables.setdefault(name, {"Ref": parameter(name)})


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


def _refers(value: object, name: str) -> bool:
    """Whether `value` takes the parameter `name`, through `Ref` or `Fn::Sub`, at any depth."""
    if isinstance(value, list):
        return any(_refers(item, name) for item in value)

    if not isinstance(value, dict):
        return False

    if value.get("Ref") == name:
        return True

    text = value.get("Fn::Sub")

    if isinstance(text, list) and text:
        text = text[0]

    if isinstance(text, str) and f"${{{name}}}" in text:
        return True

    return any(_refers(item, name) for item in value.values())


def _declared_variables(owner: object) -> dict:
    """The `Environment.Variables` of `owner`; empty when they are absent or not a mapping."""
    for key in ("Environment", "Variables"):
        owner = owner.get(key) if isinstance(owner, dict) else None

    return owner if isinstance(owner, dict) else {}


def _inherited_variables(template: dict, resource: dict) -> dict:
    """What `Globals` gives the environment of `resource`: nothing for a raw function or one that ignores it."""
    ignored = resource.get("IgnoreGlobals") or []

    if resource["Type"] != SERVERLESS or ignored == "*" or "Environment" in ignored:
        return {}

    return _declared_variables((template.get("Globals") or {}).get("Function"))


def unused(template: dict, names: Iterable[str]) -> dict[str, list[str]]:
    """By function, the variables of `names` its environment, `Globals` included, does not take from their parameter."""
    names = list(names)
    found = {}

    for function in functions(template):
        resource = template["Resources"][function]
        variables = {
            **_inherited_variables(template, resource),
            **_declared_variables(resource.get("Properties")),
        }
        missing = [
            name for name in names if not _refers(variables.get(name), parameter(name))
        ]

        if missing:
            found[function] = missing

    return found


def inject(template: dict, names: Iterable[str]) -> list[str]:
    """`template` with a parameter and a variable of the functions for each of `names` added where absent, an app's own declarations kept; the functions it covers. SAM functions also get a random mark, so a deploy that changes only values publishes the version their alias serves, and lose `AutoPublishCodeSha256`, which would name that version without looking at the environment."""
    found = functions(template)
    names = list(names)

    if not found:
        return []

    declared = _section(template, "Parameters", "template")

    for name in names:
        declared.setdefault(parameter(name), _declaration(name))

    if SERVERLESS in found.values():
        globals_ = _section(template, "Globals", "template")
        function = _section(globals_, "Function", "Globals")
        _variables(function, "Globals.Function", names)
        function["Environment"]["Variables"][HANDED] = secrets.token_hex(8)

    for name, kind in found.items():
        properties = _section(template["Resources"][name], "Properties", name)

        if kind == SERVERLESS:
            properties.pop(CODE_HASH, None)

            continue

        _variables(properties, f"{name}.Properties", names)

    return sorted(found)


def _follows(served: object, parameters: dict) -> bool:
    """Whether an alias that serves `served` moves with the function: `$LATEST`, or a version some resource of the template publishes."""
    if not isinstance(served, dict):
        return served == LATEST

    if "Fn::GetAtt" in served:
        return True

    if "Ref" in served:
        return served["Ref"] not in parameters

    branches = served.get("Fn::If")

    return isinstance(branches, list) and all(
        _follows(branch, parameters) for branch in branches[1:]
    )


def _of_type(template: dict, kind: str) -> dict[str, dict]:
    resources = template.get("Resources") or {}

    return {
        name: resource.get("Properties") or {}
        for name, resource in resources.items()
        if isinstance(resource, dict) and resource.get("Type") == kind
    }


def pinned(release: dict, live: dict) -> list[str]:
    """What keeps serving the old variables after `release` is deployed over `live`: a version both publish under one logical id, which CloudFormation leaves as it is, and an alias fixed on a version."""
    parameters = release.get("Parameters") or {}
    kept = _of_type(release, VERSION).keys() & _of_type(live, VERSION).keys()
    fixed = {
        name
        for name, alias in _of_type(release, ALIAS).items()
        if not _follows(alias.get("FunctionVersion"), parameters)
    }

    return sorted(kept | fixed)


def patch(path: Path, names: Iterable[str]) -> list[str]:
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

    covered = inject(template, names)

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
