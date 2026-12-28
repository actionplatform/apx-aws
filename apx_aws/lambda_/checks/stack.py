"""Readiness for the CloudFormation stack: its name, its owner and its state."""

from __future__ import annotations

from action_platform.core.context import Check
from action_platform.core.exception import DeployError

from apx_aws.lambda_.abc import Readiness, Stack
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.lambda_.deploy.stack import FAILED_CREATION, REVIEW, STUCK_ROLLBACK


class SharedStackCheck(Readiness):
    id = "stack.shared"

    def run(self, spec: Spec) -> Check:
        try:
            spec.deployable()
        except DeployError as e:
            return Check(
                self.id, False, str(e), fix=f"deploy the {spec.owner!r} scope instead"
            )

        return Check(self.id, True, "deployed on its own stack")


class StackNameCheck(Readiness):
    id = "stack.name"

    def run(self, spec: Spec) -> Check:
        try:
            stack = spec.stack
            function = spec.function
        except DeployError as e:
            return Check(
                self.id,
                False,
                str(e),
                fix="fill samconfig.toml, or shorten `function` under [deploy]",
            )

        return Check(
            self.id,
            True,
            stack if spec.named_function is None else f"{stack}, function {function}",
        )


class StackStateCheck(Readiness):
    id = "stack.state"

    def __init__(self, stack: Stack, recovers: bool = True) -> None:
        self.stack = stack
        self.recovers = recovers

    def run(self, spec: Spec) -> Check:
        status = self.stack.status()

        if status is None:
            return Check(self.id, True, "no stack yet; the deploy creates it")

        if status in FAILED_CREATION:
            return Check(
                self.id,
                True,
                f"{status}: the failed first creation is deleted before the deploy",
                severity="warning",
            )

        if status == REVIEW:
            return Check(
                self.id,
                True,
                f"{status}: empty stack from a failed first deploy; the deploy creates it",
                severity="warning",
            )

        if status == STUCK_ROLLBACK:
            held = self.stack.held_boundaries()

            if held:
                return self.stuck(spec, held)

        return self.settled(status)

    def stuck(self, spec: Spec, held: list[str]) -> Check:
        """The check for a rollback `held` roles stopped: a deploy the platform runs finishes it, a pipeline's own `sam deploy` does not."""
        detail = f"{STUCK_ROLLBACK}: the older boundary of {', '.join(held)} could not be put back"

        if self.recovers:
            return Check(
                self.id,
                True,
                f"{detail}; the deploy finishes the rollback with the current one",
                severity="warning",
            )

        return Check(
            self.id,
            False,
            detail,
            fix=f"aws cloudformation continue-update-rollback --region {spec.region} --stack-name {spec.stack} --resources-to-skip {' '.join(held)}",
        )

    def settled(self, status: str) -> Check:
        """The check for a status that is neither absent nor a failed first creation."""
        if status.endswith("_IN_PROGRESS"):
            return Check(
                self.id,
                False,
                f"{status}: another operation is running on the stack",
                fix="wait for it to finish, or cancel it in CloudFormation",
            )

        if status.endswith("_FAILED"):
            return Check(
                self.id,
                False,
                status,
                fix="the stack needs attention in CloudFormation before a deploy can update it",
            )

        return Check(self.id, True, status)
