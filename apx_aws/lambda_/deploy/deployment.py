"""One `aws/lambda` deploy: build, hand the runtime variables, bind the platform's domains, `sam deploy`, release the certificate of a domain that left, label, probe health, prune."""

from __future__ import annotations

from typing import TYPE_CHECKING

from action_platform.core.context import Context, DeployResult
from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_aws.lambda_.deploy import native, network, workload
from apx_aws.lambda_.deploy.domains import ACTIVE, Certificates, DomainBinder
from apx_aws.lambda_.deploy.parts import Parts
from apx_aws.lambda_.deploy.sam import HINT
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.lambda_.deploy.stack import (
    UNFINISHED,
    outputs_of,
    parameters_of,
    url_of,
)
from apx_aws.shared.runtime import shell

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.target import LambdaTarget


class Deployment:
    def __init__(self, target: LambdaTarget) -> None:
        self.target = target

    def run(self, ctx: Context, variables: dict[str, str], prune: bool) -> DeployResult:
        shell.require("sam", HINT)
        spec = self.target.spec(ctx)
        spec.deployable()
        spec.stack
        access = self.target.credentials(ctx, spec).access(spec)
        parts = self.target.parts(spec, access)
        self._guard(spec)
        joined = network.wanted(ctx, spec.region)
        binder = DomainBinder(
            spec, Certificates(spec.region, access, tags=spec.labels.tags)
        )
        hostnames = getattr(ctx, "hostnames", ())

        if getattr(ctx, "bind_only", False) and hostnames:
            probed = self._probe(spec, parts, binder, hostnames)

            if probed is not None:
                return probed

        joined = network.usable(joined, spec.region, access.env)
        parts.sam.build()
        self._reject_native(spec)
        parts.stack.clear_failed_creation()
        parts.stack.finish_rollback()
        described = parts.stack.describe()
        network.join(spec.root / workload.BUILT, joined, outputs_of(described))
        plan = binder.plan(hostnames, parameters_of(described))
        parameters = {**self._inject(spec, variables), **plan.parameters}
        failed = self._publish(spec, parts, parameters)

        if failed is not None:
            return failed

        binder.released(plan)
        parts.labelling.apply()
        outputs = outputs_of(parts.stack.describe())
        url = url_of(outputs)
        unhealthy = self._unhealthy(spec, url)

        if unhealthy is not None:
            return unhealthy

        if prune:
            self.target.prune(spec, parts)

        result = DeployResult(
            ok=True, target=self.target.name, version=spec.version, url=url
        )
        domains = binder.finish(plan, outputs)

        if domains:
            result.domains = domains

        return result

    def _probe(
        self,
        spec: Spec,
        parts: Parts,
        binder: DomainBinder,
        hostnames: tuple[str, ...],
    ) -> DeployResult | None:
        """A bind attempt whose certificate has not issued answers the bindings from the stack as it runs, without shipping the release again; None when the deploy must run: a binding is active, a hostname leaves the stack or the stack answers no URL."""
        described = parts.stack.describe()
        plan = binder.plan(hostnames, parameters_of(described))
        url = url_of(outputs_of(described))

        if plan.released or not url:
            return None

        if any(row["state"] == ACTIVE for row in plan.bindings):
            return None

        emit(
            "aws/lambda: no certificate issued yet: the bindings answered without a deploy"
        )

        return DeployResult(
            ok=True,
            target=self.target.name,
            version=spec.version,
            url=url,
            domains=plan.bindings,
        )

    def _guard(self, spec: Spec) -> None:
        if spec.connected and not spec.template.takes_boundary:
            raise DeployError(
                "template.yaml lacks the PermissionsBoundaryArn or RolePath parameter, so the execution role "
                "would land outside what a connected account may create: apply the aws/lambda overlay again "
                "(Configuration → Deploy target, or action-platform cloud set aws/lambda)"
            )

    def _reject_native(self, spec: Spec) -> None:
        addons = native.in_build(spec.root)

        if addons:
            raise DeployError(f"{native.reason(addons)}. To fix: {native.FIX}")

    def _publish(
        self, spec: Spec, parts: Parts, parameters: dict[str, str]
    ) -> DeployResult | None:
        """The failed result when `sam deploy` fails, else None."""
        try:
            parts.sam.deploy(parameters)
        except DeployError as e:
            return DeployResult(
                ok=False,
                target=self.target.name,
                version=spec.version,
                error=self._reason(spec, parts, e),
            )

        return None

    def _reason(self, spec: Spec, parts: Parts, error: DeployError) -> str:
        stack = spec.stack
        reason = parts.stack.failure()

        if reason:
            emit(f"aws/lambda: {stack} failed:\n{reason}")

        message = reason.splitlines()[0] if reason else str(error)[-500:]
        state = parts.stack.status()

        if state in UNFINISHED:
            message = f"first deploy of {stack} failed and left it {state} with no resources; fix the cause and deploy again: {message}"

        return network.explained(message)

    def _unhealthy(self, spec: Spec, url: str | None) -> DeployResult | None:
        if not url or not spec.options.health:
            return None

        unhealthy = self.target.health.answers(url.rstrip("/") + spec.options.health)

        if not unhealthy:
            return None

        emit(f"aws/lambda: {unhealthy}")

        return DeployResult(
            ok=False,
            target=self.target.name,
            version=spec.version,
            url=url,
            error=unhealthy,
        )

    def _inject(self, spec: Spec, variables: dict[str, str]) -> dict[str, str]:
        """The handed variables wired into the template `sam build` left, never the tracked one; the parameters `sam deploy` then takes, none when there is no function."""
        if not variables:
            return {}

        built = spec.root / workload.BUILT

        try:
            values = workload.parameters(variables)

            if not built.is_file():
                raise workload.Unpatchable(
                    f"sam build left no {workload.BUILT.as_posix()}"
                )

            covered = workload.patch(built, variables)
        except workload.Unpatchable as e:
            raise DeployError(
                f"aws/lambda cannot hand the function the platform's variables: {e}"
            ) from None

        if not covered:
            emit(
                "aws/lambda: template.yaml has no Lambda function to hand variables to"
            )

            return {}

        return values
