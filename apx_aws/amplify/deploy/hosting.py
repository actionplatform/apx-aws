"""Amplify Hosting through `aws amplify`: the app and the scope's branch, manual deployments and their jobs."""

from __future__ import annotations

import time

from apx_aws.amplify.deploy.apps import AmplifyApps
from apx_aws.amplify.deploy.branches import AmplifyBranches
from apx_aws.amplify.deploy.jobs import AmplifyJobs
from apx_aws.amplify.deploy.models import (
    App,
    Branch,
    failure_of,
    hostnames,
    url_of,
)
from apx_aws.shared.runtime import shell

__all__ = ["App", "Branch", "Hosting", "failure_of", "hostnames", "url_of"]


class Hosting:
    """The `aws amplify` calls of one region and credentials, split in `apps`, `branches` and `jobs`."""

    def __init__(
        self, region: str, env: dict[str, str] | None, sleep=time.sleep
    ) -> None:
        self.region = region
        self.env = env
        self.apps = AmplifyApps(self.aws)
        self.branches = AmplifyBranches(self.aws)
        self.jobs = AmplifyJobs(self.aws, sleep)

    def aws(self, *args: str) -> dict:
        return shell.aws("amplify", *args, region=self.region, env=self.env)
