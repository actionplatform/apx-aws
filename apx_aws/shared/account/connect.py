"""The CloudShell commands that deploy the connect stacks on an AWS account."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

CLOUDSHELL = "https://console.aws.amazon.com/cloudshell/home?region=us-east-1"
REGION = "--region us-east-1"
STACK = "action-platform-connect"
DEPLOY_TEMPLATE = Path(__file__).parents[1] / "connect" / "deploy.yaml"
SOURCE = "https://raw.githubusercontent.com/actionplatform/apx-aws"
CLEAN = "sed -e '/^None$/d' -e '/^$/d'"
STACKS = f"aws cloudformation describe-stacks {REGION}"
OWN_PROVIDER = "\"StackResources[?LogicalResourceId=='Provider'].PhysicalResourceId\""
PROVIDERS = "\"OpenIDConnectProviderList[?ends_with(Arn, '/$HOST')].Arn\""


def stack_command(template: str, file: str, stack: str) -> str:
    """What the user pastes in CloudShell to deploy the connect stack `stack` from the template at the url `template`, ending with the account ID the platform asks for.

    It runs in a subshell that stops at the first failed step. One account serves several installations: the stack named `stack` is updated only when its issuer is this platform, and any other platform gets `stack` plus the key of its issuer. Stacks are looked up by filtering the account's list, so a stack that does not exist is an empty answer and a refused call is a failure. A stack left in ROLLBACK_COMPLETE by a failed first deploy is deleted. The organizations the stack trusts are kept. An OIDC provider another stack made for the issuer is reused, since AWS allows one per url, but never passed to the stack that made it, which would then delete it; one the account still lacks after the deploy is created."""
    steps = (
        "set -eo pipefail",
        "ISSUER={issuer}",
        "HOST=${ISSUER#https://}",
        "KEY=$(printf %s \"$HOST\" | tr 'A-Z' 'a-z' | sha256sum | cut -c1-12)",
        f"BASE={stack}",
        "param() { "
        f"{STACKS} --query \"Stacks[?StackName=='$1'].Parameters[]"
        "|[?ParameterKey=='$2'].ParameterValue\" --output text"
        f" | tr '\\t,' '\\n\\n' | {CLEAN}; }}",
        "status() { "
        f"{STACKS} --query \"Stacks[?StackName=='$1'].StackStatus\" --output text"
        f" | {CLEAN}; }}",
        "providers() { "
        f"aws iam list-open-id-connect-providers --query {PROVIDERS} --output text"
        f" | {CLEAN}; }}",
        f"curl -fsSL {template} -o {file}",
        'OWNER=$(param "$BASE" IssuerUrl)',
        'if [ "$OWNER" = "$ISSUER" ]; then STACK=$BASE; KEY=; else STACK=$BASE-$KEY; fi',
        'STATUS=$(status "$STACK")',
        'if [ "$STATUS" = ROLLBACK_COMPLETE ]; then'
        f' aws cloudformation delete-stack {REGION} --stack-name "$STACK";'
        f' aws cloudformation wait stack-delete-complete {REGION} --stack-name "$STACK";'
        " STATUS=; fi",
        'ORGS=$({ param "$STACK" Organization && param "$STACK" Organizations; }'
        " | sed '/^{organization}$/d' | sort -u | paste -sd, -)",
        'OIDC=$(param "$STACK" OidcProviderArn)',
        "OWN=",
        'if [ -n "$STATUS" ]; then'
        f' OWN=$(aws cloudformation describe-stack-resources {REGION} --stack-name "$STACK"'
        f" --query {OWN_PROVIDER} --output text | {CLEAN}); fi",
        'if [ "$OIDC" = "$OWN" ]; then OIDC=; fi',
        'if [ -z "$OIDC$OWN" ]; then OIDC=$(providers); fi',
        f'aws cloudformation deploy {REGION} --stack-name "$STACK" --template-file {file}'
        " --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset"
        " --parameter-overrides IssuerUrl={issuer} Organization={organization}"
        ' "Organizations=$ORGS" "OidcProviderArn=$OIDC" "Installation=$KEY"',
        "FOUND=$(providers)",
        'if [ -z "$FOUND" ]; then aws iam create-open-id-connect-provider --url {issuer}'
        " --client-id-list sts.amazonaws.com > /dev/null; fi",
        "aws sts get-caller-identity --query Account --output text",
    )

    return f"( {' ; '.join(steps)} )"


def released(template: str) -> str:
    """Where this release's `template`, a path under the package, is on GitHub."""
    try:
        ref = f"v{version('apx-aws')}"
    except PackageNotFoundError:
        ref = "master"

    return f"{SOURCE}/{ref}/apx_aws/{template}"


def connect_command() -> str:
    """The deploy targets' connect stack, from this release's template on GitHub."""
    return stack_command(
        released("shared/connect/deploy.yaml"), "ap-connect.yaml", STACK
    )
