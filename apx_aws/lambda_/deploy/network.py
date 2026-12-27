"""The VPC a deploy carries, written as `VpcConfig` into the template `sam build` left, never the tracked one. A deploy that carries none writes no `VpcConfig`, so the functions leave it, and their role keeps the policy Lambda needs to delete the network interfaces."""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping
from dataclasses import replace
from itertools import chain, zip_longest
from pathlib import Path
from typing import Any

from action_platform.abc.network import Network
from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_aws.lambda_.deploy.workload import SERVERLESS, functions
from apx_aws.shared.runtime import shell

KIND = "aws-vpc"
OWN = ("VpcConfig", "CapacityProviderConfig")
POLICY = "AWSLambdaVPCAccessExecutionRole"
POLICY_ARN = f"arn:${{AWS::Partition}}:iam::aws:policy/service-role/{POLICY}"
JOINED = "ActionPlatformVpcFunctions"
VARIABLE = "AP_NETWORK"
UNSUITED_ZONES = {"use1-az3"}
MAX_SUBNETS = 16
MAX_GROUPS = 5
DEPLOYER_ACTIONS = (
    "ec2:DescribeSecurityGroups",
    "ec2:DescribeSubnets",
    "ec2:DescribeVpcs",
    "ec2:GetSecurityGroupsForVpc",
)
REFUSED = (
    "ec2:CreateNetworkInterface",
    "CreateNetworkInterface on EC2",
    *DEPLOYER_ACTIONS,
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

    if len(network.security_groups) > MAX_GROUPS:
        raise DeployError(
            f"the database has {len(network.security_groups)} security groups and Lambda takes {MAX_GROUPS}: "
            "remove some from the instance"
        )

    return network


def usable(
    network: Network | None, region: str | None, env: dict[str, str] | None
) -> Network | None:
    """`network` with the subnets a function may use, spread over the zones: none in a zone AWS says not to use with Lambda, and no more than Lambda takes."""
    if network is None:
        return None

    try:
        found = shell.aws(
            "ec2",
            "describe-subnets",
            "--subnet-ids",
            *network.subnets,
            region=region,
            env=env,
        )
    except DeployError as e:
        raise DeployError(explained(str(e))) from None

    zones: dict[str, list[str]] = {}

    for subnet in found.get("Subnets") or []:
        zone = str(subnet.get("AvailabilityZoneId") or "")

        if zone not in UNSUITED_ZONES:
            zones.setdefault(zone, []).append(str(subnet["SubnetId"]))

    if not zones:
        raise DeployError(
            "the database's VPC has no subnet a Lambda function can use "
            f"(AWS says not to use {', '.join(sorted(UNSUITED_ZONES))}): add one in another zone to its DB subnet group"
        )

    rounds = zip_longest(*(sorted(zones[zone]) for zone in sorted(zones)))
    spread = [subnet for subnet in chain.from_iterable(rounds) if subnet]

    return replace(
        network,
        subnets=tuple(spread[:MAX_SUBNETS]),
        security_groups=tuple(sorted(network.security_groups)),
    )


def join(path: Path, network: Network | None, outputs: Mapping[str, str]) -> None:
    """Rewrite the built template at `path` so its functions join `network`; the ones that joined before, which the stack's `outputs` name, keep their policy when they leave."""
    before = {name for name in outputs.get(JOINED, "").split(",") if name}

    if network is None and not before:
        return

    from samcli.yamlhelper import yaml_dump, yaml_parse

    try:
        template = yaml_parse(path.read_text(encoding="utf-8"))
    except Exception as e:
        raise DeployError(
            f"aws/lambda cannot set the function's VPC: {path.name} "
            f"cannot be read: {str(e).splitlines()[0][:200]}"
        ) from None

    if not isinstance(template, dict):
        raise DeployError(
            f"aws/lambda cannot set the function's VPC: {path.name} is not a mapping"
        )

    joined = attach(template, network) if network is not None else []

    if joined:
        emit(
            f"aws/lambda: warning: {', '.join(joined)} runs in the database's VPC and loses outbound internet "
            "unless its subnets route through a NAT gateway"
        )
    elif network is not None:
        emit("aws/lambda: no function without a VpcConfig of its own: none joins a VPC")

    keep(template, before - set(joined))
    _remember(template, before | set(joined))
    path.write_text(yaml_dump(template), encoding="utf-8")


def attach(template: dict[str, Any], network: Network) -> list[str]:
    """Every function that declares no network gets `network` and an execution role that may use it; the functions it covers. Set per function, since SAM adds the lists of Globals to a function's own."""
    joined = []

    for name, properties, inherited in _open(template):
        properties["VpcConfig"] = {
            "SubnetIds": list(network.subnets),
            "SecurityGroupIds": list(network.security_groups),
        }

        if properties.get("AutoPublishAlias") or inherited.get("AutoPublishAlias"):
            _mark(name, properties, network)

        if not _role_from_sam(template, name):
            _grant(template, name, properties.get("Role"))

        joined.append(name)

    return sorted(joined)


def keep(template: dict[str, Any], names: Collection[str]) -> None:
    """The network interface policy stays on the role of each function in `names`: Lambda deletes the interfaces with it after the function left."""
    for name, properties, _ in _open(template):
        if name not in names:
            continue

        if not _role_from_sam(template, name):
            _grant(template, name, properties.get("Role"))

            continue

        policies = properties.get("Policies") or []
        policies = policies if isinstance(policies, list) else [policies]

        if not any(POLICY in str(policy) for policy in policies):
            properties["Policies"] = [*policies, POLICY]


def explained(message: str) -> str:
    """`message` with what to do when AWS refused a permission a function in a VPC needs."""
    if not any(refused in message for refused in REFUSED):
        return message

    return (
        f"{message}: a function in a VPC needs permissions an older connect stack lacks, "
        "so press Connect AWS again on the AWS Lambda connection"
    )


def _open(
    template: dict[str, Any],
) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """The functions that declare no network, each with its properties and the ones it takes from Globals."""
    shared = _shared(template)
    found = []

    for name, kind in functions(template).items():
        properties = _properties(template["Resources"][name], name)
        inherited = shared if kind == SERVERLESS else {}

        if not any(properties.get(key) or inherited.get(key) for key in OWN):
            found.append((name, properties, inherited))

    return found


def _role_from_sam(template: dict[str, Any], name: str) -> bool:
    resource = template["Resources"][name]

    return resource["Type"] == SERVERLESS and not resource["Properties"].get("Role")


def _mark(name: str, properties: dict[str, Any], network: Network) -> None:
    """A variable that names the network: SAM publishes the version the alias serves when the code or the environment changes, never for `VpcConfig` alone."""
    environment = properties.get("Environment") or {}
    variables = (
        environment.get("Variables") or {} if isinstance(environment, dict) else None
    )

    if not isinstance(variables, dict) or set(environment) - {"Variables"}:
        raise DeployError(
            f"aws/lambda cannot put {name} in the database's VPC: its Environment is not a mapping"
        )

    text = ",".join((*network.subnets, *network.security_groups))
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    properties["Environment"] = {"Variables": {**variables, VARIABLE: digest}}


def _remember(template: dict[str, Any], names: Collection[str]) -> None:
    """The functions that are or were in a VPC, as a stack output the next deploy reads."""
    present = sorted(set(names) & set(functions(template)))

    if not present:
        return

    outputs = template.get("Outputs") or {}
    template["Outputs"] = {**outputs, JOINED: {"Value": ",".join(present)}}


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
