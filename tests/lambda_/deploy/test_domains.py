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


VALIDATION = {
    "name": RECORD["Name"],
    "type": RECORD["Type"],
    "value": RECORD["Value"],
}
MANAGED = [{"Key": "action-platform:managed-by", "Value": "action-platform"}]
OLD = "arn:aws:acm:us-east-1:111:certificate/old"
BOUND = {"DomainName": HOST, "DomainCertificateArn": OLD}


class FakeAcm:
    def __init__(
        self,
        listed: list[dict],
        described: list[dict],
        tags: list[dict] | None = None,
    ) -> None:
        self.listed = listed
        self.described = list(described)
        self.tags = tags or []
        self.denied = False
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

        if args[1] == "list-tags-for-certificate":
            return {"Tags": self.tags}

        if args[1] == "delete-certificate":
            return {}

        if args[1] == "add-tags-to-certificate":
            if self.denied:
                raise DeployError("AccessDeniedException")

            return {}

        raise AssertionError(args)

    def verbs(self) -> list[str]:
        return [c[1] for c in self.calls]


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


LABELS = {
    "Name": "help-api-dev",
    "action-platform:managed-by": "action-platform",
    "action-platform:organization": "boopixel",
    "action-platform:app": "help-api",
    "action-platform:release": "1.2.0",
}


def tagged(call: tuple[str, ...]) -> dict[str, str]:
    found = json.loads(call[call.index("--tags") + 1])

    return {row["Key"]: row["Value"] for row in found}


class CertificateLabelsTest(unittest.TestCase):
    def certificates(self, acm: FakeAcm) -> Certificates:
        self.enterContext(mock.patch.object(shell, "aws", acm))

        return Certificates(
            "us-east-1", Access(None), sleep=lambda _: None, tags=LABELS
        )

    def test_a_new_certificate_carries_every_label(self):
        acm = FakeAcm([], [described("PENDING_VALIDATION", RECORD)])

        self.certificates(acm).ensure(HOST)

        request = next(c for c in acm.calls if c[1] == "request-certificate")
        self.assertEqual(tagged(request), LABELS)

    def test_a_platform_certificate_without_the_labels_gets_them(self):
        acm = FakeAcm(
            [{"DomainName": HOST, "CertificateArn": ARN, "Status": "ISSUED"}],
            [described("ISSUED")],
            MANAGED,
        )

        self.certificates(acm).ensure(HOST)

        added = next(c for c in acm.calls if c[1] == "add-tags-to-certificate")
        self.assertIn(ARN, added)
        self.assertEqual(tagged(added), LABELS)

    def test_a_certificate_already_labelled_is_left_alone(self):
        tags = [{"Key": k, "Value": v} for k, v in LABELS.items()]
        acm = FakeAcm(
            [{"DomainName": HOST, "CertificateArn": ARN, "Status": "ISSUED"}],
            [described("ISSUED")],
            tags,
        )

        self.certificates(acm).ensure(HOST)

        self.assertNotIn("add-tags-to-certificate", acm.verbs())

    def test_a_certificate_the_platform_did_not_request_is_never_tagged(self):
        acm = FakeAcm(
            [{"DomainName": HOST, "CertificateArn": ARN, "Status": "ISSUED"}],
            [described("ISSUED")],
        )

        self.certificates(acm).ensure(HOST)

        self.assertNotIn("add-tags-to-certificate", acm.verbs())

    def test_a_denied_tag_call_never_fails_the_binding(self):
        acm = FakeAcm(
            [{"DomainName": HOST, "CertificateArn": ARN, "Status": "ISSUED"}],
            [described("ISSUED")],
            MANAGED,
        )
        acm.denied = True

        certificate = self.certificates(acm).ensure(HOST)

        self.assertEqual(certificate.status, "ISSUED")


