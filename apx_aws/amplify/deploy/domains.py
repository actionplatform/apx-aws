"""The scope's manual hostnames bound to its Amplify branch through domain associations: one association per hostname, its certificate validation record and the host its CNAME points at reported back to the platform."""

from __future__ import annotations

from typing import Any

from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_aws.amplify.deploy.hosting import Hosting
from apx_aws.amplify.deploy.models import App

FAILED = ("FAILED",)
READY = ("AWAITING_APP_CNAME", "PENDING_DEPLOYMENT", "AVAILABLE")
DETAIL = 500


def record_of(text: str) -> tuple[str, str, str] | None:
    """The `name`, `type` and `value` of a record Amplify writes as `name type value`."""
    parts = (text or "").split()

    if len(parts) < 3:
        return None

    return parts[0], parts[1], parts[2]


def subdomain_of(association: dict, hostname: str) -> dict | None:
    """The subdomain of `association` that answers `hostname`."""
    domain = association.get("domainName", "")

    for sub in association.get("subDomains") or []:
        prefix = (sub.get("subDomainSetting") or {}).get("prefix") or ""

        if (f"{prefix}.{domain}" if prefix else domain).lower() == hostname:
            return sub

    return None


def entry_of(hostname: str, association: dict, sub: dict) -> dict[str, Any]:
    """What the platform reads for `hostname`: its `state`, the `target` of its CNAME once active, the `detail` and the `validation` records."""
    status = association.get("domainStatus", "")
    reason = association.get("statusReason") or ""
    certificate = record_of(association.get("certificateVerificationDNSRecord", ""))
    target = record_of(sub.get("dnsRecord", ""))
    entry: dict[str, Any] = {"hostname": hostname, "state": "pending"}
    entry["detail"] = f"{status}: {reason}" if reason else status

    if certificate:
        name, kind, value = certificate
        entry["validation"] = [{"name": name, "type": kind, "value": value}]

    if status in FAILED:
        entry["state"] = "failed"
        entry["detail"] = entry["detail"][:DETAIL]

        return entry

    if status in READY and target:
        entry["state"] = "active"
        entry["target"] = target[2]

    return entry


class DomainBinder:
    def __init__(self, hosting: Hosting) -> None:
        self.hosting = hosting

    def bind(self, app: App, branch: str, hostnames: tuple[str, ...]) -> list[dict]:
        """One entry per hostname; a hostname Amplify refuses is reported `failed` with its reason and never fails the deploy."""
        entries = []

        for hostname in dict.fromkeys(h.lower().rstrip(".") for h in hostnames):
            try:
                entries.append(self.one(app, branch, hostname))
            except DeployError as e:
                emit(f"aws/amplify: the domain {hostname} is not bound: {e}")
                entries.append(
                    {"hostname": hostname, "state": "failed", "detail": str(e)[:DETAIL]}
                )

        return entries

    def one(self, app: App, branch: str, hostname: str) -> dict[str, Any]:
        found = self.find(self.hosting.apps.domains(app), hostname)

        if found is None:
            emit(f"aws/amplify: associating {hostname} with {app.id}/{branch}")
            association = self.hosting.apps.associate(app, hostname, "", branch)
        else:
            association, sub = found
            setting = sub.get("subDomainSetting") or {}

            if setting.get("branchName") != branch:
                emit(f"aws/amplify: pointing {hostname} at {app.id}/{branch}")
                association = self.hosting.apps.reassociate(
                    app, association, sub, branch
                )

        sub = subdomain_of(association, hostname)

        if sub is None:
            raise DeployError(f"Amplify answered no subdomain for {hostname}")

        return entry_of(hostname, association, sub)

    @staticmethod
    def find(associations: list[dict], hostname: str) -> tuple[dict, dict] | None:
        for association in associations:
            sub = subdomain_of(association, hostname)

            if sub is not None:
                return association, sub

        return None
