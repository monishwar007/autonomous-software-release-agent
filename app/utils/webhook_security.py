import hashlib
import hmac
from typing import Optional

from app.config import settings


def verify_github_signature(
    payload_body: bytes,
    signature_header: Optional[str],
    secret: Optional[str] = None,
    allow_unsigned: Optional[bool] = None,
) -> bool:
    """Verify GitHub HMAC-SHA256 webhook signature (fails closed by default)."""
    effective_secret = settings.webhook_secret if secret is None else secret
    effective_unsigned = settings.allow_unsigned_webhooks if allow_unsigned is None else allow_unsigned

    if not effective_secret:
        return bool(effective_unsigned)

    if not signature_header or not signature_header.startswith("sha256="):
        return False

    expected = "sha256=" + hmac.new(
        effective_secret.encode("utf-8"),
        payload_body,
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(expected, signature_header)
