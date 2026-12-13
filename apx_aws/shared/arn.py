"""What an STS ARN says."""

from __future__ import annotations

import re


def role_of(arn: str) -> str | None:
    found = re.match(r"^arn:aws:sts::(\d+):assumed-role/([^/]+)/", arn)

    return f"arn:aws:iam::{found.group(1)}:role/{found.group(2)}" if found else None
