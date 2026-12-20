"""The check that the deploy role may make the calls a deploy makes."""

from __future__ import annotations

from action_platform.core.context import Check
from action_platform.core.exception import DeployError

from apx_aws.amplify.checks.credentials import CredentialsCheck
from apx_aws.amplify.deploy.spec import PREFIX_TAG, Spec
from apx_aws.shared.abc import Access
from apx_aws.shared.naming.arn import role_of
from apx_aws.shared.runtime import shell


class PermissionsCheck:
    """The deploy role simulated against the calls a deploy makes, with the app's prefix as the principal, request and resource tag."""

    id = "aws.permissions"

    def __init__(self, access: Access, credentials: CredentialsCheck) -> None:
        self.access = access
        self.credentials = credentials

    def run(self, spec: Spec) -> Check | None:
        identity = self.credentials.identity
        role = self.access.deploy_role or role_of(identity.get("Arn", ""))

        if not role:
            return None

        context = self.context(spec)
        denied: list[str] = []

        for actions, resources in self.wanted(spec, identity.get("Account", "")):
            try:
                data = self.simulate(role, actions, resources, context)
            except DeployError as e:
                return Check(
                    self.id, True, f"not simulated: {str(e)[:200]}", severity="warning"
                )

            denied += self.refused(data)

        if denied:
            return Check(
                self.id,
                False,
                f"{role} may not: " + "; ".join(denied),
                fix="update the connect stack (apx-aws 1.0.0 or later grants Amplify Hosting): run Connect AWS again",
            )

        return Check(self.id, True, f"{role} may deploy to Amplify Hosting")

    def wanted(self, spec: Spec, account: str) -> list[tuple[list[str], list[str]]]:
        apps = f"arn:aws:amplify:{spec.region}:{account}:apps/*"
        branch = f"{apps}/branches/{spec.branch}"

        return [
            (["amplify:ListApps", "amplify:CreateApp"], ["*"]),
            (["amplify:GetApp", "amplify:GetBranch", "amplify:UpdateBranch"], [branch]),
            (["amplify:CreateBranch"], [branch]),
            (
                ["amplify:CreateDeployment", "amplify:StartDeployment"],
                [f"{branch}/deployments/*"],
            ),
            (["amplify:GetJob", "amplify:ListJobs"], [f"{branch}/jobs/*"]),
        ]

    def context(self, spec: Spec) -> list[str]:
        if not spec.connected:
            return []

        prefix = spec.connected.prefix

        return [
            "--context-entries",
            *(
                f"ContextKeyName={key}/{PREFIX_TAG},ContextKeyValues={prefix},ContextKeyType=string"
                for key in ("aws:PrincipalTag", "aws:RequestTag", "aws:ResourceTag")
            ),
        ]

    def simulate(
        self, role: str, actions: list[str], resources: list[str], context: list[str]
    ) -> dict:
        return shell.aws(
            "iam",
            "simulate-principal-policy",
            "--policy-source-arn",
            role,
            "--action-names",
            *actions,
            "--resource-arns",
            *resources,
            *context,
            env=self.access.env,
        )

    def refused(self, data: dict) -> list[str]:
        return [
            f"{row.get('EvalActionName')} on {row.get('EvalResourceName')}"
            for row in data.get("EvaluationResults") or []
            if row.get("EvalDecision") != "allowed"
        ]
