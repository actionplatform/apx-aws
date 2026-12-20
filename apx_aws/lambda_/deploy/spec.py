"""What one call is about, resolved once from the target's options, the context and `samconfig.toml`: the scope, the stack, the region, its tags and — for a connected account — the app's prefix, deploy role and boundary. Nothing here talks to AWS.

The repository is read through `ctx.files` when the context has it: on the platform that reads the release through the code host, and only a build puts the files on disk."""

from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.plugins import machine_env

from apx_aws.lambda_.deploy import architecture
from apx_aws.lambda_.deploy.limits import FUNCTION_SUFFIX, function_name, stack_name
from apx_aws.lambda_.deploy.workload import BUILT
from apx_aws.shared.account.account import Connected, connected_account
from apx_aws.shared.naming.env import ref_in, repository_in
from apx_aws.shared.naming.labels import PREFIX_TAG, Labels
from apx_aws.shared.naming.naming import AppRef
from apx_aws.shared.runtime.files import Disk, Files

__all__ = ["PREFIX_TAG", "Options", "Spec"]

TEMPLATE = "template.yaml"
ALIAS_LINE = re.compile(r"^\s*AutoPublishAlias:\s*['\"]?live['\"]?\s*$", re.M)
DEFAULT_SCOPE = "dev"
REGION_ENV = "AP_AWS_LAMBDA_REGION"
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
class Options:
    """What `[deploy]` in platform.toml passes to the target."""

    region: str | None = None
    config: str = "samconfig.toml"
    role_arn: str | None = None
    session_name: str = "action-platform"
    app: str | None = None
    health: str = "/health"
    retain_versions: int | None = None
    function: str | None = None
    prune_versions: bool = False
    max_errors: int = 0
    max_throttles: int = 0
    health_window: int = 300
    scopes: dict[str, dict[str, str]] = field(default_factory=dict)
    main_scope: str | None = None
    shared_scopes: tuple[str, ...] = ()

    def scope_option(self, scope: str, key: str) -> str | None:
        value = (self.scopes.get(scope) or {}).get(key)

        return str(value) if value else None

    def __post_init__(self) -> None:
        if not self.shared_scopes:
            return

        if not self.main_scope:
            raise DeployError(
                "shared_scopes needs main_scope: the scope whose deploy updates the shared stack"
            )

        if self.main_scope in self.shared_scopes:
            raise DeployError(
                f"main_scope {self.main_scope!r} cannot also be in shared_scopes"
            )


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
    def has_config(self) -> bool:
        return self.files.exists(self.options.config)

    @property
    def params(self) -> dict[str, Any]:
        """The stage's samconfig.toml parameters; samconfig.toml is optional, so none without it."""
        return self.file_params

    @property
    def file_params(self) -> dict[str, Any]:
        """The stage's `[<env>.deploy.parameters]` in samconfig.toml, empty when the file or the table is missing."""
        return (
            self.samconfig.get(self.config_env, {})
            .get("deploy", {})
            .get("parameters", {})
        )

    @property
    def stack(self) -> str:
        """`ap-<org>--<app>--<scope>` for a connected account, whole, or the name a stack made before keeps — the repository's samconfig.toml never has to know the organization — else samconfig.toml's `stack_name`."""
        if self.connected:
            return stack_name(self.connected.naming, self.owner or DEFAULT_SCOPE)

        if not self.has_config:
            return self.default_stack

        stack = self.params.get("stack_name")

        if not stack:
            raise DeployError(
                f"{self.options.config} has no stack_name for {self.config_env}"
            )

        return stack

    @property
    def default_stack(self) -> str:
        """`<app>-<scope>` for a repository without samconfig.toml: the platform's app name, else the directory's."""
        name = self.ref.app if self.ref and self.ref.app else self.root.name
        stack = re.sub(r"[^A-Za-z0-9-]+", "-", f"{name}-{self.owner or DEFAULT_SCOPE}")
        stack = stack.strip("-")

        return stack if stack[:1].isalpha() else f"app-{stack}"

    @property
    def region(self) -> str | None:
        """`region` under `[deploy]`, else samconfig.toml's, else the connection's default region."""
        return (
            self.options.region
            or self.file_params.get("region")
            or self.default_region
            or None
        )

    @property
    def deployed_template_text(self) -> str:
        """The template `sam deploy` takes: the one `sam build` left when it is on disk, else template.yaml."""
        built = self.local / BUILT if self.local is not None else None

        if built is not None and built.is_file():
            return built.read_text(encoding="utf-8")

        return self.template_text

    @property
    def has_image(self) -> bool:
        """Whether the template `sam deploy` takes has a `PackageType: Image` function."""
        return IMAGE.search(self.deployed_template_text) is not None

    @property
    def companion_stack(self) -> str:
        """The stack `sam deploy --resolve-image-repos` keeps the image repositories in, named as SAM names it."""
        digest = hashlib.md5(self.stack.encode("utf-8"), usedforsecurity=False)

        return f"{self.stack[:104]}-{digest.hexdigest()[:8]}-CompanionStack"

    @property
    def image_repositories(self) -> str:
        """The repositories of the companion stack, as SAM names them: the stack without anything but lowercase letters and digits, then its hash."""
        digest = hashlib.md5(self.stack.encode("utf-8"), usedforsecurity=False)
        escaped = re.sub(r"[^a-z0-9]", "", self.stack.lower())

        return f"{escaped}{digest.hexdigest()[:8]}/*"

    @property
    def needed_capabilities(self) -> list[str]:
        """What the template needs: `CAPABILITY_IAM` for IAM resources or SAM resources that make roles, `CAPABILITY_NAMED_IAM` for IAM resources with names of their own, `CAPABILITY_AUTO_EXPAND` for a macro other than the SAM transform."""
        text = self.deployed_template_text
        needed = []

        if IAM_RESOURCE.search(text):
            needed.append(IAM)

        if NAMED_RESOURCE.search(text):
            needed.append(NAMED_IAM)

        if any(name != SERVERLESS_TRANSFORM for name in transforms(text)):
            needed.append(AUTO_EXPAND)

        return needed

    @property
    def declared_capabilities(self) -> list[str]:
        """`capabilities` of the stage in samconfig.toml, empty when it sets none."""
        value = self.file_params.get("capabilities")

        if isinstance(value, str):
            return value.replace('"', " ").split()

        return [str(item) for item in value or []]

    @property
    def missing_capabilities(self) -> list[str]:
        declared = self.declared_capabilities

        return [
            c
            for c in self.needed_capabilities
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
            *dict.fromkeys([*self.declared_capabilities, *missing]),
        ]

    @property
    def artifacts(self) -> list[str]:
        """`--resolve-s3` unless samconfig.toml names a bucket or already resolves one, and `--resolve-image-repos` for a template with an image function unless samconfig.toml names the repositories or already resolves them."""
        params = self.file_params
        args = []

        if not (params.get("s3_bucket") or params.get("resolve_s3")):
            args.append("--resolve-s3")

        if (
            self.has_image
            and not params.get("image_repository")
            and not params.get("image_repositories")
            and not params.get("resolve_image_repos")
        ):
            args.append("--resolve-image-repos")

        return args

    @property
    def overrides(self) -> list[str]:
        """`--parameter-overrides`: the stage's own from samconfig.toml, then Stage set to the scope's `stage` (its name unless `[deploy.scopes]` says otherwise), the boundary of a connected account and a Node app's Architecture — the CLI flag replaces the file's, so they all go together."""
        own = [
            item
            for item in str(self.params.get("parameter_overrides") or "").split()
            if item.split("=", 1)[0]
            not in ("Stage", "PermissionsBoundaryArn", "RolePath")
        ]
        own.append(f"Stage={self.stage}")

        if self.connected:
            own.append(f"PermissionsBoundaryArn={self.connected.boundary}")
            own.append(f"RolePath={self.connected.role_path}")

        if self.architecture:
            own = [i for i in own if i.split("=", 1)[0] != "Architecture"]
            own.append(f"Architecture={self.architecture}")

        if self.takes_labels:
            own = [i for i in own if i.split("=", 1)[0] not in PARAMETERS]
            own += [f"{k}={v}" for k, v in self.parameters.items()]

        return ["--parameter-overrides", " ".join(own)]

    @property
    def parameters(self) -> dict[str, str]:
        """What the overlay's template turns into the HTTP API's tags and the function's description, which stack tags do not reach."""
        labels = self.labels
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
    def tags(self) -> list[str]:
        """`--tags` for a deploy the platform names: the stage's own from samconfig.toml plus the labels, which CloudFormation hands to every resource that takes stack tags — the prefix among them, the tag the boundary scopes the execution role by."""
        if not self.ref and not self.connected:
            return []

        labels = self.labels.tags

        own = [
            item
            for item in str(self.params.get("tags") or "").split()
            if item.split("=", 1)[0] not in labels
        ]
        own += [f"{k}={v}" for k, v in labels.items()]

        return ["--tags", " ".join(own)]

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

    @property
    def template(self) -> Path:
        return self.root / TEMPLATE

    @property
    def has_template(self) -> bool:
        return self.files.exists(TEMPLATE)

    @property
    def template_text(self) -> str:
        return self.files.read_text(TEMPLATE) or ""

    @property
    def takes_alias(self) -> bool:
        return bool(ALIAS_LINE.search(self.template_text))

    @property
    def takes_labels(self) -> bool:
        text = self.template_text

        return all(p in text for p in PARAMETERS)

    @property
    def language(self) -> str:
        """`[project] language` in platform.toml, empty when it names none."""
        try:
            found = tomllib.loads(self.files.read_text("platform.toml") or "")
        except tomllib.TOMLDecodeError:
            return ""

        project = found.get("project")

        return str(project.get("language") or "") if isinstance(project, dict) else ""

    @property
    def architecture(self) -> str | None:
        """The build host's arch for a Node app whose template takes the `Architecture` parameter, else None: the template's default stands."""
        if architecture.native(self.language) and architecture.declared(
            self.template_text
        ):
            return architecture.host()

        return None

    @property
    def takes_boundary(self) -> bool:
        text = self.template_text

        return "PermissionsBoundaryArn" in text and "RolePath" in text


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

    names = []

    for line in text[match.end() :].splitlines()[1:]:
        item = LIST_ITEM.match(line)

        if item is None:
            break

        names.append(item.group(1))

    return names
