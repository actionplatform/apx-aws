"""Pruning the stale versions of a stack's functions after a deploy."""

from __future__ import annotations

from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_aws.lambda_.deploy import versions
from apx_aws.lambda_.deploy.parts import Parts
from apx_aws.lambda_.deploy.spec import Spec


class VersionPruner:
    def run(self, spec: Spec, parts: Parts) -> None:
        """With `prune_versions`, the stale versions of every function of the stack that has an alias; best effort, a failure never fails the deploy."""
        if not spec.options.prune_versions:
            return

        try:
            functions = parts.stack.functions()
        except DeployError as e:
            emit(f"aws/lambda: versions not pruned: {str(e)[-200:]}")

            return

        for function in dict.fromkeys([spec.function, *functions]):
            self._function(spec, parts, function)

    def _function(self, spec: Spec, parts: Parts, function: str) -> None:
        try:
            removed = versions.prune(
                parts.alias.of(function), spec.config_env == "prod"
            )
        except DeployError as e:
            emit(f"aws/lambda: {function} versions not pruned: {str(e)[-200:]}")

            return

        if removed:
            emit(f"aws/lambda: {function} deleted versions {', '.join(removed)}")
