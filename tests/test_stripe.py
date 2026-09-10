import hashlib
import hmac

from services.cloud.stripe import verify_webhook_signature


def test_verify_webhook_signature_accepts_current_signature() -> None:
    payload = b'{"type":"invoice.payment_failed"}'
    timestamp = 1_800_000_000
    secret = "whsec_test"
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()

    assert verify_webhook_signature(
        payload,
        f"t={timestamp},v1={digest}",
        secret,
        now=timestamp,
    )


def test_verify_webhook_signature_rejects_wrong_or_stale_signature() -> None:
    payload = b"{}"
    timestamp = 1_800_000_000
    secret = "whsec_test"
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    header = f"t={timestamp},v1={digest}"

    assert not verify_webhook_signature(payload, header, "wrong", now=timestamp)
    assert not verify_webhook_signature(payload, header, secret, now=timestamp + 301)
