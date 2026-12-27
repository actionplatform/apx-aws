"""The VPC a deploy carries, written as `VpcConfig` into the template `sam build` left, never the tracked one. A deploy that carries none writes nothing, so the functions leave it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from action_platform.abc.network import Network
from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_aws.lambda_.deploy.workload import SERVERLESS, functions

KIND = "aws-vpc"
OWN = ("VpcConfig", "CapacityProviderConfig")
POLICY = "AWSLambdaVPCAccessExecutionRole"
POLICY_ARN = f"arn:${{AWS::Partition}}:iam::aws:policy/service-role/{POLICY}"
REFUSED = (
    "ec2:CreateNetworkInterface",
    "CreateNetworkInterface on EC2",
    "ec2:DescribeSecurityGroups",
    "ec2:DescribeSubnets",
    "ec2:DescribeVpcs",
    "ec2:GetSecurityGroupsForVpc",
)


def wanted(ctx: Context, region: str | None) -> Network | None:
    """The VPC the functions join; refused when it is not in the region they run in."""
    network = getattr(ctx, "network", None)

    if network is None or network.kind != KIND:
        return None

    if not region:
        raise DeployError(
            f"the database's VPC is in {network.region} and the function's region is unknown: "
            "set region under [deploy]"
        )

    if network.region != region:
        raise DeployError(
            f"the function runs in {region} and the database's VPC is in {network.region or 'an unnamed region'}: "
            "a function joins only a VPC of its own region, so deploy it there or use a public database"
        )

    if not network.subnets or not network.security_groups:
        raise DeployError("the database's VPC names no subnets or no security groups")

    return network


def join(path: Path, network: Network | None) -> None:
    """Rewrite the built template at `path` so its functions join `network`."""
    if network is None:
        return

    from samcli.yamlhelper import yaml_dump, yaml_parse

    try:
        template = yaml_parse(path.read_text(encoding="utf-8"))
    except Exception as e:
        raise DeployError(
            f"aws/lambda cannot put the function in the database's VPC: {path.name} "
            f"cannot be read: {str(e).splitlines()[0][:200]}"
        ) from None

    joined = attach(template, network) if isinstance(template, dict) else []

    if not joined:
        emit("aws/lambda: no function without a VpcConfig of its own: none joins a VPC")

        return

    path.write_text(yaml_dump(template), encoding="utf-8")
    emit(f"aws/lambda: {', '.join(joined)} joins the database's VPC")


def attach(template: dict[str, Any], network: Network) -> list[str]:
    """Every function that declares no network gets `network` and an execution role that may use it; the functions it covers. Set per function, since SAM adds the lists of Globals to a function's own."""
    shared = _shared(template)
    joined = []

    for name, kind in functions(template).items():
        properties = _properties(template["Resources"][name], name)
        inherited = shared if kind == SERVERLESS else {}

        if any(properties.get(key) or inherited.get(key) for key in OWN):
            continue

        properties["VpcConfig"] = {
            "SubnetIds": list(network.subnets),
            "SecurityGroupIds": list(network.security_groups),
        }

        if properties.get("AutoPublishAlias") or inherited.get("AutoPublishAlias"):
            properties["AutoPublishAliasAllProperties"] = True

        if kind != SERVERLESS or properties.get("Role"):
            _grant(template, name, properties.get("Role"))

        joined.append(name)

    return sorted(joined)


def explained(message: str) -> str:
    """`message` with what to do when AWS refused a permission a function in a VPC needs."""
    if not any(refused in message for refused in REFUSED):
        return message

    return (
        f"{message}: a function in a VPC needs permissions an older connect stack lacks, "
        "so press Connect AWS again on the AWS Lambda connection"
    )


def _shared(template: dict[str, Any]) -> dict[str, Any]:
    found = template.get("Globals")
    found = found.get("Function") if isinstance(found, dict) else None

    return found if isinstance(found, dict) else {}


def _properties(resource: dict[str, Any], name: str) -> dict[str, Any]:
    if resource.get("Properties") is None:
        resource["Properties"] = {}

    if not isinstance(resource["Properties"], dict):
        raise DeployError(
            f"aws/lambda cannot put {name} in the database's VPC: its Properties are not a mapping"
        )

    return resource["Properties"]


def _grant(template: dict[str, Any], function: str, role: Any) -> None:
    """The network interface policy on a role the template creates; one it does not create is only named in the log."""
    owner = template["Resources"].get(_role_name(role))
    created = isinstance(owner, dict) and owner.get("Type") == "AWS::IAM::Role"
    properties = _properties(owner, _role_name(role)) if created else {}
    policies = properties.get("ManagedPolicyArns") or []

    if not created or not isinstance(policies, list):
        emit(
            f"aws/lambda: the role of {function} is not one this deploy can change: it needs {POLICY} to join the VPC"
        )

        return

    if not any(POLICY in str(policy) for policy in policies):
        properties["ManagedPolicyArns"] = [*policies, {"Fn::Sub": POLICY_ARN}]


def _role_name(role: Any) -> str:
    """The logical id in `!GetAtt <role>.Arn`, empty for anything else."""
    target = role.get("Fn::GetAtt") if isinstance(role, dict) else None

    if isinstance(target, str):
        target = target.split(".")

    return str(target[0]) if isinstance(target, list) and target else ""
