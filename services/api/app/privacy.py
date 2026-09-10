"""Small, explicit PII guard for the public ingestion contracts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

SENSITIVE_KEYS = {
    "address",
    "cpf",
    "email",
    "first_name",
    "full_name",
    "ip",
    "ip_address",
    "last_name",
    "phone",
    "phone_number",
    "rg",
    "ssn",
}

SENSITIVE_CONFIG_KEYS = {
    "access_key",
    "api_key",
    "apikey",
    "authorization",
    "bearer",
    "client_secret",
    "password",
    "private_key",
    "secret",
    "token",
}


def find_pii_key(value: Any, *, path: str = "payload") -> str | None:
    """Return the first known sensitive key path, or None."""

    if isinstance(value, Mapping):
        for key, child in value.items():
            key_text = str(key)
            if key_text.lower() in SENSITIVE_KEYS:
                return f"{path}.{key_text}"
            found = find_pii_key(child, path=f"{path}.{key_text}")
            if found:
                return found
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for index, child in enumerate(value):
            found = find_pii_key(child, path=f"{path}[{index}]")
            if found:
                return found
    return None


def validate_no_known_pii(value: Any) -> None:
    path = find_pii_key(value)
    if path:
        raise ValueError(f"PII field is not accepted in public payload: {path}")


def find_sensitive_config_key(value: Any, *, path: str = "config") -> str | None:
    """Return the first credential-like config path, or None."""

    if isinstance(value, Mapping):
        for key, child in value.items():
            key_text = str(key)
            if key_text.lower() in SENSITIVE_CONFIG_KEYS:
                return f"{path}.{key_text}"
            found = find_sensitive_config_key(child, path=f"{path}.{key_text}")
            if found:
                return found
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for index, child in enumerate(value):
            found = find_sensitive_config_key(child, path=f"{path}[{index}]")
            if found:
                return found
    return None


def redact_sensitive_config(value: Any) -> Any:
    """Return a JSON-compatible config with credential values redacted."""

    if isinstance(value, Mapping):
        return {
            str(key): "[redacted]"
            if str(key).lower() in SENSITIVE_CONFIG_KEYS
            else redact_sensitive_config(child)
            for key, child in value.items()
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [redact_sensitive_config(child) for child in value]
    return value
