"""The variables the platform hands, written to a stack a CI job deploys: a stack update that sets their parameters and keeps every other one. The job's `sam deploy` then keeps their previous value, which it would not do for a function's configuration changed outside CloudFormation."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_aws.lambda_.abc import Stack
from apx_aws.lambda_.deploy import workload
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.lambda_.deploy.stack import parameters_of
from apx_aws.lambda_.deploy.template import AUTO_EXPAND, TEMPLATE
from apx_aws.shared.abc import Access
from apx_aws.shared.runtime import shell

BODY_MAX = 51_200
UNCHANGED = "No updates are to be performed"


class Handover:
    def __init__(self, spec: Spec, access: Access) -> None:
        self.spec = spec
        self.env = access.env

    def run(self, variables: dict[str, str], live: Stack) -> None:
        """Set `variables` on the `live` stack, a rollback the platform can finish finished first; ends once the update is complete."""
        try:
            values = workload.parameters(variables)
        except workload.Unpatchable as e:
            raise DeployError(
                f"aws/lambda cannot hand the function the platform's variables: {e}"
            ) from None

        release = self._parsed(self.spec.template.text)
        released = self._released(release, variables)
        live.finish_rollback()

        if not released:
            emit(f"aws/lambda: {TEMPLATE} has no Lambda function to hand variables to")

            return

        stack = self.spec.stack
        described = live.describe()

        if described is None:
            raise DeployError(
                f"stack {stack} was not found or cannot be read: the platform hands its variables to a stack that exists"
            )

        current = parameters_of(described)
        kept = [
            {"ParameterKey": name, "UsePreviousValue": True}
            for name in current
            if name not in values
        ]
        handed = [
            {"ParameterKey": name, "ParameterValue": value}
            for name, value in values.items()
        ]
        request: dict[str, Any] = {
            "StackName": stack,
            "Parameters": [*kept, *handed],
            "Capabilities": sorted({*described.get("Capabilities", []), AUTO_EXPAND}),
            "TemplateBody": self._wired(release, variables),
        }

        with request_file(request) as source:
            try:
                self._aws("update-stack", "--cli-input-json", source)
            except DeployError as e:
                if UNCHANGED in str(e):
                    return

                raise

        self._aws("wait", "stack-update-complete", "--stack-name", stack)

    def _released(self, template: dict, variables: dict[str, str]) -> bool:
        """Whether the release has a function to hand `variables` to; refused when its template does not declare their parameters or a function does not use them, since the job's `sam deploy` would drop them."""
        if not workload.functions(template):
            return False

        declared = template.get("Parameters") or {}
        missing = [
            f"{workload.parameter(name)} ({name})"
            for name in variables
            if workload.parameter(name) not in declared
        ]

        if missing:
            raise DeployError(
                f"{TEMPLATE} does not declare {', '.join(missing)}: the job that deploys {self.spec.stack} would drop what the platform hands; declare them under Parameters and reference them in the functions' environment"
            )

        unused = workload.unused(template, variables)

        if unused:
            listed = "; ".join(
                f"{function}: "
                + ", ".join(f"{name} from {workload.parameter(name)}" for name in names)
                for function, names in unused.items()
            )

            raise DeployError(
                f"{TEMPLATE} declares the parameters but its functions do not use them, so the job that deploys {self.spec.stack} would drop what the platform hands; set these variables in their environment, or once under Globals: {listed}"
            )

        return True

    def _wired(self, release: dict, names: Iterable[str]) -> str:
        """The live template with the parameters, the variables and a new mark, so the update publishes the version the alias serves."""
        body = self._aws(
            "get-template",
            "--stack-name",
            self.spec.stack,
            "--template-stage",
            "Original",
        ).get("TemplateBody")
        template = body if isinstance(body, dict) else self._parsed(str(body or ""))

        try:
            covered = workload.inject(template, names)
        except workload.Unpatchable as e:
            raise DeployError(
                f"stack {self.spec.stack} cannot take the platform's variables: {e}"
            ) from None

        if not covered:
            raise DeployError(
                f"stack {self.spec.stack} has no Lambda function to hand the platform's variables to"
            )

        pinned = workload.pinned(release, template)

        if pinned:
            raise DeployError(
                f"{TEMPLATE} keeps {', '.join(pinned)} on a Lambda version published before, so {self.spec.stack} would go on serving the old variables: use AWS::Serverless::Function with AutoPublishAlias instead of those resources, or publish the version under a new logical id"
            )

        text = json.dumps(template, default=str, separators=(",", ":"))

        if len(text.encode("utf-8")) > BODY_MAX:
            raise DeployError(
                f"the template of {self.spec.stack} is over the {BODY_MAX} bytes CloudFormation takes inline: make the template smaller, or set run_by to platform"
            )

        return text

    def _parsed(self, text: str) -> dict:
        from samcli.yamlhelper import yaml_parse

        try:
            template = yaml_parse(text)
        except Exception as e:
            raise DeployError(
                f"the template of {self.spec.stack} cannot be read: {str(e).splitlines()[0][:200]}"
            ) from None

        if not isinstance(template, dict):
            raise DeployError(f"the template of {self.spec.stack} is not a mapping")

        return template

    def _aws(self, *args: str) -> dict:
        return shell.aws("cloudformation", *args, region=self.spec.region, env=self.env)


@contextmanager
def request_file(request: dict[str, Any]) -> Iterator[str]:
    """`file://<path>` for `--cli-input-json`: created with mode 0600, deleted on the way out whatever happens."""
    fd, path = tempfile.mkstemp(prefix="apx-cfn-", suffix=".json")

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(request, out)

        yield "file://" + Path(path).as_posix()
    finally:
        with suppress(FileNotFoundError):
            os.unlink(path)
