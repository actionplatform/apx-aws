"""The one-click connect: a CloudShell command that deploys the secrets connect stack, served by the platform, and prints the account ID the connection's only field takes."""

from __future__ import annotations

from action_platform.abc.plugin import Option

CLOUDSHELL = "https://console.aws.amazon.com/cloudshell/home?region=us-east-1"
STACK = "--region us-east-1 --stack-name action-platform-secrets"
TEMPLATE = "{issuer}/api/v1/services/secrets/backends/aws-ssm/connect.yaml"
TRUSTED = (
    "\"Stacks[0].Parameters[?ParameterKey=='Organization'"
    " || ParameterKey=='Organizations'].ParameterValue\""
)
OWN_PROVIDER = (
    "\"Stacks[0].Parameters[?ParameterKey=='OidcProviderArn'].ParameterValue\""
)
PROVIDERS = "\"OpenIDConnectProviderList[?ends_with(Arn, '/$HOST')].Arn\""


def connect_command() -> str:
    """What the user pastes in CloudShell: the organizations the stack already trusts are kept, and an OIDC provider another stack made for the issuer (the AWS Lambda connect stack's) is reused, since AWS allows one per url."""
    return (
        f"curl -fsSL {TEMPLATE} -o ap-secrets.yaml"
        " && ISSUER={issuer} && HOST=${ISSUER#https://}"
        f" && ORGS=$(aws cloudformation describe-stacks {STACK} --query {TRUSTED}"
        " --output text 2>/dev/null | tr '\\t,' '\\n\\n'"
        " | grep -vx -e '' -e 'None' -e '{organization}' | sort -u | paste -sd, -)"
        f" ; if aws cloudformation describe-stacks {STACK} >/dev/null 2>&1;"
        f" then OIDC=$(aws cloudformation describe-stacks {STACK} --query {OWN_PROVIDER}"
        " --output text | grep -vx None);"
        f" else OIDC=$(aws iam list-open-id-connect-providers --query {PROVIDERS}"
        " --output text | grep -vx None); fi"
        f" ; aws cloudformation deploy {STACK} --template-file ap-secrets.yaml"
        " --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset"
        " --parameter-overrides IssuerUrl={issuer} Organization={organization}"
        ' "Organizations=$ORGS" "OidcProviderArn=$OIDC"'
        " && aws sts get-caller-identity --query Account --output text"
    )


OPTIONS = (
    Option(
        "account",
        "AWS account ID",
        "text",
        help="Paste the account ID the command prints.",
        required=True,
        action_label="Connect AWS",
        action_url=CLOUDSHELL,
        action_copy=connect_command(),
    ),
)
