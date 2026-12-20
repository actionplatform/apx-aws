"""Readiness for template.yaml: support, presence, the boundary, the alias, validity and the architecture."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from action_platform.core.context import Check
from action_platform.core.exception import DeployError
from action_platform.core.language_runtime import parsed

from apx_aws.lambda_.abc import Readiness, Sam
from apx_aws.lambda_.deploy import architecture, native
from apx_aws.lambda_.deploy.spec import Spec

INDEX = Path(__file__).parents[1] / "overlays" / "index.json"
UNSUPPORTED = {
    "ruby": "aws/lambda does not run Ruby apps: native gems built on the platform's Debian worker need a newer glibc than Lambda's Amazon Linux 2023 provides",
}
NO_ALIAS = (
    "template.yaml: ApiFunction has no `AutoPublishAlias: live` under its Properties, "
    "so the HTTP API invokes the function's $LATEST and no alias can split its traffic; "
    "rolling, blue-green and canary need it, recreate does not"
)
ALIAS_FIX = (
    "update the aws/lambda overlay (Configuration → Deploy target → apply aws/lambda, "
    "or action-platform cloud set aws/lambda), which adds `AutoPublishAlias: live` "
    "under ApiFunction → Properties, then release; or deploy with Recreate"
)


def project_of(spec: Spec) -> dict[str, Any]:
    """The `[project]` table of the app's platform.toml, empty when there is none."""
    project = parsed(spec.files, "platform.toml").get("project")

    return project if isinstance(project, dict) else {}


def excluded(spec: Spec) -> str | None:
    """Why this app cannot run on aws/lambda, from its language, a Node lockfile's native addons or the overlay's `excludes`, or None."""
    project = project_of(spec)
    language = str(project.get("language") or "")

    if language in UNSUPPORTED:
        return UNSUPPORTED[language]

    if language == "node":
        packages = native.in_lockfile(spec.files)

        if packages:
            return native.reason(packages)

    return overlay_exclusion(project)


def overlay_exclusion(project: dict[str, Any]) -> str | None:
    """The overlay's reason for excluding the app's template, or None."""
    parts = [str(project.get(key) or "") for key in ("type", "stack", "template")]

    if not all(parts):
        return None

    rows = json.loads(INDEX.read_text(encoding="utf-8"))["clouds"][0]["excludes"]

    return next((r["reason"] for r in rows if r["template"] == "/".join(parts)), None)


class SupportedCheck(Readiness):
    id = "template.supported"

    def run(self, spec: Spec) -> Check:
        reason = excluded(spec)

        if reason is None:
            return Check(self.id, True, "the template runs on aws/lambda")

        return Check(self.id, False, reason, fix=native.FIX)


class TemplateCheck(Readiness):
    id = "template.present"

    def run(self, spec: Spec) -> Check:
        if spec.template.exists:
            return Check(self.id, True, "template.yaml is there")

        return Check(
            self.id,
            False,
            "template.yaml not found",
            fix="apply the aws/lambda overlay: action-platform cloud set aws/lambda",
        )


class BoundaryCheck(Readiness):
    id = "template.boundary"

    def run(self, spec: Spec) -> Check:
        if spec.template.takes_boundary:
            return Check(self.id, True, "the execution role takes the boundary")

        return Check(
            self.id,
            False,
            "template.yaml lacks the PermissionsBoundaryArn or RolePath parameter: a connected account creates the execution role only within its boundary, under the app's path",
            fix="apply the aws/lambda overlay again: action-platform cloud set aws/lambda",
        )


class AliasCheck(Readiness):
    id = "template.alias"

    def run(self, spec: Spec) -> Check:
        if spec.template.takes_alias:
            return Check(self.id, True, "ApiFunction publishes the live alias")

        return Check(self.id, False, NO_ALIAS, severity="warning", fix=ALIAS_FIX)


class TemplateValidCheck(Readiness):
    id = "template.valid"

    def __init__(self, sam: Sam) -> None:
        self.sam = sam

    def run(self, spec: Spec) -> Check:
        try:
            self.sam.validate()
        except DeployError as e:
            return Check(self.id, False, str(e), fix="fix template.yaml")

        return Check(self.id, True, "sam validate --lint passes")


class ArchitectureCheck(Readiness):
    """Whether a Node app's function runs on the arch its native dependencies are built for: this host's. None for every other language."""

    id = "template.architecture"

    def run(self, spec: Spec) -> Check | None:
        if not architecture.native(spec.template.language):
            return None

        host = architecture.host()

        runs = spec.template.architecture or architecture.fixed(spec.template.text)

        if runs == host:
            return Check(self.id, True, f"the function runs on {host}, as it is built")

        return Check(
            self.id,
            False,
            f"template.yaml runs the function on {runs} and has no Architecture parameter, "
            f"but {architecture.NATIVE[spec.template.language]} are built on this {host} host and cannot load on {runs}",
            fix="apply the aws/lambda overlay again (action-platform cloud set aws/lambda), which adds the Architecture parameter, then release",
        )
