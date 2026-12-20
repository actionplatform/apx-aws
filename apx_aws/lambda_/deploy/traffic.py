"""What the `live` alias serves, and the versions an operation names."""

from __future__ import annotations

from action_platform.core.exception import DeployError
from action_platform.core.rollout.operations import OperationContext, OperationResult
from action_platform.runtime.logging import emit

from apx_aws.lambda_.checks.template import ALIAS_FIX, NO_ALIAS
from apx_aws.lambda_.deploy.parts import Parts
from apx_aws.lambda_.deploy.spec import Spec


def require_alias(spec: Spec) -> None:
    if not spec.template.takes_alias:
        raise DeployError(f"{NO_ALIAS}. To fix: {ALIAS_FIX}")


def current_version(parts: Parts) -> str | None:
    try:
        return parts.alias.read()["version"]
    except DeployError:
        return None


def new_version(ctx: OperationContext, now: dict) -> str:
    known = ctx.data.get("new_version") or ctx.external_ref

    if known:
        return str(known)

    return next(iter(now["weights"]), now["version"])


def previous_version(ctx: OperationContext, now: dict, new: str) -> str | None:
    known = ctx.data.get("previous_version")

    if known and str(known) != new:
        return str(known)

    return now["version"] if now["version"] != new else None


def split(now: dict, new: str, previous: str | None = None) -> dict:
    """What the `live` alias serves, as the share of `new` and of the version beside it."""
    primary, weights = (
        str(now["version"]),
        {str(k): float(v) for k, v in (now.get("weights") or {}).items()},
    )

    if new == primary:
        beside = next(iter(weights), None)
        share = round(100 - sum(weights.values()) * 100)
        current = beside or (str(previous) if previous and previous != new else None)
    else:
        share = round(weights.get(new, 0) * 100)
        current = primary

    share = max(0, min(100, share))

    return {
        "current_version": current,
        "new_version": new,
        "current_percent": 100 - share if current else 0,
        "new_percent": share,
    }


def observe(ctx: OperationContext, parts: Parts, result: OperationResult) -> None:
    """Record the traffic split the alias serves after a step that moved it."""
    try:
        now = parts.alias.read()
    except DeployError:
        return

    new = str(
        result.data.get("rolled_back_from")
        or result.data.get("new_version")
        or ctx.data.get("new_version")
        or ctx.external_ref
        or new_version(ctx, now)
    )
    previous = result.data.get("previous_version") or ctx.data.get("previous_version")
    result.data["traffic"] = split(now, new, previous)
    emit(
        f"traffic: {result.data['traffic']['new_percent']}% on {new}, "
        f"{result.data['traffic']['current_percent']}% on "
        f"{result.data['traffic']['current_version'] or 'nothing else'}"
    )
