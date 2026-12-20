"""The CloudShell command that deploys the connect stack on an AWS account."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

CLOUDSHELL = "https://console.aws.amazon.com/cloudshell/home?region=us-east-1"
STACK = "--region us-east-1 --stack-name action-platform-connect"
DEPLOY_TEMPLATE = Path(__file__).parents[1] / "connect" / "deploy.yaml"
TRUSTED = (
    "\"Stacks[0].Parameters[?ParameterKey=='Organization'"
    " || ParameterKey=='Organizations'].ParameterValue\""
)
STACK_ISSUER = "\"Stacks[0].Parameters[?ParameterKey=='IssuerUrl'].ParameterValue\""
OWN_PROVIDER = (
    "\"Stacks[0].Parameters[?ParameterKey=='OidcProviderArn'].ParameterValue\""
)
PROVIDERS = "\"OpenIDConnectProviderList[?ends_with(Arn, '/$HOST')].Arn\""
OWNED_PROVIDER = "\"StackResources[?LogicalResourceId=='Provider'].PhysicalResourceId\""


def connect_command() -> str:
    """What the user pastes in CloudShell: the connect stack from this release's template on GitHub, then the account ID the platform asks for. The organizations and the OIDC provider the stack already has are kept while the issuer is the same; an OIDC provider that another stack made for the issuer is reused, since AWS allows one per url, but never the one this stack made itself, which the template would then drop and delete. After the deploy the provider is created when the account has none."""
    try:
        ref = f"v{version('apx-aws')}"
    except PackageNotFoundError:
        ref = "master"

    template = f"https://raw.githubusercontent.com/actionplatform/apx-aws/{ref}/apx_aws/shared/connect/deploy.yaml"

    return (
        f"curl -fsSL {template} -o ap-connect.yaml"
        " && ISSUER={issuer} && HOST=${ISSUER#https://}"
        f" && CURRENT=$(aws cloudformation describe-stacks {STACK} --query {STACK_ISSUER}"
        " --output text 2>/dev/null | grep -vx None)"
        ' ; if [ "$CURRENT" = "$ISSUER" ];'
        f" then ORGS=$(aws cloudformation describe-stacks {STACK} --query {TRUSTED}"
        " --output text 2>/dev/null | tr '\\t,' '\\n\\n'"
        " | grep -vx -e '' -e 'None' -e '{organization}' | sort -u | paste -sd, -);"
        f" OIDC=$(aws cloudformation describe-stacks {STACK} --query {OWN_PROVIDER}"
        " --output text | grep -vx None);"
        " else ORGS=;"
        f" OIDC=$(aws iam list-open-id-connect-providers --query {PROVIDERS}"
        " --output text | grep -vx None); fi"
        f" ; OWN=$(aws cloudformation describe-stack-resources {STACK} --query {OWNED_PROVIDER}"
        " --output text 2>/dev/null | grep -vx None)"
        ' ; [ "$OIDC" != "$OWN" ] || OIDC='
        f" ; aws cloudformation deploy {STACK} --template-file ap-connect.yaml"
        " --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset"
        " --parameter-overrides IssuerUrl={issuer} Organization={organization}"
        ' "Organizations=$ORGS" "OidcProviderArn=$OIDC"'
        f" && {{ aws iam list-open-id-connect-providers --query {PROVIDERS}"
        " --output text | grep -vx None | grep -q ."
        " || aws iam create-open-id-connect-provider --url {issuer}"
        " --client-id-list sts.amazonaws.com > /dev/null; }"
        " && aws sts get-caller-identity --query Account --output text"
    )
