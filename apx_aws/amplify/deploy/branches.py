"""The branches of an Amplify app, one per scope."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from apx_aws.amplify.abc import Branches
from apx_aws.amplify.deploy.models import HISTORY, App, Branch, branch_of

KEPT = 10


class AmplifyBranches(Branches):
    def __init__(self, aws: Callable[..., dict]) -> None:
        self.aws = aws

    def find(self, app: App, name: str) -> Branch | None:
        for row in self.aws("list-branches", "--app-id", app.id).get("branches") or []:
            if row.get("branchName") == name:
                return branch_of(row)

        return None

    def create(self, app: App, name: str, stage: str, tags: dict[str, str]) -> Branch:
        args = [
            "create-branch",
            "--app-id",
            app.id,
            "--branch-name",
            name,
            "--stage",
            stage,
        ]

        if tags:
            args += ["--tags", json.dumps(tags)]

        return branch_of(self.aws(*args).get("branch") or {})

    def record(self, app: App, branch: Branch, version: str, line: str) -> None:
        """The branch's description: its own `line`, then the versions deployed here, newest first."""
        kept = [version, *[v for v in branch.versions if v != version]][:KEPT]
        history = f"{HISTORY} {' '.join(kept)}"
        self.aws(
            "update-branch",
            "--app-id",
            app.id,
            "--branch-name",
            branch.name,
            "--description",
            f"{line}\n{history}" if line else history,
        )

    def set_environment(self, app: App, branch: str, variables: dict[str, str]) -> None:
        """The branch's environment variables merged with `variables`: its own kept, the handed ones refreshed; the values travel in a private file, never on the command line."""
        current = self.variables(app, branch)
        request_ = {
            "appId": app.id,
            "branchName": branch,
            "environmentVariables": {**current, **variables},
        }

        with private_json(request_) as source:
            self.aws("update-branch", "--cli-input-json", source)

    def variables(self, app: App, branch: str) -> dict[str, str]:
        data = self.aws("get-branch", "--app-id", app.id, "--branch-name", branch)

        return (data.get("branch") or {}).get("environmentVariables") or {}

    def names(self, app: App) -> list[str]:
        return [
            b.get("branchName", "")
            for b in self.aws("list-branches", "--app-id", app.id).get("branches") or []
        ]

    def delete(self, app: App, branch: str) -> None:
        self.aws("delete-branch", "--app-id", app.id, "--branch-name", branch)


@contextmanager
def private_json(body: dict) -> Iterator[str]:
    """`file://<path>` of `body` as JSON in a file created with mode 0600, deleted on the way out whatever happens."""
    fd, path = tempfile.mkstemp(prefix="apx-amplify-", suffix=".json")

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(body, out)

        yield "file://" + Path(path).as_posix()
    finally:
        with suppress(FileNotFoundError):
            os.unlink(path)
