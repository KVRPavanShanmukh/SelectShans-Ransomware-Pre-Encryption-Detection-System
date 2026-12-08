"""
Shared Security, PII Redaction, Field Encryption, Token Scoping, and Rate Limiting Utilities
for SelectShans / SentinelStream SOC.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

import jwt
from cryptography.fernet import Fernet, InvalidToken

_EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$")
_HOST_CHARS_RE = re.compile(r"^[a-zA-Z0-9.\-:\[\]]+$")
_ENC_PREFIX = "enc:v1:"


def _get_pii_fernet() -> Fernet:
    """
    Returns an authenticated Fernet cipher (AES-128-CBC + HMAC-SHA256) keyed from PII_ENCRYPTION_KEY
    (or domain-separated HMAC derivation from DETECTOR_SECRET/JWT_SECRET when PII_ENCRYPTION_KEY is absent in isolated tests).
    """
    raw_key = (os.getenv("PII_ENCRYPTION_KEY") or "").strip()
    if raw_key:
        try:
            return Fernet(raw_key.encode("ascii"))
        except Exception:
            derived = base64.urlsafe_b64encode(hashlib.sha256(raw_key.encode("utf-8")).digest())
            return Fernet(derived)
    fallback_secret = os.getenv("DETECTOR_SECRET") or os.getenv("JWT_SECRET") or ""
    if not fallback_secret:
        raise RuntimeError("PII_ENCRYPTION_KEY environment variable is required.")
    digest = hmac.new(fallback_secret.encode("utf-8"), b"selectshans-pii-at-rest-v1", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def is_encrypted_pii(value) -> bool:
    return isinstance(value, str) and value.startswith(_ENC_PREFIX)


def encrypt_pii_value(value) -> str:
    """Encrypts sensitive PII with AEAD Fernet ciphertext prefixed by 'enc:v1:'."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return ""
    if s.startswith(_ENC_PREFIX):
        return s
    token = _get_pii_fernet().encrypt(s.encode("utf-8")).decode("ascii")
    return f"{_ENC_PREFIX}{token}"


def decrypt_pii_value(value) -> str:
    """Decrypts 'enc:v1:' ciphertext (intended strictly for DBA CLI or authorized in-memory backend dispatch)."""
    if value is None:
        return ""
    s = str(value).strip()
    if not s:
        return ""
    if not s.startswith(_ENC_PREFIX):
        return s
    raw_token = s[len(_ENC_PREFIX):]
    try:
        return _get_pii_fernet().decrypt(raw_token.encode("ascii")).decode("utf-8")
    except InvalidToken:
        raise ValueError("Failed to decrypt PII value: invalid key or corrupted ciphertext.")


def is_valid_email(value: str) -> bool:
    if not value or not isinstance(value, str):
        return False
    return bool(_EMAIL_RE.match(value.strip()))


def is_masked_value(value) -> bool:
    """Detects already-masked or [ENCRYPTED] placeholder values so saves never overwrite real encrypted data."""
    if value is None:
        return False
    s = str(value).strip()
    if not s:
        return False
    return "***" in s or "•" in s or s in ("[REDACTED]", "[ENCRYPTED]")


def mask_email(email: str) -> str:
    """Masks an email address (e.g. al***@gm***.com) so zero raw email PII is exposed."""
    if not email or not isinstance(email, str):
        return ""
    s = email.strip()
    if "@" not in s:
        return "***"
    local, domain = s.split("@", 1)
    masked_local = (local[:2] if len(local) >= 2 else local[:1]) + "***"
    if "." in domain:
        d_parts = domain.split(".")
        dom_head = d_parts[0]
        masked_dom = (dom_head[:2] if len(dom_head) >= 2 else dom_head[:1]) + "***"
        tld = d_parts[-1]
        return f"{masked_local}@{masked_dom}.{tld}"
    return f"{masked_local}@***"


def mask_dob(dob) -> str:
    """Redacts Date of Birth / DOB tokens cleanly."""
    if not dob or not str(dob).strip():
        return "••••••"
    return "••••••"


def mask_phone(phone) -> str:
    """Masks phone number preserving at most last 2 digits."""
    if not phone or not str(phone).strip():
        return ""
    s = str(phone).strip()
    if len(s) <= 4:
        return "•" * len(s)
    return "•" * (len(s) - 2) + s[-2:]


