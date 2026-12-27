"""`action-platform aws-lambda …`: the same reads as the tools, from the terminal."""

from __future__ import annotations

import typer
from action_platform.core.exception import DeployError
from rich.console import Console
from rich.table import Table

from apx_aws.shared.account.connect import template_of
from apx_aws.shared.naming.grants import AMPLIFY, LAMBDA, ORGANIZATION, Grant
from apx_aws.shared.naming.installation import key_of
from apx_aws.shared.runtime import shell

app = typer.Typer(
    help="AWS Lambda: connect an account, stacks, functions.",
    no_args_is_help=True,
)
console = Console()


def _table(columns: list[str], rows: list[list[str]]) -> None:
    table = Table(box=None, pad_edge=False)

    for c in columns:
        table.add_column(c)

    for r in rows:
        table.add_row(*r)

    console.print(table)


def parameters(stack_name: str, region: str) -> dict[str, str] | None:
    """The connect stack's parameters; None when there is no such stack."""
    try:
        data = shell.aws(
            "cloudformation",
            "describe-stacks",
            "--stack-name",
            stack_name,
            region=region,
        )
    except DeployError as e:
        if "does not exist" in str(e):
            return None

        raise

    return {
        p["ParameterKey"]: p.get("ParameterValue") or ""
        for p in (data.get("Stacks") or [{}])[0].get("Parameters") or []
    }


def provider_of(issuer: str) -> str:
    """The OIDC provider the account already has for the issuer, since AWS allows one per url; empty when it has none."""
    host = issuer.rstrip("/").removeprefix("https://")
    data = shell.aws("iam", "list-open-id-connect-providers")

    return next(
        (
            entry["Arn"]
            for entry in data.get("OpenIDConnectProviderList") or []
            if entry.get("Arn", "").endswith(f"/{host}")
        ),
        "",
    )


def grant_for(issuer: str, organization: str, service: str) -> Grant:
    found = {s.name: s for s in (LAMBDA, AMPLIFY)}

    if service not in found:
        raise DeployError(f"--service is lambda or amplify, not {service!r}")

    if not ORGANIZATION.fullmatch(organization):
        raise DeployError(f"{organization!r} is not an organization slug")

    return Grant(found[service], key_of(issuer), organization)


@app.command("connect")
def connect(
    issuer: str = typer.Argument(..., help="The platform's public url"),
    organization: str = typer.Argument(..., help="The organization slug"),
    service: str = typer.Option("lambda", help="lambda or amplify, one stack each"),
    region: str = typer.Option("us-east-1", help="Region the stack lives in"),
    stack_name: str = typer.Option(
        "",
        help="The stack to deploy; default the one named after this platform, organization and service",
    ),
    oidc_provider_arn: str = typer.Option(
        "", help="An IAM OIDC provider for the platform that already exists"
    ),
) -> None:
    """Connect the AWS account the CLI is logged in to: one IAM-only stack per platform, organization and service."""
    grant = grant_for(issuer, organization, service)
    stack = stack_name or grant.stack
    found = parameters(stack, region)

    if found is not None and found.get("IssuerUrl") != issuer.rstrip("/"):
        raise DeployError(
            f"the stack {stack} belongs to {found.get('IssuerUrl')}: leave --stack-name out, or give one of its own"
        )

    provider = oidc_provider_arn or (
        found.get("OidcProviderArn", "") if found else provider_of(issuer)
    )
    shell.run(deploy_args(issuer, grant, region, stack, provider))
    show_role(stack, region)


def deploy_args(
    issuer: str,
    grant: Grant,
    region: str,
    stack_name: str,
    oidc_provider_arn: str,
) -> list[str]:
    return [
        *shell.require("aws", "https://aws.amazon.com/cli/"),
        "cloudformation",
        "deploy",
        "--template-file",
        str(template_of(grant.service)),
        "--stack-name",
        stack_name,
        "--region",
        region,
        "--capabilities",
        "CAPABILITY_NAMED_IAM",
        "--no-fail-on-empty-changeset",
        "--parameter-overrides",
        f"IssuerUrl={issuer.rstrip('/')}",
        f"Organization={grant.organization}",
        f"OrganizationCode={grant.code}",
        f"OidcProviderArn={oidc_provider_arn}",
        f"Installation={grant.key}",
    ]


def show_role(stack_name: str, region: str) -> None:
    data = shell.aws(
        "cloudformation", "describe-stacks", "--stack-name", stack_name, region=region
    )
    outputs = {
        o["OutputKey"]: o["OutputValue"]
        for o in (data.get("Stacks") or [{}])[0].get("Outputs") or []
    }
    console.print(f"[bold]DeployRoleArn[/bold]  {outputs.get('DeployRoleArn', '-')}")
    console.print(
        "On the platform: Plugins → AWS Lambda → Configure → Deploy role ARN."
    )


@app.command("stacks")
def stacks(
    prefix: str = typer.Argument(""), region: str | None = typer.Option(None)
) -> None:
    """CloudFormation stacks."""
    data = shell.aws(
        "cloudformation",
        "list-stacks",
        "--stack-status-filter",
        "CREATE_COMPLETE",
        "UPDATE_COMPLETE",
        "ROLLBACK_COMPLETE",
        "UPDATE_ROLLBACK_COMPLETE",
        region=region,
    )
    _table(
        ["stack", "status", "updated"],
        [
            [s["StackName"], s["StackStatus"], s.get("LastUpdatedTime", "")]
            for s in data.get("StackSummaries", [])
            if s["StackName"].startswith(prefix)
        ],
    )


@app.command("functions")
def functions(
    prefix: str = typer.Argument(""), region: str | None = typer.Option(None)
) -> None:
    """Lambda functions."""
    data = shell.aws("lambda", "list-functions", region=region)
    _table(
        ["function", "runtime", "memory"],
        [
            [f["FunctionName"], f.get("Runtime", ""), str(f.get("MemorySize", ""))]
            for f in data.get("Functions", [])
            if f["FunctionName"].startswith(prefix)
        ],
    )
