"""The `sam deploy` arguments a spec adds to what samconfig.toml sets."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from apx_aws.lambda_.deploy.template import IAM, NAMED_IAM, PARAMETERS

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.spec import Spec

LOCKED = ("Stage", "PermissionsBoundaryArn", "RolePath")


@dataclass(frozen=True)
class Arguments:
    spec: Spec

    @property
    def companion_stack(self) -> str:
        """The stack `sam deploy --resolve-image-repos` keeps the image repositories in, named as SAM names it."""
        digest = hashlib.md5(self.spec.stack.encode("utf-8"), usedforsecurity=False)

        return f"{self.spec.stack[:104]}-{digest.hexdigest()[:8]}-CompanionStack"

    @property
    def image_repositories(self) -> str:
        """The repositories of the companion stack, as SAM names them: the stack without anything but lowercase letters and digits, then its hash."""
        stack = self.spec.stack
        digest = hashlib.md5(stack.encode("utf-8"), usedforsecurity=False)
        escaped = re.sub(r"[^a-z0-9]", "", stack.lower())

        return f"{escaped}{digest.hexdigest()[:8]}/*"

    @property
    def missing_capabilities(self) -> list[str]:
        declared = self.spec.config.declared_capabilities

        return [
            c
            for c in self.spec.template.needed_capabilities
            if c not in declared and not (c == IAM and NAMED_IAM in declared)
        ]

    @property
    def capabilities(self) -> list[str]:
        """`--capabilities` when the template needs one samconfig.toml does not set: samconfig.toml's own plus the missing ones, since the flag replaces the file's."""
        missing = self.missing_capabilities

        if not missing:
            return []

        return [
            "--capabilities",
            *dict.fromkeys([*self.spec.config.declared_capabilities, *missing]),
        ]

    @property
    def artifacts(self) -> list[str]:
        """`--resolve-s3` unless samconfig.toml names a bucket or already resolves one, and `--resolve-image-repos` for a template with an image function unless samconfig.toml names the repositories or already resolves them."""
        params = self.spec.config.params
        args = []

        if not (params.get("s3_bucket") or params.get("resolve_s3")):
            args.append("--resolve-s3")

        if (
            self.spec.template.has_image
            and not params.get("image_repository")
            and not params.get("image_repositories")
            and not params.get("resolve_image_repos")
        ):
            args.append("--resolve-image-repos")

        return args

    @property
    def overrides(self) -> list[str]:
        """`--parameter-overrides`: the stage's own from samconfig.toml, then Stage set to the scope's `stage` (its name unless `[deploy.scopes]` says otherwise), the boundary of a connected account and a Node app's Architecture — the CLI flag replaces the file's, so they all go together."""
        spec = self.spec
        own = [
            item
            for item in str(spec.config.params.get("parameter_overrides") or "").split()
            if item.split("=", 1)[0] not in LOCKED
        ]
        own.append(f"Stage={spec.stage}")

        if spec.connected:
            own.append(f"PermissionsBoundaryArn={spec.connected.boundary}")
            own.append(f"RolePath={spec.connected.role_path}")

        architecture = spec.template.architecture

        if architecture:
            own = [i for i in own if i.split("=", 1)[0] != "Architecture"]
            own.append(f"Architecture={architecture}")

        if spec.template.takes_labels:
            own = [i for i in own if i.split("=", 1)[0] not in PARAMETERS]
            own += [f"{k}={v}" for k, v in self.parameters.items()]

        return ["--parameter-overrides", " ".join(own)]

    @property
    def parameters(self) -> dict[str, str]:
        """What the overlay's template turns into the HTTP API's tags and the function's description, which stack tags do not reach."""
        labels = self.spec.labels
        ref = labels.ref

        return dict(
            zip(
                PARAMETERS,
                (
                    ref.organization if ref else "",
                    ref.project if ref else "",
                    ref.app if ref else "",
                    labels.release,
                    labels.repository,
                    labels.prefix,
                ),
                strict=True,
            )
        )

    @property
    def tags(self) -> list[str]:
        """`--tags` for a deploy the platform names: the stage's own from samconfig.toml plus the labels, which CloudFormation hands to every resource that takes stack tags — the prefix among them, the tag the boundary scopes the execution role by."""
        spec = self.spec

        if not spec.ref and not spec.connected:
            return []

        labels = spec.labels.tags
        own = [
            item
            for item in str(spec.config.params.get("tags") or "").split()
            if item.split("=", 1)[0] not in labels
        ]
        own += [f"{k}={v}" for k, v in labels.items()]

        return ["--tags", " ".join(own)]
