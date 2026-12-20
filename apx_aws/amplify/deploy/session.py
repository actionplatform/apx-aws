"""The account a deploy runs as and the Amplify Hosting it reaches."""

from __future__ import annotations

from action_platform.core.context import Context

from apx_aws.amplify.deploy.hosting import Hosting
from apx_aws.amplify.deploy.spec import Spec
from apx_aws.shared.abc import Access
from apx_aws.shared.account.credentials import credentials_for


def access_of(ctx: Context, spec: Spec) -> Access:
    return credentials_for(ctx, spec).access(spec)


def hosting_of(spec: Spec, access: Access) -> Hosting:
    return Hosting(spec.region, access.env)
