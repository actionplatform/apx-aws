"""What Amplify Hosting answers, as values: the app, the scope's branch and what is read from a job."""

from __future__ import annotations

from dataclasses import dataclass

from action_platform.core.exception import DeployError

HISTORY = "action-platform versions:"


@dataclass(frozen=True)
class App:
    id: str
    name: str
    domain: str
    arn: str = ""


@dataclass(frozen=True)
class Branch:
    name: str
    display: str
    description: str
    arn: str = ""

    @property
    def versions(self) -> list[str]:
        """The versions deployed here, newest first, as the target records them after the branch's own line."""
        _, found, versions = self.description.partition(HISTORY)

        return versions.split() if found else []


def app_of(row: dict) -> App:
    if not row.get("appId"):
        raise DeployError(f"Amplify answered no app: {row}")

    return App(
        id=row["appId"],
        name=row.get("name", ""),
        domain=row.get("defaultDomain", ""),
        arn=row.get("appArn", ""),
    )


def branch_of(row: dict) -> Branch:
    name = row.get("branchName", "")

    return Branch(
        name=name,
        display=row.get("displayName") or name,
        description=row.get("description") or "",
        arn=row.get("branchArn", ""),
    )


def hostnames(associations: list[dict], branch: str, last: bool) -> list[str]:
    """The custom domains deleting `branch` takes down: the subdomains routed to it, or every domain of the app when it is the app's last branch."""
    if last:
        return [a["domainName"] for a in associations if a.get("domainName")]

    found = []

    for association in associations:
        for sub in association.get("subDomains") or []:
            setting = sub.get("subDomainSetting") or {}

            if setting.get("branchName") == branch:
                prefix = setting.get("prefix") or ""
                domain = association.get("domainName", "")
                found.append(f"{prefix}.{domain}" if prefix else domain)

    return found


def url_of(app: App, branch: Branch) -> str:
    return f"https://{branch.display}.{app.domain}"


def failure_of(job: dict) -> str:
    status = (job.get("summary") or {}).get("status", "")
    reasons = [
        f"{s.get('stepName')}: {s.get('statusReason') or s.get('status')}"
        for s in job.get("steps") or []
        if s.get("status") != "SUCCEED"
    ]

    return f"Amplify job {status}" + (f" ({'; '.join(reasons)})" if reasons else "")
