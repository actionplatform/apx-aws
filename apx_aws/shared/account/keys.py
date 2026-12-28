"""STS reads the platform's keys from its public address on every exchange: an answer that says it could not is temporary, so it is asked again before it counts."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

from action_platform.runtime.logging import emit

T = TypeVar("T")

PAUSES = (1.0, 3.0, 6.0)
UNREAD = ("Couldn't retrieve verification key", "IDPCommunicationError")
TEMPORARY = "AWS could not read the platform's signing keys, which is usually temporary"
CHECK_AGAIN = (
    "check again in a minute: the AWS account is connected. If it keeps failing, "
    "make sure <platform address>/.well-known/jwks.json answers from the internet"
)


def unread(text: str) -> bool:
    """Whether STS refused a token because it could not read the keys, not because of the token or the role."""
    return any(sign in text for sign in UNREAD)


def patiently(ask: Callable[[], T]) -> T:
    """What `ask` answers, asked again after each of `PAUSES` while STS cannot read the keys; any other failure stops at once."""
    for pause in PAUSES:
        try:
            return ask()
        except Exception as e:
            if not unread(str(e)):
                raise

            emit(f"{TEMPORARY}: asking again in {pause:g}s")
            time.sleep(pause)

    return ask()


def fix_for(text: str, otherwise: str) -> str:
    """How to fix a failed exchange: `otherwise` unless STS could not read the keys."""
    return CHECK_AGAIN if unread(text) else otherwise


def explained(text: str) -> str:
    return f"{TEMPORARY}: {text}" if unread(text) else text


__all__ = ["explained", "fix_for", "patiently", "unread"]
