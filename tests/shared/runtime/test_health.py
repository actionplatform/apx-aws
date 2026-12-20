import unittest
from unittest import mock

import httpx

from apx_aws.shared.runtime import health


def plug(handler):
    real = httpx.Client

    def build(*args, **kwargs):
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    return mock.patch.object(httpx, "Client", build)


class HealthGetTest(unittest.TestCase):
    def test_the_status_of_the_answer_is_returned(self):
        with plug(lambda request: httpx.Response(204)):
            self.assertEqual(health.get("https://api.test/up"), 204)

        with plug(lambda request: httpx.Response(503)):
            self.assertEqual(health.get("https://api.test/up"), 503)

    def test_a_redirect_is_followed(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/up":
                return httpx.Response(302, headers={"location": "/ok"})

            return httpx.Response(200)

        with plug(handler):
            self.assertEqual(health.get("https://api.test/up"), 200)

    def test_nothing_answering_is_zero(self):
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        def stall(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=request)

        for handler in (refuse, stall):
            with plug(handler):
                self.assertEqual(health.get("https://api.test/up"), 0)


if __name__ == "__main__":
    unittest.main()
