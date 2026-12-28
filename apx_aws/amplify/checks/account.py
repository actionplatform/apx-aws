"""The checks that need the AWS account: credentials, permissions and the app."""

from __future__ import annotations

from action_platform.core.context import Check, Context
from action_platform.core.exception import DeployError

from apx_aws.amplify.checks.app import AppCheck
from apx_aws.amplify.checks.credentials import CredentialsCheck
from apx_aws.amplify.checks.permissions import PermissionsCheck
from apx_aws.amplify.deploy.session import access_of, hosting_of
from apx_aws.amplify.deploy.spec import Spec
from apx_aws.shared.account.keys import fix_for


def account_checks(ctx: Context, spec: Spec) -> list[Check]:
    """The credentials, the deploy role's permissions and the app, stopping at the first credentials that do not work."""
    try:
        spec.app_name
        access = access_of(ctx, spec)
    except DeployError as e:
        return [
            Check(
                CredentialsCheck.id,
                False,
                str(e),
                fix=fix_for(
                    str(e),
                    "connect the AWS account under Settings › Plugins (AWS Amplify or AWS Lambda)",
                ),
            )
        ]

    credentials = CredentialsCheck(access)
    checks = [credentials.run(spec)]

    if not checks[-1].ok:
        return checks

    permissions = PermissionsCheck(access, credentials).run(spec)

    if permissions is not None:
        checks.append(permissions)

    checks.append(AppCheck(hosting_of(spec, access)).run(spec))

    return checks
