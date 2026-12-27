"""The connect form: a CloudShell command that deploys the databases connect stack and prints the account ID, then where and how large the instances are."""

from __future__ import annotations

from action_platform.abc.plugin import Option

from apx_aws.rds.settings import DEFAULT_CLASS, DEFAULT_REGION
from apx_aws.shared.account.connect import CLOUDSHELL, released, stack_command

STACK = "action-platform-databases"
TEMPLATE = "rds/connect.yaml"


OPTIONS = (
    Option(
        "account",
        "AWS account ID",
        "text",
        help="Paste the account ID the command prints.",
        required=True,
        action_label="Connect AWS",
        action_url=CLOUDSHELL,
        action_copy=stack_command(released(TEMPLATE), "ap-databases.yaml", STACK),
    ),
    Option(
        "region",
        "Region",
        "text",
        help="Where new databases are created. Changing it hides the ones already created in the other region.",
        default=DEFAULT_REGION,
    ),
    Option(
        "subnet_group",
        "DB subnet group",
        "text",
        help="An existing DB subnet group in the VPC the apps run in. Empty uses the default VPC.",
    ),
    Option(
        "security_groups",
        "Security groups",
        "text",
        help="Existing security group ids, comma separated, that let the apps in on port 5432. Empty uses the VPC's default group. Their rules are never changed.",
    ),
    Option(
        "instance_class",
        "Instance class",
        "text",
        help="The size of new databases; one already created keeps its own.",
        default=DEFAULT_CLASS,
    ),
)
