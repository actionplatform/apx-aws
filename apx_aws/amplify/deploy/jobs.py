"""The manual deployments of a branch and the jobs that run them."""

from __future__ import annotations

import time
from collections.abc import Callable

import httpx
from action_platform.core.exception import DeployError

from apx_aws.amplify.abc import Jobs
from apx_aws.amplify.deploy.models import App

DONE = ("SUCCEED", "FAILED", "CANCELLED")
BUSY = ("PENDING", "PROVISIONING", "RUNNING", "CANCELLING")
POLL = 5
TIMEOUT = 900


class AmplifyJobs(Jobs):
    def __init__(self, aws: Callable[..., dict], sleep=time.sleep) -> None:
        self.aws = aws
        self.sleep = sleep

    def recent(self, app: App, branch: str) -> list[dict]:
        return (
            self.aws(
                "list-jobs",
                "--app-id",
                app.id,
                "--branch-name",
                branch,
                "--max-results",
                "5",
            ).get("jobSummaries")
            or []
        )

    def running(self, app: App, branch: str) -> dict | None:
        return next(
            (j for j in self.recent(app, branch) if j.get("status") in BUSY), None
        )

    def publish(self, app: App, branch: str, archive: bytes) -> str:
        """A manual deployment of `archive` on `branch`; the job id."""
        created = self.aws(
            "create-deployment", "--app-id", app.id, "--branch-name", branch
        )
        job, url = created.get("jobId"), created.get("zipUploadUrl")

        if not job or not url:
            raise DeployError(f"create-deployment gave no upload url: {created}")

        upload(url, archive)
        self.aws(
            "start-deployment",
            "--app-id",
            app.id,
            "--branch-name",
            branch,
            "--job-id",
            job,
        )

        return job

    def wait(self, app: App, branch: str, job: str, timeout: int = TIMEOUT) -> dict:
        """The job once it is done; raises DeployError when it is still running after `timeout` seconds."""
        waited = 0

        while True:
            data = self.get(app, branch, job)

            if (data.get("summary") or {}).get("status") in DONE:
                return data

            if waited >= timeout:
                raise DeployError(
                    f"Amplify job {job} on {branch} still running after {timeout}s"
                )

            self.sleep(POLL)
            waited += POLL

    def get(self, app: App, branch: str, job: str) -> dict:
        data = self.aws(
            "get-job", "--app-id", app.id, "--branch-name", branch, "--job-id", job
        )

        return data.get("job") or {}


def upload(url: str, body: bytes) -> None:
    try:
        with httpx.Client(timeout=300) as client:
            response = client.put(
                url, content=body, headers={"Content-Type": "application/zip"}
            )
            response.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise DeployError(
            f"the zip upload failed: HTTP Error {e.response.status_code}"
        ) from e
    except httpx.HTTPError as e:
        raise DeployError(f"the zip upload failed: {e}") from e
