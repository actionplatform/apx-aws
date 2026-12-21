import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.lambda_.deploy.domains import Certificates, DomainBinder
from apx_aws.lambda_.deploy.target import LambdaTarget
from apx_aws.shared.abc import Access
from apx_aws.shared.runtime import health, shell

ARN = "arn:aws:acm:us-east-1:111:certificate/abc"
HOST = "boochat.boopixel.com"
REGIONAL = "d-xyz.execute-api.us-east-1.amazonaws.com"
TEMPLATE = """Parameters:
  DomainName: {Type: String, Default: ''}
  DomainCertificateArn: {Type: String, Default: ''}
Outputs:
  CustomDomainTarget: {Value: x}
"""
SAMCONFIG = """version = 0.1
[default.deploy.parameters]
stack_name = "help-api-dev"
region = "us-east-1"
"""
RECORD = {
    "Name": "_a1.boochat.boopixel.com.",
    "Type": "CNAME",
    "Value": "_b2.acm-validations.aws.",
}


def described(status: str, record: dict | None = None) -> dict:
    option = {"DomainName": HOST}

    if record is not None:
        option["ResourceRecord"] = record

    return {
        "Certificate": {
            "CertificateArn": ARN,
            "Status": status,
            "DomainValidationOptions": [option],
        }
    }


class FakeAcm:
    def __init__(self, listed: list[dict], described: list[dict]) -> None:
        self.listed = listed
        self.described = list(described)
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args, region=None, cwd=None, env=None):
        self.calls.append(args)

        if args[1] == "list-certificates":
            return {"CertificateSummaryList": self.listed}

        if args[1] == "request-certificate":
            return {"CertificateArn": ARN}

        if args[1] == "describe-certificate":
            return (
                self.described.pop(0) if len(self.described) > 1 else self.described[0]
            )

        raise AssertionError(args)


class Spec:
    def __init__(self, text: str) -> None:
        self.template = mock.Mock(text=text)


class DomainBinderTest(unittest.TestCase):
    def binder(self, acm: FakeAcm, text: str = TEMPLATE) -> DomainBinder:
        self.enterContext(mock.patch.object(shell, "aws", acm))

        return DomainBinder(
            Spec(text), Certificates("us-east-1", Access(None), sleep=lambda _: None)
        )

    def test_no_hostname_binds_nothing(self):
        acm = FakeAcm([], [])

        plan = self.binder(acm).plan(())

        self.assertEqual((plan.parameters, plan.bindings), ({}, []))
        self.assertEqual(acm.calls, [])

    def test_a_new_hostname_requests_a_certificate_and_answers_its_validation(self):
        acm = FakeAcm(
            [],
            [described("PENDING_VALIDATION"), described("PENDING_VALIDATION", RECORD)],
        )

        plan = self.binder(acm).plan([HOST])

        self.assertEqual(plan.parameters, {})
        self.assertIn("request-certificate", [c[1] for c in acm.calls])
        request = next(c for c in acm.calls if c[1] == "request-certificate")
        self.assertIn("DNS", request)
        self.assertEqual(plan.bindings[0]["state"], "pending")
        self.assertEqual(
            plan.bindings[0]["validation"],
            [{"name": RECORD["Name"], "type": "CNAME", "value": RECORD["Value"]}],
        )

    def test_an_issued_certificate_is_reused_and_the_domain_bound(self):
        acm = FakeAcm(
            [{"DomainName": HOST, "CertificateArn": ARN, "Status": "ISSUED"}],
            [described("ISSUED", RECORD)],
        )
        binder = self.binder(acm)

        plan = binder.plan([HOST.upper() + "."])
        bindings = binder.finish(plan, {"CustomDomainTarget": REGIONAL + "."})

        self.assertNotIn("request-certificate", [c[1] for c in acm.calls])
        self.assertEqual(
            plan.parameters, {"DomainName": HOST, "DomainCertificateArn": ARN}
        )
        self.assertEqual(
            (bindings[0]["state"], bindings[0]["target"]), ("active", REGIONAL)
        )

    def test_an_active_binding_without_the_output_fails(self):
        acm = FakeAcm(
            [{"DomainName": HOST, "CertificateArn": ARN, "Status": "ISSUED"}],
            [described("ISSUED")],
        )
        binder = self.binder(acm)

        bindings = binder.finish(binder.plan([HOST]), {})

        self.assertEqual(bindings[0]["state"], "failed")
        self.assertIn("CustomDomainTarget", bindings[0]["detail"])

    def test_one_domain_per_stack(self):
        acm = FakeAcm([], [described("PENDING_VALIDATION", RECORD)])

        plan = self.binder(acm).plan([HOST, "www.boopixel.com"])

        self.assertEqual(
            [(b["hostname"], b["state"]) for b in plan.bindings],
            [(HOST, "pending"), ("www.boopixel.com", "failed")],
        )

    def test_a_template_without_the_domain_parameters_fails_without_acm(self):
        acm = FakeAcm([], [])

        plan = self.binder(acm, "Resources: {}\n").plan([HOST])

        self.assertEqual(plan.bindings[0]["state"], "failed")
        self.assertIn("overlay", plan.bindings[0]["detail"])
        self.assertEqual(acm.calls, [])

    def test_acm_refused_is_a_failed_binding(self):
        def refused(*args, **kwargs):
            raise DeployError("AccessDeniedException")

        self.enterContext(mock.patch.object(shell, "aws", refused))
        binder = DomainBinder(Spec(TEMPLATE), Certificates("us-east-1", Access(None)))

        plan = binder.plan([HOST])

        self.assertEqual(plan.bindings[0]["state"], "failed")
        self.assertIn("AccessDeniedException", plan.bindings[0]["detail"])


class DeployBindsDomainsTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(health, "get", lambda url: 200))
        self.tmp = self.enterContext(TemporaryDirectory())
        self.root = Path(self.tmp)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        (self.root / "template.yaml").write_text(TEMPLATE)
        self.calls: list[list[str]] = []
        self.files: list[dict] = []

    def run_shell(self, args, cwd=None, env=None):
        self.calls.append([Path(args[0]).name, *args[1:]])
        key = " ".join(args[1:3])

        for arg in args:
            if str(arg).startswith("file://"):
                self.files.append(json.loads(Path(arg[7:]).read_text()))

        if key == "cloudformation describe-stacks":
            return json.dumps(
                {
                    "Stacks": [
                        {
                            "StackStatus": "UPDATE_COMPLETE",
                            "Outputs": [
                                {"OutputKey": "ApiUrl", "OutputValue": "https://x"},
                                {
                                    "OutputKey": "CustomDomainTarget",
                                    "OutputValue": REGIONAL,
                                },
                            ],
                        }
                    ]
                }
            )

        if key == "acm list-certificates":
            return json.dumps(
                {
                    "CertificateSummaryList": [
                        {"DomainName": HOST, "CertificateArn": ARN, "Status": "ISSUED"}
                    ]
                }
            )

        if key == "acm describe-certificate":
            return json.dumps(described("ISSUED"))

        return "{}"

    def deploy(self, hostnames: tuple[str, ...] = ()):
        ctx = Context(repo_root=self.root, next_version="1.0.0", stage="dev")
        ctx.hostnames = hostnames

        with mock.patch.multiple(
            shell, run=self.run_shell, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            return LambdaTarget().deploy(ctx)

    def test_an_issued_hostname_reaches_sam_deploy_and_the_result(self):
        result = self.deploy(hostnames=(HOST,))

        self.assertTrue(result.ok)
        self.assertIn({"DomainName": HOST, "DomainCertificateArn": ARN}, self.files)
        self.assertEqual(result.domains[0]["target"], REGIONAL)

    def test_without_hostnames_acm_is_never_called(self):
        result = self.deploy()

        self.assertTrue(result.ok)
        self.assertEqual(getattr(result, "domains", []), [])
        self.assertNotIn("acm", [c[1] for c in self.calls if c[0] == "aws"])
