"""The CloudShell commands that deploy the connect stacks on an AWS account."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from apx_aws.shared.naming.grants import CUT, LAMBDA, RDS, STACK, WHOLE, Service

CLOUDSHELL = "https://console.aws.amazon.com/cloudshell/home?region=us-east-1"
REGION = "--region us-east-1"
SOURCE = "https://raw.githubusercontent.com/actionplatform/apx-aws"
CLEAN = "sed -e '/^None$/d' -e '/^$/d'"
STACKS = f"aws cloudformation describe-stacks {REGION}"
OWN_PROVIDER = "\"StackResources[?LogicalResourceId=='Provider'].PhysicalResourceId\""
PROVIDERS = "\"OpenIDConnectProviderList[?ends_with(Arn, '/$HOST')].Arn\""
ORGANIZATION_HASH = (
    'HASH=$(printf %s "$ORG" | sha256sum | cut -c1-8)',
    ' "OrganizationHash=$HASH"',
)


def stack_command(template: str, file: str, service: Service) -> str:
    """What the user pastes in CloudShell to deploy the connect stack of `service` from the template at the url `template`, ending with the account ID the platform asks for.

    It runs in a subshell that stops at the first failed step. The stack is this platform's, organization's and service's alone: `action-platform-<key>-<org>-<service>-<type>`. A stack left in ROLLBACK_COMPLETE by a failed first deploy is deleted. An OIDC provider another stack made for the issuer is reused, since AWS allows one per url, but never passed to the stack that made it, which would then delete it; one the account still lacks after the deploy is created."""
    before, extra = ORGANIZATION_HASH if service == RDS else ("", "")
    steps = (
        "set -eo pipefail",
        "ISSUER={issuer}",
        "HOST=${ISSUER#https://}",
        "KEY=$(printf %s \"$HOST\" | tr 'A-Z' 'a-z' | sha256sum | cut -c1-12)",
        "ORG={organization}",
        "CODE=$ORG",
        f"if [ ${{#ORG}} -gt {WHOLE} ]; then"
        f' CODE=$(printf %s "$ORG" | cut -c1-{CUT})-$(printf %s "$ORG" | sha256sum | cut -c1-6); fi',
        *([before] if before else []),
        f"PREFIX={STACK}",
        f"GRANT={service.slug}",
        "STACK=$PREFIX-$KEY-$ORG-$GRANT",
        "param() { "
        f"{STACKS} --query \"Stacks[?StackName=='$1'].Parameters[]"
        "|[?ParameterKey=='$2'].ParameterValue\" --output text"
        f" | {CLEAN}; }}",
        "status() { "
        f"{STACKS} --query \"Stacks[?StackName=='$1'].StackStatus\" --output text"
        f" | {CLEAN}; }}",
        "providers() { "
        f"aws iam list-open-id-connect-providers --query {PROVIDERS} --output text"
        f" | {CLEAN}; }}",
        f"curl -fsSL {template} -o {file}",
        'STATUS=$(status "$STACK")',
        'if [ "$STATUS" = ROLLBACK_COMPLETE ]; then'
        f' aws cloudformation delete-stack {REGION} --stack-name "$STACK";'
        f' aws cloudformation wait stack-delete-complete {REGION} --stack-name "$STACK";'
        " STATUS=; fi",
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
        f' "OrganizationCode=$CODE"{extra} "OidcProviderArn=$OIDC" "Installation=$KEY"',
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


def template_of(service: Service) -> Path:
    folder = "lambda_" if service == LAMBDA else service.name

    return Path(__file__).parents[2] / folder / "connect.yaml"


def connect_command(service: Service) -> str:
    """A deploy target's connect stack, from this release's template on GitHub."""
    folder = template_of(service).parent.name

    return stack_command(
        released(f"{folder}/connect.yaml"), f"ap-{service.name}.yaml", service
    )
