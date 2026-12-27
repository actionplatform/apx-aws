"""`action-platform aws-lambda …`: the same reads as the tools, from the terminal."""

from __future__ import annotations

import typer
from action_platform.core.exception import DeployError
from rich.console import Console
from rich.table import Table

from apx_aws.shared.account.connect import DEPLOY_TEMPLATE, STACK
from apx_aws.shared.naming.installation import key_of, suffixed
from apx_aws.shared.runtime import shell

app = typer.Typer(
    help="AWS Lambda: connect an account, stacks, functions.",
    no_args_is_help=True,
)
console = Console()
CONNECT_TEMPLATE = DEPLOY_TEMPLATE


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


def trusted(found: dict[str, str] | None, organization: str) -> list[str]:
    """The organizations the connect stack already trusts besides `organization`; none when there is no stack yet."""
    params = found or {}
    slugs = [
        params.get("Organization", ""),
        *params.get("Organizations", "").split(","),
    ]

    return sorted({s.strip() for s in slugs if s.strip()} - {organization})


def stack_for(issuer: str, region: str, named: str = "") -> tuple[str, str]:
    """The connect stack of the platform at `issuer` and the key its names carry: the stack `named`, the one made before when it belongs to this platform, else the platform's own. A stack of another platform is refused."""
    url = issuer.rstrip("/")
    found = parameters(named or STACK, region)

    if found is not None and found.get("IssuerUrl") == url:
        return named or STACK, found.get("Installation", "")

    if not named:
        return suffixed(STACK, key_of(url)), key_of(url)

    if found is not None:
        raise DeployError(
            f"the stack {named} belongs to {found.get('IssuerUrl')}: leave --stack-name out, or give one of its own"
        )

    return named, key_of(url)


@app.command("connect")
def connect(
    issuer: str = typer.Argument(..., help="The platform's public url"),
    organization: str = typer.Argument(..., help="The organization slug"),
    region: str = typer.Option("us-east-1", help="Region the stack lives in"),
    stack_name: str = typer.Option(
        "",
        help="The stack to deploy; default the one this platform already has in the account, else one named after it",
    ),
    oidc_provider_arn: str = typer.Option(
        "", help="An IAM OIDC provider for the platform that already exists"
    ),
    organizations: str | None = typer.Option(
        None,
        help="More organization slugs to trust, comma separated; default keeps the ones the stack already trusts",
    ),
) -> None:
    """Connect the AWS account the CLI is logged in to: the IAM-only stack, once per platform, and again for each more organization."""
    stack, key = stack_for(issuer, region, stack_name)
    more = (
        organizations
        if organizations is not None
        else ",".join(trusted(parameters(stack, region), organization))
    )
    shell.run(
        [
            *deploy_args(issuer, organization, region, stack, oidc_provider_arn, more),
            f"Installation={key}",
        ]
    )
    show_role(stack, region)


def deploy_args(
    issuer: str,
    organization: str,
    region: str,
    stack_name: str,
    oidc_provider_arn: str,
    more: str,
) -> list[str]:
    return [
        *shell.require("aws", "https://aws.amazon.com/cli/"),
        "cloudformation",
        "deploy",
        "--template-file",
        str(CONNECT_TEMPLATE),
        "--stack-name",
        stack_name,
        "--region",
        region,
        "--capabilities",
        "CAPABILITY_NAMED_IAM",
        "--no-fail-on-empty-changeset",
        "--parameter-overrides",
        f"IssuerUrl={issuer.rstrip('/')}",
        f"Organization={organization}",
        f"OidcProviderArn={oidc_provider_arn}",
        f"Organizations={more}",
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
