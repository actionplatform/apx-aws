"""After CloudFormation finishes, the function has to answer: a GET on its health route through the HTTP API, retried while Lambda cold-starts it."""

from __future__ import annotations

import time

import httpx

from apx_aws.shared.abc import Health

ATTEMPTS = 12
PAUSE = 5
TIMEOUT = 15


class HttpHealth(Health):
    def answers(self, url: str) -> str | None:
        last = "no answer"

        for attempt in range(ATTEMPTS):
            status = get(url)

            if 200 <= status < 300:
                return None

            last = f"answered {status}" if status else "no answer"

            if attempt < ATTEMPTS - 1:
                time.sleep(PAUSE)

        return f"{url} {last} after {ATTEMPTS * PAUSE}s"


def get(url: str) -> int:
    """The status of a GET on `url`; 0 when nothing answered."""
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client:
            return client.get(url).status_code
    except (httpx.HTTPError, OSError):
        return 0
