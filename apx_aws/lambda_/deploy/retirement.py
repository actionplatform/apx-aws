"""The steps that take a version out of service: retire the old ones, roll back."""

from __future__ import annotations

from typing import TYPE_CHECKING

from action_platform.core.rollout.operations import OperationContext, OperationResult

from apx_aws.lambda_.deploy.parts import Parts
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.lambda_.deploy.traffic import new_version, previous_version, require_alias

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.target import LambdaTarget


class Retirement:
    def __init__(self, target: LambdaTarget) -> None:
        self.target = target

    def retire_old(
        self, ctx: OperationContext, spec: Spec, parts: Parts
    ) -> OperationResult:
        if not spec.template.takes_alias:
            return OperationResult(
                True, "no live alias: $LATEST serves, nothing to retire"
            )

        now = parts.alias.read()
        new = new_version(ctx, now)
        parts.alias.point(new)
        removed = self._delete_stale(spec, parts, new)
        self.target.prune(spec, parts)
        detail = f"{new} serves 100%"

        if removed:
            detail += f"; deleted versions {', '.join(removed)}"

        return OperationResult(
            True, detail, new, {"new_version": new, "deleted_versions": removed}
        )

    def rollback(
        self, ctx: OperationContext, spec: Spec, parts: Parts
    ) -> OperationResult:
        require_alias(spec)
        now = parts.alias.read()
        new = new_version(ctx, now)

        if ctx.data.get("unchanged"):
            return self._unchanged(parts, now)

        previous = previous_version(ctx, now, new)

        if previous is None:
            earlier = [v for v in parts.alias.versions() if int(v) < int(new)]

            if not earlier:
                return OperationResult(False, "there is no earlier version")

            previous = earlier[-1]

        parts.alias.point(previous)

        return OperationResult(
            True,
            f"{previous} serves 100%",
            previous,
            {"previous_version": previous, "rolled_back_from": new},
        )

    def _delete_stale(self, spec: Spec, parts: Parts, new: str) -> list[str]:
        keep = spec.options.retain_versions
        removed: list[str] = []

        if keep is None:
            return removed

        published = parts.alias.versions()
        stale = [v for v in published if v != new][: max(0, len(published) - keep)]

        for version in stale:
            parts.alias.delete_version(version)
            removed.append(version)

        return removed

    def _unchanged(self, parts: Parts, now: dict) -> OperationResult:
        if now["weights"]:
            parts.alias.point(now["version"])

        return OperationResult(
            True,
            f"this deploy published no new version; {now['version']} stays live",
            now["version"],
            {"previous_version": now["version"]},
        )
