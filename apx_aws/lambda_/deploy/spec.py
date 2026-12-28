"""What one call is about, resolved once from the target's options, the context and `samconfig.toml`: the scope, the stack, the region, its tags and — for a connected account — the app's prefix, deploy role and boundary. Nothing here talks to AWS.

The repository is read through `ctx.files` when the context has it: on the platform that reads the release through the code host, and only a build puts the files on disk."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.plugins import machine_env

from apx_aws.lambda_.deploy.arguments import Arguments
from apx_aws.lambda_.deploy.config import SamConfig
from apx_aws.lambda_.deploy.limits import FUNCTION_SUFFIX, function_name, stack_name
from apx_aws.lambda_.deploy.options import Options
from apx_aws.lambda_.deploy.template import PARAMETERS, TEMPLATE, Template
from apx_aws.shared.account.account import Connected, connected_account
from apx_aws.shared.naming.env import ref_in, repository_in
from apx_aws.shared.naming.labels import PREFIX_TAG, Labels
from apx_aws.shared.naming.naming import AppRef
from apx_aws.shared.runtime.files import Disk, Files

__all__ = ["PARAMETERS", "PREFIX_TAG", "TEMPLATE", "Options", "Spec"]

DEFAULT_SCOPE = "dev"
REGION_ENV = "AP_AWS_LAMBDA_REGION"


@dataclass(frozen=True)
class Spec:
    context: Context
    files: Files
    scope: str
    version: str
    options: Options
    connected: Connected | None
    ref: AppRef | None = None
    samconfig: dict[str, Any] = field(default_factory=dict)
    default_region: str | None = None

    @classmethod
    def of(cls, ctx: Context, options: Options) -> Spec:
        files = getattr(ctx, "files", None) or Disk(ctx.repo_root)
        text = files.read_text(options.config)

        return cls(
            context=ctx,
            files=files,
            scope=ctx.stage or "",
            version=ctx.next_version,
            options=options,
            connected=_connected(ctx, options),
            ref=ref_in(ctx, options.app),
            samconfig=tomllib.loads(text) if text is not None else {},
            default_region=_default_region(ctx),
        )

    @property
    def project(self) -> dict[str, Any]:
        """The `[project]` table of the app's configuration, empty when it has none."""
        return self.context.configuration.get("project") or {}

    @property
    def template(self) -> Template:
        return Template(self)

    @property
    def config(self) -> SamConfig:
        return SamConfig(self)

    @property
    def args(self) -> Arguments:
        return Arguments(self)

    @property
    def root(self) -> Path:
        """The repository on disk: on the platform, touching it is what downloads the release."""
        return self.context.repo_root

    @property
    def local(self) -> Path | None:
        """The repository's directory when its files already are on disk, without fetching anything."""
        if isinstance(self.files, Disk):
            return self.files.root

        found = getattr(self.files, "root", None)

        return found if isinstance(found, Path) else None

    @property
    def owner(self) -> str:
        """The scope whose stack this one runs on: `main_scope` for a scope in `shared_scopes`, else itself."""
        return self.options.main_scope if self.shares else self.scope

    @property
    def shares(self) -> bool:
        return self.scope in self.options.shared_scopes

    @property
    def covers(self) -> list[str]:
        """The scopes one deploy of this one also ships to: the shared ones when it is the main scope."""
        if self.options.main_scope and self.scope == self.options.main_scope:
            return list(self.options.shared_scopes)

        return []

    def deployable(self) -> None:
        """Refuses a scope that shares another's stack: only the main scope's deploy changes it."""
        if self.shares:
            raise DeployError(
                f"scope {self.scope!r} shares the stack of {self.owner!r}: deploy {self.owner!r}, which updates every scope on it"
            )

    @property
    def config_env(self) -> str:
        return self.options.scope_option(self.owner, "config_env") or (
            "prod" if self.owner == "prod" else "default"
        )

    @property
    def stage(self) -> str:
        return self.options.scope_option(self.scope, "stage") or self.scope

    @property
    def stack(self) -> str:
        """`ap-<org>--<app>--<scope>` for a connected account, whole, or the name a stack made before keeps — the repository's samconfig.toml never has to know the organization — else samconfig.toml's `stack_name`."""
        if self.connected:
            return stack_name(self.connected.naming, self.owner or DEFAULT_SCOPE)

        if not self.config.exists:
            return default_stack(self)

        stack = self.config.params.get("stack_name")

        if not stack:
            raise DeployError(
                f"{self.options.config} has no stack_name for {self.config_env}"
            )

        return stack

    @property
    def region(self) -> str | None:
        """`region` under `[deploy]`, else samconfig.toml's, else the connection's default region."""
        return (
            self.options.region
            or self.config.params.get("region")
            or self.default_region
            or None
        )

    @property
    def labels(self) -> Labels:
        """Who every resource belongs to, the release on it, and the prefix a connected account scopes it by."""
        return Labels(
            ref=self.ref,
            name=self.stack,
            scope=self.scope or DEFAULT_SCOPE,
            release=self.version,
            repository=repository_in(self.context),
            prefix=self.connected.prefix if self.connected else "",
        )

    @property
    def function(self) -> str:
        """The function the `live` alias belongs to: `function` under `[deploy]` or the scope's own, else `<stack>-api`, the overlay's name."""
        named = self.named_function

        if named:
            return function_name(named)

        return f"{self.stack}{FUNCTION_SUFFIX}"

    @property
    def named_function(self) -> str | None:
        return (
            self.options.scope_option(self.owner, "function") or self.options.function
        )


def _default_region(ctx: Context) -> str | None:
    """The aws-lambda connection's `region` option (`AP_AWS_LAMBDA_REGION`), None while it is empty."""
    value = ctx.env.get(REGION_ENV) or machine_env().get(REGION_ENV)

    return (value or "").strip() or None


def _connected(ctx: Context, options: Options) -> Connected | None:
    """The organization's connected account (`AP_AWS_LAMBDA_ROLE_ARN`: an account ID or the role's ARN) and the app's prefix from `AP_APP` — unless `[deploy]` names a role of its own."""
    if options.role_arn:
        return None

    role = ctx.env.get("AP_AWS_LAMBDA_ROLE_ARN") or machine_env().get(
        "AP_AWS_LAMBDA_ROLE_ARN"
    )

    if not role:
        return None

    return connected_account(ctx, role, options.app)


def default_stack(spec: Spec) -> str:
    """`<app>-<scope>` for a repository without samconfig.toml: the platform's app name, else the directory's."""
    name = spec.ref.app if spec.ref and spec.ref.app else spec.root.name
    stack = re.sub(r"[^A-Za-z0-9-]+", "-", f"{name}-{spec.owner or DEFAULT_SCOPE}")
    stack = stack.strip("-")

    return stack if stack[:1].isalpha() else f"app-{stack}"
