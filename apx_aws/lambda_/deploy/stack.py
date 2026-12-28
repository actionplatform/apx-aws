"""The scope's CloudFormation stack: its status and outputs, clearing a first creation that failed, rolling back."""

from __future__ import annotations

from action_platform.core.exception import DeployError
from action_platform.runtime.logging import logger

from apx_aws.lambda_.abc import Stack
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.shared.abc import Access
from apx_aws.shared.runtime import shell

FAILED_CREATION = ("ROLLBACK_COMPLETE", "ROLLBACK_FAILED")
REVIEW = "REVIEW_IN_PROGRESS"
UNFINISHED = (REVIEW, "CREATE_FAILED", *FAILED_CREATION)
STUCK_ROLLBACK = "UPDATE_ROLLBACK_FAILED"
BOUNDARY_REFUSED = "iam:PutRolePermissionsBoundary"
ROLE_RESOURCE = "AWS::IAM::Role"
FAILED_OPERATION = ("CREATE_FAILED", "UPDATE_FAILED")
FUNCTION_RESOURCE = "AWS::Lambda::Function"
DOMAIN_RESOURCES = ("AWS::ApiGatewayV2::DomainName", "AWS::ApiGateway::DomainName")
MAX_EVENTS = 5


class CloudFormationStack(Stack):
    def __init__(self, spec: Spec, access: Access) -> None:
        self.spec = spec
        self.env = access.env

    def _aws(self, *args: str) -> dict:
        return shell.aws(*args, region=self.spec.region, env=self.env)

    def describe(self) -> dict | None:
        try:
            data = self._aws(
                "cloudformation", "describe-stacks", "--stack-name", self.spec.stack
            )
        except DeployError:
            return None

        rows = data.get("Stacks") or []

        return rows[0] if rows else None

    def status(self) -> str | None:
        row = self.describe()

        return row.get("StackStatus") if row else None

    def clear_failed_creation(self) -> None:
        """A stack whose first creation failed sits in ROLLBACK_COMPLETE — or ROLLBACK_FAILED when a resource could not be rolled back — and refuses updates; it never existed, so it is deleted before the deploy creates it again. When that delete fails on a resource that was never created, it is deleted again with that resource retained."""
        status = self.status()

        if status not in FAILED_CREATION:
            return

        stack = self.spec.stack
        logger.info("stack %s is %s: deleting it before the deploy", stack, status)
        self._delete()

        if self.status() != "DELETE_FAILED":
            return

        stuck = [
            row["LogicalResourceId"]
            for row in self._resources()
            if row.get("ResourceStatus") == "DELETE_FAILED"
        ]
        logger.info("stack %s kept %s: deleting it without them", stack, stuck)
        self._delete(retain=stuck)

    def held_boundaries(self) -> list[str]:
        try:
            rows = self._resources()
        except DeployError:
            return []

        return [
            row["LogicalResourceId"]
            for row in rows
            if row.get("ResourceType") == ROLE_RESOURCE
            and row.get("ResourceStatus") == "UPDATE_FAILED"
            and BOUNDARY_REFUSED in row.get("ResourceStatusReason", "")
        ]

    def finish_rollback(self) -> None:
        """The deploy role may set only its organization's boundary, so a rollback to an older one stops the stack in UPDATE_ROLLBACK_FAILED; the roles are skipped and the next update sets the same boundary again."""
        if self.status() != STUCK_ROLLBACK:
            return

        held = self.held_boundaries()

        if not held:
            return

        stack = self.spec.stack
        logger.info("stack %s is %s: finishing without %s", stack, STUCK_ROLLBACK, held)
        self._aws(
            "cloudformation",
            "continue-update-rollback",
            "--stack-name",
            stack,
            "--resources-to-skip",
            *held,
        )
        self._aws(
            "cloudformation", "wait", "stack-rollback-complete", "--stack-name", stack
        )

    def failure(self) -> str | None:
        """The FAILED events of the latest operation, oldest first — the first one is usually the cause, the rest its rollback."""
        try:
            events = self._aws(
                "cloudformation",
                "describe-stack-events",
                "--stack-name",
                self.spec.stack,
            ).get("StackEvents", [])
        except DeployError:
            return None

        failed = []

        for event in events:
            if (
                event.get("ResourceType") == "AWS::CloudFormation::Stack"
                and event.get("ResourceStatus", "").endswith("_IN_PROGRESS")
                and event.get("LogicalResourceId") == self.spec.stack
                and failed
            ):
                break

            if event.get("ResourceStatus", "").endswith("FAILED") and event.get(
                "ResourceStatusReason"
            ):
                failed.append(
                    f"{event.get('LogicalResourceId')} {event['ResourceStatus']}: {event['ResourceStatusReason']}"
                )

        return "\n".join(reversed(failed[:MAX_EVENTS])) or None

    def functions(self) -> list[str]:
        return [
            row["PhysicalResourceId"]
            for row in self._resources()
            if row.get("ResourceType") == FUNCTION_RESOURCE
            and row.get("PhysicalResourceId")
        ]

    def domains(self) -> list[str]:
        return [
            row["PhysicalResourceId"]
            for row in self._resources()
            if row.get("ResourceType") in DOMAIN_RESOURCES
            and row.get("PhysicalResourceId")
        ]

    def resource_types(self) -> list[str]:
        return sorted(
            {
                row["ResourceType"]
                for row in self._resources()
                if row.get("ResourceType")
            }
        )

    def _resources(self) -> list[dict]:
        """Every resource of the stack: the AWS CLI pages through `list-stack-resources`, where `describe-stack-resources` stops at 100."""
        return self._aws(
            "cloudformation",
            "list-stack-resources",
            "--stack-name",
            self.spec.stack,
        ).get("StackResourceSummaries", [])

    def rollback(self) -> None:
        self._aws("cloudformation", "rollback-stack", "--stack-name", self.spec.stack)

    def _delete(self, retain: list[str] | None = None) -> None:
        """Delete and wait; a delete that fails leaves the stack in DELETE_FAILED for the caller to look at."""
        args = ["cloudformation", "delete-stack", "--stack-name", self.spec.stack]

        if retain:
            args += ["--retain-resources", *retain]

        self._aws(*args)

        try:
            self._aws(
                "cloudformation",
                "wait",
                "stack-delete-complete",
                "--stack-name",
                self.spec.stack,
            )
        except DeployError:
            if retain:
                raise


def outputs_of(row: dict | None) -> dict[str, str]:
    return {
        o["OutputKey"]: o["OutputValue"] for o in ((row or {}).get("Outputs") or [])
    }


def parameters_of(row: dict | None) -> dict[str, str]:
    return {
        p["ParameterKey"]: str(p.get("ParameterValue") or "")
        for p in ((row or {}).get("Parameters") or [])
        if p.get("ParameterKey")
    }


def url_of(outputs: dict[str, str]) -> str | None:
    return (
        outputs.get("ApiUrl")
        or outputs.get("HttpApiUrl")
        or next((v for k, v in outputs.items() if "url" in k.lower()), None)
    )
