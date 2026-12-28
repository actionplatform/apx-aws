"""Readiness for the deploy role's permissions, simulated against what the template needs."""

from __future__ import annotations

import re

from action_platform.core.context import Check
from action_platform.core.exception import DeployError

from apx_aws.lambda_.abc import Readiness
from apx_aws.lambda_.checks.credentials import CredentialsCheck
from apx_aws.lambda_.deploy.network import DEPLOYER_ACTIONS, KIND
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.shared.abc import Access
from apx_aws.shared.naming.arn import role_of
from apx_aws.shared.naming.labels import PREFIX_TAG
from apx_aws.shared.runtime import shell

COMPANION_TAG = "AwsSamCliCompanionStack"
NEWER_ROLE = "it updates the deploy role in place with what this release needs, such as ECR for image functions or EC2 for functions in a VPC"

Statement = tuple[list[str], list[str]]


def layers_of(spec: Spec, region: str) -> list[str]:
    text = spec.template.text.replace("${AWS::Region}", region)

    return sorted(
        set(re.findall(r"arn:aws:lambda:[\w-]+:\d{12}:layer:[\w-]+:\d+", text))
    )


def base_statements(spec: Spec, account: str, region: str) -> list[Statement]:
    """What every deploy needs: the stack, the function and its log group."""
    return [
        (
            ["cloudformation:CreateChangeSet", "cloudformation:DescribeStacks"],
            [f"arn:aws:cloudformation:{region}:{account}:stack/{spec.stack}/*"],
        ),
        (
            ["lambda:CreateFunction", "lambda:UpdateFunctionCode"],
            [f"arn:aws:lambda:{region}:{account}:function:{spec.function}"],
        ),
        (
            ["logs:CreateLogGroup"],
            [f"arn:aws:logs:{region}:{account}:log-group:/aws/lambda/{spec.function}"],
        ),
    ]


def image_statements(spec: Spec, account: str, region: str) -> list[Statement]:
    """What an image function adds: the ECR repositories."""
    repositories = (
        f"arn:aws:ecr:{region}:{account}:repository/{spec.args.image_repositories}"
    )

    return [
        (["ecr:GetAuthorizationToken"], ["*"]),
        (["ecr:CreateRepository", "ecr:DescribeRepositories"], [repositories]),
        (
            [
                "ecr:SetRepositoryPolicy",
                "ecr:InitiateLayerUpload",
                "ecr:PutImage",
                "ecr:BatchGetImage",
            ],
            [repositories],
        ),
    ]


def statements_of(spec: Spec, account: str, region: str) -> list[Statement]:
    """Every action and the resources it must reach, for this template."""
    wanted = base_statements(spec, account, region)

    if spec.template.has_image:
        wanted += image_statements(spec, account, region)

    layers = layers_of(spec, region)

    if layers:
        wanted.append((["lambda:GetLayerVersion"], layers))

    network = getattr(spec.context, "network", None)

    if network is not None and network.kind == KIND:
        wanted.append((list(DEPLOYER_ACTIONS), ["*"]))

    if spec.connected and not spec.named_function:
        execution = f"arn:aws:iam::{account}:role{spec.connected.role_path}{spec.stack}-ApiFunctionRole"
        wanted.append((["iam:CreateRole", "iam:PassRole"], [execution]))

    return wanted


def context_of(spec: Spec) -> list[str]:
    """The simulation's context entries for a connected account, empty otherwise."""
    if not spec.connected:
        return []

    context = [
        "--context-entries",
        f"ContextKeyName=aws:PrincipalTag/{PREFIX_TAG},ContextKeyValues={spec.connected.prefix},ContextKeyType=string",
        f"ContextKeyName=iam:PermissionsBoundary,ContextKeyValues={spec.connected.boundary},ContextKeyType=string",
        "ContextKeyName=iam:PassedToService,ContextKeyValues=lambda.amazonaws.com,ContextKeyType=string",
    ]

    if spec.template.has_image:
        context += [
            f"ContextKeyName=aws:RequestTag/{COMPANION_TAG},ContextKeyValues={spec.args.companion_stack},ContextKeyType=string",
            f"ContextKeyName=aws:ResourceTag/{COMPANION_TAG},ContextKeyValues={spec.args.companion_stack},ContextKeyType=string",
        ]

    return context


class PermissionsCheck(Readiness):
    """The deploy role simulated against what the template needs — for a connected account with the session tag, the boundary and the service the execution role goes to as context."""

    id = "aws.permissions"

    def __init__(self, access: Access, credentials: CredentialsCheck) -> None:
        self.access = access
        self.credentials = credentials

    def run(self, spec: Spec) -> Check | None:
        identity = self.credentials.identity
        role = self.access.deploy_role or role_of(identity.get("Arn", ""))

        if not role:
            return None

        wanted = statements_of(
            spec, identity.get("Account", ""), spec.region or "us-east-1"
        )
        context = context_of(spec)

        try:
            denied = self.denied(role, wanted, context)
        except DeployError as e:
            return Check(
                self.id,
                True,
                f"not simulated: {str(e)[:200]}",
                severity="warning",
            )

        if denied:
            return self.refused(spec, role, denied)

        return Check(self.id, True, f"{role} may deploy {spec.stack}")

    def denied(
        self, role: str, wanted: list[Statement], context: list[str]
    ) -> list[str]:
        """The `action on resource` pairs the role may not do."""
        denied: list[str] = []

        for actions, resources in wanted:
            data = shell.aws(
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

            for row in data.get("EvaluationResults") or []:
                if row.get("EvalDecision") != "allowed":
                    denied.append(
                        f"{row.get('EvalActionName')} on {row.get('EvalResourceName')}"
                    )

        return denied

    def refused(self, spec: Spec, role: str, denied: list[str]) -> Check:
        """The failing check, with the fix that fits the account."""
        return Check(
            self.id,
            False,
            f"{role} may not: " + "; ".join(denied),
            fix=(
                "update the connect stack: run the connect command again in AWS CloudShell "
                f"(`action-platform aws-lambda connect`, or Settings › Plugins › AWS Lambda); {NEWER_ROLE}"
                if spec.connected
                else "widen the deploy role's policy"
            ),
        )