class DomainReleaseTest(unittest.TestCase):
    def binder(self, acm: FakeAcm) -> DomainBinder:
        self.enterContext(mock.patch.object(shell, "aws", acm))

        return DomainBinder(
            Spec(TEMPLATE),
            Certificates("us-east-1", Access(None), sleep=lambda _: None),
        )

    def test_a_hostname_no_longer_handed_leaves_the_stack_and_its_certificate_goes(
        self,
    ):
        acm = FakeAcm([], [{"Certificate": {"InUseBy": []}}], MANAGED)
        binder = self.binder(acm)

        plan = binder.plan((), BOUND)
        binder.released(plan)

        self.assertEqual(
            plan.parameters, {"DomainName": "", "DomainCertificateArn": ""}
        )
        self.assertEqual(plan.released, OLD)
        self.assertIn(
            ("acm", "delete-certificate", "--certificate-arn", OLD), acm.calls
        )

    def test_a_certificate_the_platform_did_not_request_is_never_touched(self):
        acm = FakeAcm([], [], [{"Key": "owner", "Value": "team"}])
        binder = self.binder(acm)

        plan = binder.plan((), BOUND)
        binder.released(plan)

        self.assertEqual((plan.parameters, plan.released), ({}, ""))
        self.assertNotIn("delete-certificate", acm.verbs())

    def test_a_certificate_still_in_use_is_kept(self):
        acm = FakeAcm([], [{"Certificate": {"InUseBy": ["arn:apigw"]}}], MANAGED)
        binder = self.binder(acm)

        plan = binder.plan((), BOUND)
        binder.released(plan)

        self.assertEqual(acm.verbs().count("describe-certificate"), 5)
        self.assertNotIn("delete-certificate", acm.verbs())

    def test_the_hostname_still_handed_keeps_its_certificate(self):
        acm = FakeAcm(
            [{"DomainName": HOST, "CertificateArn": OLD, "Status": "ISSUED"}],
            [described("ISSUED")],
            MANAGED,
        )
        binder = self.binder(acm)

        plan = binder.plan([HOST], BOUND)
        binder.released(plan)

        self.assertEqual(plan.released, "")
        self.assertEqual(acm.verbs().count("list-tags-for-certificate"), 1)
        self.assertNotIn("delete-certificate", acm.verbs())

    def test_another_hostname_bound_releases_the_old_certificate(self):
        acm = FakeAcm(
            [
                {
                    "DomainName": "www.boopixel.com",
                    "CertificateArn": ARN,
                    "Status": "ISSUED",
                }
            ],
            [described("ISSUED"), {"Certificate": {"InUseBy": []}}],
            MANAGED,
        )
        binder = self.binder(acm)

        plan = binder.plan(["www.boopixel.com"], BOUND)
        binder.released(plan)

        self.assertEqual(plan.parameters["DomainCertificateArn"], ARN)
        self.assertIn(
            ("acm", "delete-certificate", "--certificate-arn", OLD), acm.calls
        )

    def test_a_failed_deletion_never_fails(self):
        acm = FakeAcm([], [{"Certificate": {"InUseBy": []}}], MANAGED)

        def refused(*args, **kwargs):
            if args[1] == "delete-certificate":
                raise DeployError("ResourceInUseException")

            return acm(*args, **kwargs)

        self.enterContext(mock.patch.object(shell, "aws", refused))
        binder = DomainBinder(
            Spec(TEMPLATE),
            Certificates("us-east-1", Access(None), sleep=lambda _: None),
        )

        plan = binder.plan((), BOUND)
        binder.released(plan)

        self.assertEqual(plan.released, OLD)


class DeployBindsDomainsTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(health, "get", lambda url: 200))
        self.tmp = self.enterContext(TemporaryDirectory())
        self.root = Path(self.tmp)
        (self.root / "samconfig.toml").write_text(SAMCONFIG)
        (self.root / "template.yaml").write_text(TEMPLATE)
        self.calls: list[list[str]] = []
        self.files: list[dict] = []
        self.parameters: list[dict] = []
        self.tags: list[dict] = []
        self.status = "ISSUED"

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
                            "Parameters": self.parameters,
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
                        {
                            "DomainName": HOST,
                            "CertificateArn": ARN,
                            "Status": self.status,
                        }
                    ]
                }
            )

        if key == "acm describe-certificate":
            return json.dumps(described(self.status, RECORD))

        if key == "acm list-tags-for-certificate":
            return json.dumps({"Tags": self.tags})

        return "{}"

    def deploy(self, hostnames: tuple[str, ...] = (), bind_only: bool = False):
        ctx = Context(repo_root=self.root, next_version="1.0.0", stage="dev")
        ctx.hostnames = hostnames
        ctx.bind_only = bind_only

        with mock.patch.multiple(
            shell, run=self.run_shell, require=lambda tool, hint: [f"/usr/bin/{tool}"]
        ):
            return LambdaTarget().deploy(ctx)

    def test_an_issued_hostname_reaches_sam_deploy_and_the_result(self):
        result = self.deploy(hostnames=(HOST,))

        self.assertTrue(result.ok)
        self.assertIn({"DomainName": HOST, "DomainCertificateArn": ARN}, self.files)
        self.assertEqual(result.domains[0]["target"], REGIONAL)

    def sam(self) -> list[str]:
        return [c[1] for c in self.calls if c[0] == "sam"]

    def test_a_bind_only_deploy_of_a_pending_certificate_ships_nothing(self):
        self.status = "PENDING_VALIDATION"

        result = self.deploy(hostnames=(HOST,), bind_only=True)

        self.assertTrue(result.ok)
        self.assertEqual(result.url, "https://x")
        self.assertEqual(result.domains[0]["state"], "pending")
        self.assertEqual(result.domains[0]["validation"], [VALIDATION])
        self.assertEqual(self.sam(), [])

    def test_a_bind_only_deploy_of_an_issued_certificate_deploys(self):
        result = self.deploy(hostnames=(HOST,), bind_only=True)

        self.assertTrue(result.ok)
        self.assertIn("deploy", self.sam())
        self.assertEqual(result.domains[0]["target"], REGIONAL)

    def test_a_bind_only_deploy_that_releases_a_hostname_deploys(self):
        self.status = "PENDING_VALIDATION"
        self.parameters = [
            {"ParameterKey": "DomainName", "ParameterValue": "old.example.com"},
            {"ParameterKey": "DomainCertificateArn", "ParameterValue": OLD},
        ]
        self.tags = MANAGED

        self.deploy(hostnames=(HOST,), bind_only=True)

        self.assertIn("deploy", self.sam())

    def test_a_deploy_of_a_pending_certificate_still_ships(self):
        self.status = "PENDING_VALIDATION"

        result = self.deploy(hostnames=(HOST,))

        self.assertTrue(result.ok)
        self.assertIn("deploy", self.sam())
        self.assertEqual(result.domains[0]["state"], "pending")

    def test_without_hostnames_acm_is_never_called(self):
        result = self.deploy()

        self.assertTrue(result.ok)
        self.assertEqual(getattr(result, "domains", []), [])
        self.assertNotIn("acm", [c[1] for c in self.calls if c[0] == "aws"])

    def test_a_removed_hostname_is_unbound_and_its_certificate_deleted(self):
        self.parameters = [
            {"ParameterKey": "DomainName", "ParameterValue": HOST},
            {"ParameterKey": "DomainCertificateArn", "ParameterValue": OLD},
        ]
        self.tags = MANAGED

        result = self.deploy()

        self.assertTrue(result.ok)
        self.assertIn({"DomainName": "", "DomainCertificateArn": ""}, self.files)
        self.assertIn(
            ["aws", "acm", "delete-certificate", "--certificate-arn", OLD],
            [c[: len(c) - 4] if "--output" in c else c for c in self.calls],
        )
