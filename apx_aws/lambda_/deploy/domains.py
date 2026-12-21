"""The platform's manual domains on an `aws/lambda` stack: an ACM certificate with DNS validation for the hostname in the stack's region, then the template's API Gateway custom domain and mapping once it is issued. Each hostname answers a binding (`pending`, `active` or `failed`); nothing here ever fails the deploy."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.shared.abc import Access
from apx_aws.shared.runtime import shell

ACTIVE = "active"
PENDING = "pending"
FAILED = "failed"
ISSUED = "ISSUED"
WAITING = "PENDING_VALIDATION"
NAME = "DomainName"
CERTIFICATE = "DomainCertificateArn"
OUTPUT = "CustomDomainTarget"
ATTEMPTS = 5
PAUSE = 2.0
DETAIL = 500


@dataclass(frozen=True)
class Certificate:
    arn: str
    status: str
    validation: tuple[dict[str, str], ...] = ()


@dataclass
class DomainPlan:
    """The parameters `sam deploy` takes for the bound hostname, and the binding of every hostname handed."""

    parameters: dict[str, str] = field(default_factory=dict)
    bindings: list[dict[str, Any]] = field(default_factory=list)


def binding(hostname: str, state: str, detail: str = "", **rest: Any) -> dict[str, Any]:
    return {"hostname": hostname, "state": state, "detail": detail[:DETAIL], **rest}


class Certificates:
    """ACM in the stack's region through the AWS CLI, as the deploy's identity."""

    def __init__(
        self,
        region: str | None,
        access: Access,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.region = region
        self.access = access
        self.sleep = sleep

    def _acm(self, *args: str) -> dict:
        return shell.aws("acm", *args, region=self.region, env=self.access.env)

    def ensure(self, hostname: str) -> Certificate:
        """The certificate for exactly `hostname` that is issued or waits for validation, requested with DNS validation when there is none."""
        arn = self._existing(hostname) or self._request(hostname)

        return self._describe(arn)

    def _existing(self, hostname: str) -> str | None:
        listed = self._acm(
            "list-certificates", "--certificate-statuses", ISSUED, WAITING
        )
        found = [
            row
            for row in listed.get("CertificateSummaryList") or []
            if str(row.get("DomainName") or "").lower() == hostname
        ]
        found.sort(key=lambda row: row.get("Status") != ISSUED)

        return found[0]["CertificateArn"] if found else None

    def _request(self, hostname: str) -> str:
        emit(f"aws/lambda: requesting an ACM certificate for {hostname}")
        token = hashlib.sha256(hostname.encode()).hexdigest()[:32]
        answer = self._acm(
            "request-certificate",
            "--domain-name",
            hostname,
            "--validation-method",
            "DNS",
            "--idempotency-token",
            token,
            "--tags",
            "Key=action-platform:managed-by,Value=action-platform",
        )

        return answer["CertificateArn"]

    def _describe(self, arn: str) -> Certificate:
        for attempt in range(ATTEMPTS):
            answer = self._acm("describe-certificate", "--certificate-arn", arn)
            row = answer.get("Certificate") or {}
            status = str(row.get("Status") or "")
            records = tuple(
                {
                    "name": record["Name"],
                    "type": record["Type"],
                    "value": record["Value"],
                }
                for option in row.get("DomainValidationOptions") or []
                if (record := option.get("ResourceRecord"))
            )

            if status != WAITING or records or attempt == ATTEMPTS - 1:
                return Certificate(arn, status, records)

            self.sleep(PAUSE)

        return Certificate(arn, WAITING)


class DomainBinder:
    def __init__(self, spec: Spec, certificates: Certificates) -> None:
        self.spec = spec
        self.certificates = certificates

    def plan(self, hostnames: Iterable[str]) -> DomainPlan:
        """What `sam deploy` takes to bind the first of `hostnames`; the others are refused, one custom domain per stack."""
        wanted = list(dict.fromkeys(h.lower().rstrip(".") for h in hostnames if h))
        plan = DomainPlan()

        if not wanted:
            return plan

        first, *rest = wanted
        plan.bindings.append(self._first(first, plan))

        for other in rest:
            plan.bindings.append(
                binding(other, FAILED, f"one custom domain per stack: {first} is bound")
            )

        return plan

    def _first(self, hostname: str, plan: DomainPlan) -> dict[str, Any]:
        if not self._takes_domain():
            return binding(
                hostname,
                FAILED,
                f"template.yaml takes no {NAME} and {CERTIFICATE}: apply the aws/lambda overlay again",
            )

        try:
            certificate = self.certificates.ensure(hostname)
        except (DeployError, KeyError) as e:
            return binding(hostname, FAILED, f"ACM: {e}")

        if certificate.status == ISSUED:
            plan.parameters = {NAME: hostname, CERTIFICATE: certificate.arn}

            return binding(hostname, ACTIVE)

        if certificate.status == WAITING:
            return binding(
                hostname,
                PENDING,
                f"ACM certificate {certificate.arn} waits for its DNS validation record",
                validation=list(certificate.validation),
            )

        return binding(hostname, FAILED, f"ACM certificate is {certificate.status}")

    def finish(self, plan: DomainPlan, outputs: dict[str, str]) -> list[dict[str, Any]]:
        """The bindings once the stack is deployed: an active one gets the regional target its record points at."""
        target = outputs.get(OUTPUT, "").lower().rstrip(".")

        for row in plan.bindings:
            if row["state"] != ACTIVE:
                continue

            if target:
                row["target"] = target
            else:
                row["state"] = FAILED
                row["detail"] = f"the stack has no {OUTPUT} output"

        return plan.bindings

    def _takes_domain(self) -> bool:
        text = self.spec.template.text

        return NAME in text and CERTIFICATE in text and OUTPUT in text
