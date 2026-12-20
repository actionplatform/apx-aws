"""The repository's `template.yaml` and the built one `sam deploy` takes."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from apx_aws.lambda_.deploy import architecture
from apx_aws.lambda_.deploy.workload import BUILT

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.spec import Spec

TEMPLATE = "template.yaml"
ALIAS_LINE = re.compile(r"^\s*AutoPublishAlias:\s*['\"]?live['\"]?\s*$", re.M)
IAM = "CAPABILITY_IAM"
NAMED_IAM = "CAPABILITY_NAMED_IAM"
AUTO_EXPAND = "CAPABILITY_AUTO_EXPAND"
SERVERLESS_TRANSFORM = "AWS::Serverless-2016-10-31"
IAM_RESOURCE = re.compile(r"^\s*Type:\s*['\"]?AWS::(IAM|Serverless)::", re.M)
IMAGE = re.compile(r"^\s*PackageType:\s*['\"]?Image['\"]?\s*$", re.M)
TRANSFORM = re.compile(r"^Transform:[ \t]*(.*)$", re.M)
LIST_ITEM = re.compile(r"^[ \t]+-[ \t]*['\"]?([^'\"\s]+)")
NAMED_RESOURCE = re.compile(
    r"^\s*(RoleName|UserName|GroupName|InstanceProfileName|ManagedPolicyName):",
    re.M,
)
PARAMETERS = (
    "ActionPlatformOrganization",
    "ActionPlatformProject",
    "ActionPlatformApp",
    "ActionPlatformRelease",
    "ActionPlatformRepository",
    "ActionPlatformPrefix",
)


@dataclass(frozen=True)
class Template:
    spec: Spec

    @property
    def path(self) -> Path:
        return self.spec.root / TEMPLATE

    @property
    def exists(self) -> bool:
        return self.spec.files.exists(TEMPLATE)

    @property
    def text(self) -> str:
        return self.spec.files.read_text(TEMPLATE) or ""

    @property
    def deployed_text(self) -> str:
        """The template `sam deploy` takes: the one `sam build` left when it is on disk, else template.yaml."""
        local = self.spec.local
        built = local / BUILT if local is not None else None

        if built is not None and built.is_file():
            return built.read_text(encoding="utf-8")

        return self.text

    @property
    def has_image(self) -> bool:
        """Whether the template `sam deploy` takes has a `PackageType: Image` function."""
        return IMAGE.search(self.deployed_text) is not None

    @property
    def takes_alias(self) -> bool:
        return bool(ALIAS_LINE.search(self.text))

    @property
    def takes_labels(self) -> bool:
        text = self.text

        return all(p in text for p in PARAMETERS)

    @property
    def takes_boundary(self) -> bool:
        text = self.text

        return "PermissionsBoundaryArn" in text and "RolePath" in text

    @property
    def language(self) -> str:
        """`[project] language` in platform.toml, empty when it names none."""
        try:
            found = tomllib.loads(self.spec.files.read_text("platform.toml") or "")
        except tomllib.TOMLDecodeError:
            return ""

        project = found.get("project")

        return str(project.get("language") or "") if isinstance(project, dict) else ""

    @property
    def architecture(self) -> str | None:
        """The build host's arch for a Node app whose template takes the `Architecture` parameter, else None: the template's default stands."""
        if architecture.native(self.language) and architecture.declared(self.text):
            return architecture.host()

        return None

    @property
    def needed_capabilities(self) -> list[str]:
        """What the template needs: `CAPABILITY_IAM` for IAM resources or SAM resources that make roles, `CAPABILITY_NAMED_IAM` for IAM resources with names of their own, `CAPABILITY_AUTO_EXPAND` for a macro other than the SAM transform."""
        text = self.deployed_text
        needed = []

        if IAM_RESOURCE.search(text):
            needed.append(IAM)

        if NAMED_RESOURCE.search(text):
            needed.append(NAMED_IAM)

        if any(name != SERVERLESS_TRANSFORM for name in transforms(text)):
            needed.append(AUTO_EXPAND)

        return needed


def transforms(text: str) -> list[str]:
    """The macros the template's top-level `Transform` names, one or a list."""
    match = TRANSFORM.search(text)

    if match is None:
        return []

    value = match.group(1).strip()

    if value.startswith("["):
        return [
            v.strip(" '\"") for v in value.strip("[]").split(",") if v.strip(" '\"")
        ]

    if value:
        return [value.strip("'\"")]

    return _listed(text[match.end() :])


def _listed(rest: str) -> list[str]:
    names = []

    for line in rest.splitlines()[1:]:
        item = LIST_ITEM.match(line)

        if item is None:
            break

        names.append(item.group(1))

    return names
