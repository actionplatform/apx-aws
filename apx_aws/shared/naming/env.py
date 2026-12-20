"""What the platform tells a deploy about the app through the environment."""

from __future__ import annotations

import os

from action_platform.core.context import Context

from apx_aws.shared.naming.labels import repository_of
from apx_aws.shared.naming.naming import AppRef


def app_in(ctx: Context, app: str | None) -> str:
    return app or ctx.env.get("AP_APP") or os.environ.get("AP_APP", "")


def ref_in(ctx: Context, app: str | None) -> AppRef | None:
    return AppRef.parse(app_in(ctx, app))


def repository_in(ctx: Context) -> str:
    return repository_of(
        ctx.env.get("AP_REPOSITORY") or os.environ.get("AP_REPOSITORY", "")
    )
