"""The CloudShell command that deploys the connect stack on an AWS account."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

CLOUDSHELL = "https://console.aws.amazon.com/cloudshell/home?region=us-east-1"
STACK = "--region us-east-1 --stack-name action-platform-connect"
DEPLOY_TEMPLATE = Path(__file__).parent / "connect" / "deploy.yaml"
TRUSTED = (
    "\"Stacks[0].Parameters[?ParameterKey=='Organization'"
    " || ParameterKey=='Organizations'].ParameterValue\""
)


def connect_command() -> str:
    """What the user pastes in CloudShell: the connect stack from this release's template on GitHub, then the account ID the platform asks for."""
    try:
        ref = f"v{version('apx-aws')}"
    except PackageNotFoundError:
        ref = "master"

    template = f"https://raw.githubusercontent.com/actionplatform/apx-aws/{ref}/apx_aws/shared/connect/deploy.yaml"

    return (
        f"curl -fsSL {template} -o ap-connect.yaml"
        f" && ORGS=$(aws cloudformation describe-stacks {STACK} --query {TRUSTED}"
        " --output text 2>/dev/null | tr '\\t,' '\\n\\n'"
        " | grep -vx -e '' -e 'None' -e '{organization}' | sort -u | paste -sd, -)"
        f" ; aws cloudformation deploy {STACK} --template-file ap-connect.yaml"
        " --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset"
        " --parameter-overrides IssuerUrl={issuer} Organization={organization}"
        ' "Organizations=$ORGS"'
        " && aws sts get-caller-identity --query Account --output text"
    )
