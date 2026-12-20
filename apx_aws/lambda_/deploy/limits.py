"""The AWS limits a Lambda overlay's names must fit, and the scope's stack name within them."""

from __future__ import annotations

from action_platform.core.exception import DeployError
from action_platform.core.naming import fit

from apx_aws.shared.naming.naming import Limit, Prefix, scoped

FUNCTION_SUFFIX = "-api"
FUNCTION_MAX = 64
LEGACY_STACK_MAX = 64 - len(FUNCTION_SUFFIX)
LAMBDA_LIMITS = (
    Limit("Lambda function name", 64, "{name}" + FUNCTION_SUFFIX),
    Limit("CloudFormation stack name", 128),
    Limit("HTTP API name", 128),
    Limit("CloudWatch log group name", 512, "/aws/lambda/{name}" + FUNCTION_SUFFIX),
)


def stack_name(prefix: Prefix, scope: str) -> str:
    """`<prefix>-<scope>` within every Lambda overlay limit, `ap-<org>--<app>--<scope>` for a new one; a stack made before keeps its fitted name."""
    if prefix.legacy:
        return fit(prefix.value, f"-{scope}", LEGACY_STACK_MAX)

    return scoped(prefix, scope, LAMBDA_LIMITS)


def function_name(name: str) -> str:
    """A function name `[deploy]` gives as it is, refused past Lambda's limit."""
    if len(name) > FUNCTION_MAX:
        raise DeployError(
            f"Lambda function name {name!r} is {len(name)} characters, over the {FUNCTION_MAX} AWS allows"
        )

    return name
