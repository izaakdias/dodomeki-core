"""Envelope encryption for third-party integration credentials."""

from __future__ import annotations

import base64


def encrypt_integration_secret(secret: str, key_id: str | None, region_name: str) -> str | None:
    """Encrypt a connector credential with the existing application KMS key.

    Local development may omit a KMS key; in that mode callers can still use
    a one-time credential in test/sync requests, but the credential is never
    persisted as reversible plaintext.
    """

    if not key_id:
        return None
    try:
        import boto3
    except ImportError as exc:
        raise RuntimeError("boto3 is required to persist integration secrets") from exc
    response = boto3.client("kms", region_name=region_name).encrypt(
        KeyId=key_id,
        Plaintext=secret.encode("utf-8"),
        EncryptionContext={"purpose": "predictive-integration-secret"},
    )
    return base64.b64encode(response["CiphertextBlob"]).decode("ascii")


def decrypt_integration_secret(ciphertext: str | None, key_id: str | None, region_name: str) -> str | None:
    if not ciphertext:
        return None
    if not key_id:
        raise RuntimeError("EVENTS_KMS_KEY_ID must be configured to use a persisted integration secret")
    try:
        import boto3
    except ImportError as exc:
        raise RuntimeError("boto3 is required to resolve integration secrets") from exc
    response = boto3.client("kms", region_name=region_name).decrypt(
        CiphertextBlob=base64.b64decode(ciphertext),
        EncryptionContext={"purpose": "predictive-integration-secret"},
    )
    return response["Plaintext"].decode("utf-8")
