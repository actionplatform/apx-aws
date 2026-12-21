"""The Amplify apps of an account."""

from __future__ import annotations

import json
from collections.abc import Callable

from apx_aws.amplify.abc import Apps
from apx_aws.amplify.deploy.models import App, app_of


class AmplifyApps(Apps):
    def __init__(self, aws: Callable[..., dict]) -> None:
        self.aws = aws

    def find(self, name: str) -> App | None:
        token = ""

        while True:
            data = self.aws("list-apps", *(["--next-token", token] if token else []))

            for row in data.get("apps") or []:
                if row.get("name") == name:
                    return app_of(row)

            token = data.get("nextToken") or ""

            if not token:
                return None

    def create(self, name: str, tags: dict[str, str], description: str) -> App:
        args = ["create-app", "--name", name, "--platform", "WEB"]

        if tags:
            args += ["--tags", json.dumps(tags)]

        if description:
            args += ["--description", description]

        return app_of(self.aws(*args).get("app") or {})

    def label(self, arn: str, tags: dict[str, str]) -> None:
        """`tags` set on the app or branch at `arn`, as they are at this deploy."""
        if arn and tags:
            self.aws("tag-resource", "--resource-arn", arn, "--tags", json.dumps(tags))

    def describe(self, app: App, description: str) -> None:
        if description:
            self.aws("update-app", "--app-id", app.id, "--description", description)

    def domains(self, app: App) -> list[dict]:
        return (
            self.aws("list-domain-associations", "--app-id", app.id).get(
                "domainAssociations"
            )
            or []
        )

    def associate(self, app: App, domain: str, prefix: str, branch: str) -> dict:
        return (
            self.aws(
                "create-domain-association",
                "--app-id",
                app.id,
                "--domain-name",
                domain,
                "--sub-domain-settings",
                json.dumps([{"prefix": prefix, "branchName": branch}]),
            ).get("domainAssociation")
            or {}
        )

    def reassociate(self, app: App, association: dict, sub: dict, branch: str) -> dict:
        wanted = (sub.get("subDomainSetting") or {}).get("prefix") or ""
        rows = []

        for other in association.get("subDomains") or []:
            setting = other.get("subDomainSetting") or {}
            prefix = setting.get("prefix") or ""
            rows.append(
                {
                    "prefix": prefix,
                    "branchName": branch
                    if prefix == wanted
                    else setting.get("branchName", ""),
                }
            )

        return (
            self.aws(
                "update-domain-association",
                "--app-id",
                app.id,
                "--domain-name",
                association.get("domainName", ""),
                "--sub-domain-settings",
                json.dumps(rows),
            ).get("domainAssociation")
            or {}
        )

    def delete(self, app: App) -> None:
        self.aws("delete-app", "--app-id", app.id)
