"""The steps that put a new version behind the `live` alias: deploy, replace, shift."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from action_platform.core.rollout.operations import OperationContext, OperationResult
from action_platform.runtime.logging import emit

from apx_aws.lambda_.deploy.parts import Parts
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.lambda_.deploy.traffic import (
    current_version,
    new_version,
    previous_version,
    require_alias,
)

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.target import LambdaTarget


class Rollout:
    def __init__(self, target: LambdaTarget) -> None:
        self.target = target

    def replace(
        self, ctx: OperationContext, spec: Spec, parts: Parts
    ) -> OperationResult:
        if ctx.data.get("new_version") or ctx.external_ref:
            return self.shift(ctx, spec, parts)

        upto = int(ctx.params.get("upto", ctx.params.get("weight", 100)))

        return self.deploy_new(replace(ctx, params={"weight": upto}), spec, parts)

    def deploy_new(
        self, ctx: OperationContext, spec: Spec, parts: Parts
    ) -> OperationResult:
        weight = int(ctx.params.get("weight", 100))

        if not spec.template.takes_alias:
            return self._unaliased(ctx, spec, weight)

        return self._aliased(ctx, parts, weight)

    def shift(self, ctx: OperationContext, spec: Spec, parts: Parts) -> OperationResult:
        require_alias(spec)
        weight = int(ctx.params.get("weight", ctx.params.get("upto", 100)))
        now = parts.alias.read()
        new = new_version(ctx, now)
        primary = previous_version(ctx, now, new)

        if weight >= 100:
            parts.alias.point(new)

            return OperationResult(
                True, f"{new} serves 100%", new, {"new_version": new}
            )

        if primary is None:
            if now["version"] != new or now["weights"]:
                parts.alias.point(new)

            return OperationResult(
                True,
                f"{new} already serves 100%; nothing to shift",
                new,
                {"new_version": new},
            )

        parts.alias.point(primary, {new: weight / 100})

        return OperationResult(
            True,
            f"{new} serves {weight}%, {primary} {100 - weight}%",
            new,
            {"new_version": new, "previous_version": primary},
        )

    def _unaliased(
        self, ctx: OperationContext, spec: Spec, weight: int
    ) -> OperationResult:
        if weight < 100:
            require_alias(spec)

        result = self.target.deploy(ctx.deploy)

        if not result.ok:
            return OperationResult(False, result.error or "deploy failed")

        return OperationResult(
            True, "deployed; the function has no live alias, so $LATEST serves"
        )

    def _aliased(
        self, ctx: OperationContext, parts: Parts, weight: int
    ) -> OperationResult:
        previous = current_version(parts)
        emit(f"live serves {previous}" if previous else "no live alias yet")
        result = self.target.deploy(ctx.deploy, prune=False)
        new = parts.alias.read()["version"]

        if previous is not None and new != previous and weight < 100:
            parts.alias.point(previous, {new: weight / 100})

        unchanged = previous is None or new == previous
        data = (
            {"new_version": new, "unchanged": True}
            if unchanged
            else {"new_version": new, "previous_version": previous}
        )

        if previous is None:
            data["first_deploy"] = True

        if not result.ok:
            return OperationResult(False, result.error or "deploy failed", new, data)

        return OperationResult(True, self._published(new, previous, weight), new, data)

    def _published(self, new: str, previous: str | None, weight: int) -> str:
        if previous is None:
            return f"version {new} is the first behind the live alias and serves 100%"

        if new == previous:
            return f"version {new} is live; nothing changed"

        return f"version {new} published at {weight}% beside {previous}"