def mask_address(addr) -> str:
    """Redacts street/location PII."""
    if not addr or not str(addr).strip():
        return ""
    return "[REDACTED]"


def mask_name(full_name) -> str:
    """Masks full name initials (e.g. 'J*** D***')."""
    if not full_name or not str(full_name).strip():
        return ""
    parts = [p for p in str(full_name).strip().split() if p]
    return " ".join((p[0] + "***") for p in parts)


def mask_emails_in_text(text: str) -> str:
    """Replaces any raw email addresses embedded in freeform text/audit descriptions."""
    if not text or not isinstance(text, str):
        return text
    return re.sub(
        r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
        lambda m: mask_email(m.group(0)),
        text,
    )


def validate_agent_server_url(raw_url: str):
    """
    Validates the backend origin supplied to /api/agent.ps1?server=...
    Prevents PowerShell string breakout / command injection.
    Returns normalized URL string or None if invalid.
    """
    if not raw_url or not isinstance(raw_url, str):
        return None
    cleaned = raw_url.strip().rstrip("/")
    if len(cleaned) > 256:
        return None
    if any(ch in cleaned for ch in ['"', "'", "`", "$", ";", "|", "&", "\n", "\r", " ", "<", ">", "(", ")", "{", "}"]):
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        return None
    if not parsed.netloc or not _HOST_CHARS_RE.match(parsed.netloc):
        return None
    if parsed.path and not re.match(r"^[a-zA-Z0-9/_\-\.]*$", parsed.path):
        return None
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by (scope, key)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._buckets = defaultdict(deque)

    def allow(self, scope: str, key: str, limit: int, window_seconds: int) -> bool:
        now = time.monotonic()
        cutoff = now - window_seconds
        bucket_key = f"{scope}:{key}"
        with self._lock:
            dq = self._buckets[bucket_key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit:
                return False
            dq.append(now)
            # Periodic opportunistic cleanup if map grows large
            if len(self._buckets) > 5000:
                stale = [k for k, v in self._buckets.items() if not v or v[-1] < cutoff]
                for k in stale[:1000]:
                    del self._buckets[k]
            return True


rate_limiter = SlidingWindowRateLimiter()


def create_challenge_token(user_id: int, challenge_type: str, secret: str, expiry_seconds: int = 600) -> str:
    """
    Creates an opaque HMAC-signed challenge reference containing only user_id + nonce
    (never plaintext email/PII even base64-encoded).
    """
    now = int(time.time())
    return jwt.encode(
        {
            "token_type": "auth_challenge",
            "challenge_type": challenge_type,
            "uid": int(user_id),
            "nonce": hashlib.sha256(f"{user_id}:{now}".encode()).hexdigest()[:16],
            "iat": now,
            "exp": now + expiry_seconds,
        },
        secret,
        algorithm="HS256",
    )


def decode_challenge_uid(candidate: str, challenge_type: str, secret: str):
    """
    If candidate is an opaque auth_challenge JWT, validates signature/type/expiry and returns uid: int.
    Returns (is_token: bool, uid: int | None, raw_fallback: str).
    If tampered/invalid JWT, returns (True, None, "").
    """
    val = (candidate or "").strip()
    if not val:
        return False, None, ""
    if val.count(".") == 2:
        try:
            decoded = jwt.decode(val, secret, algorithms=["HS256"])
            if decoded.get("token_type") != "auth_challenge":
                return True, None, ""
            if decoded.get("challenge_type") != challenge_type:
                return True, None, ""
            uid = decoded.get("uid")
            return True, int(uid) if uid is not None else None, ""
        except Exception:
            return True, None, ""
    return False, None, val.lower()


def verify_scoped_action_token(token: str, expected_action_type: str, expected_user_id: int, secret: str) -> bool:
    """Validates X-Action-Token JWT minted by /api/otp/action/verify."""
    if not token or not expected_action_type:
        return False
    try:
        decoded = jwt.decode(token, secret, algorithms=["HS256"])
        if decoded.get("token_type") != "action_otp":
            return False
        if decoded.get("action_type") != expected_action_type:
            return False
        if int(decoded.get("user_id") or -1) != int(expected_user_id):
            return False
        return True
    except Exception:
        return False
