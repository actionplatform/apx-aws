"""What the provider asks: the account ID, printed by a CloudShell command that deploys the databases connect stack, for the connection; where and how large the instance is, for each database."""

from __future__ import annotations

from action_platform.abc.plugin import Option

from apx_aws.rds.settings import DEFAULT_CLASS, DEFAULT_REGION
from apx_aws.shared.account.connect import CLOUDSHELL, released, stack_command
from apx_aws.shared.naming.grants import RDS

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
        action_copy=stack_command(released(TEMPLATE), "ap-databases.yaml", RDS),
    ),
)
DATABASE_OPTIONS = (
    Option(
        "region",
        "Region",
        "text",
        help="Where the database is created.",
        default=DEFAULT_REGION,
    ),
    Option(
        "instance_class",
        "Size",
        "text",
        help="The instance class. It can be changed later in AWS.",
        default=DEFAULT_CLASS,
    ),
)
PRIVATE_OPTIONS = (
    Option(
        "subnet_group",
        "DB subnet group",
        "text",
        help="An existing DB subnet group. Empty takes the default VPC of the region.",
    ),
    Option(
        "security_groups",
        "Security groups",
        "text",
        help="Existing security group ids, comma separated. A Lambda function is put in the same groups, so one of them must let its own members in on port 5432; their rules are never changed. Empty creates a group for this database.",
    ),
)
