"""The steps that read the `live` alias: health and status."""

from __future__ import annotations

from typing import TYPE_CHECKING

from action_platform.core.rollout.operations import OperationContext, OperationResult

from apx_aws.lambda_.deploy.parts import Parts
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.lambda_.deploy.stack import outputs_of, url_of
from apx_aws.lambda_.deploy.traffic import new_version, require_alias

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.target import LambdaTarget


class Probe:
    def __init__(self, target: LambdaTarget) -> None:
        self.target = target

    def health(
        self, ctx: OperationContext, spec: Spec, parts: Parts
    ) -> OperationResult:
        require_alias(spec)
        new = new_version(ctx, parts.alias.read())
        options = spec.options
        found = parts.alias.errors(new, options.health_window)
        data = {"version": new, **found}
        problems = self._problems(spec, parts, found)

        if problems:
            return OperationResult(
                False, f"version {new}: " + "; ".join(problems), new, data
            )

        return OperationResult(
            True,
            f"version {new}: {int(found['Invocations'])} invocations, no errors or throttles in {options.health_window}s",
            new,
            data,
        )

    def status(
        self, ctx: OperationContext, spec: Spec, parts: Parts
    ) -> OperationResult:
        require_alias(spec)
        now = parts.alias.read()
        shares = ", ".join(f"{v} {round(w * 100)}%" for v, w in now["weights"].items())
        detail = f"live serves {now['version']}" + (
            f", {shares}" if shares else " at 100%"
        )

        return OperationResult(True, detail, now["version"], dict(now))

    def _problems(self, spec: Spec, parts: Parts, found: dict) -> list[str]:
        options = spec.options
        problems = []

        if found["Errors"] > options.max_errors:
            problems.append(f"{int(found['Errors'])} errors (max {options.max_errors})")

        if found["Throttles"] > options.max_throttles:
            problems.append(
                f"{int(found['Throttles'])} throttles (max {options.max_throttles})"
            )

        url = url_of(outputs_of(parts.stack.describe()))

        if url and options.health:
            unhealthy = self.target.health.answers(url.rstrip("/") + options.health)

            if unhealthy:
                problems.append(unhealthy)

        return problems
