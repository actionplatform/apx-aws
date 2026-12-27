"""AWS errors turned into `SecretBackendError` without the value."""

from __future__ import annotations

from action_platform.core.secrets import SecretBackendError


def code_of(error: Exception) -> str:
    response = getattr(error, "response", None) or {}

    return str((response.get("Error") or {}).get("Code") or "")


def failure(action: str, name: str, error: Exception) -> SecretBackendError:
    code = code_of(error) or type(error).__name__
    message = (
        (getattr(error, "response", None) or {}).get("Error", {}).get("Message", "")
    )

    return SecretBackendError(f"{action} {name}: {code} {message}".strip())
