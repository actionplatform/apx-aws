import unittest
from unittest import mock

import httpx
from action_platform.core.exception import DeployError

from apx_aws.amplify.deploy import jobs


def plug(handler):
    real = httpx.Client

    def build(*args, **kwargs):
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    return mock.patch.object(httpx, "Client", build)


class UploadTest(unittest.TestCase):
    def test_the_zip_is_put_with_its_content_type(self):
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)

            return httpx.Response(200)

        with plug(handler):
            jobs.upload("https://s3.test/zip?sig=1", b"PK")

        self.assertEqual(seen[0].method, "PUT")
        self.assertEqual(seen[0].content, b"PK")
        self.assertEqual(seen[0].headers["content-type"], "application/zip")
        self.assertEqual(str(seen[0].url), "https://s3.test/zip?sig=1")

    def test_a_refusal_raises_a_deploy_error(self):
        with plug(lambda request: httpx.Response(403)):
            with self.assertRaisesRegex(DeployError, "upload failed.*403"):
                jobs.upload("https://s3.test/zip", b"PK")

    def test_an_unreachable_host_raises_a_deploy_error(self):
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        with plug(refuse), self.assertRaisesRegex(DeployError, "upload failed"):
            jobs.upload("https://s3.test/zip", b"PK")


if __name__ == "__main__":
    unittest.main()
