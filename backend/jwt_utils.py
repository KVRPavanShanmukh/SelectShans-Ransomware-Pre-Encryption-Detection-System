"""
JWT and Session Management for SelectShans
"""
import jwt
import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import request, jsonify, g, current_app


def get_jwt_secret():
    secret = os.getenv('JWT_SECRET')
    if not secret:
        raise RuntimeError("JWT_SECRET environment variable is required")
    return secret


JWT_ALGORITHM = 'HS256'
MAX_SESSION_SECONDS = 3600  # 60 minutes maximum session duration

# Optional revocation validator registered by app.py: fn(user_id, token_version, jti) -> bool (True if valid)
_session_validator = None


def register_session_validator(fn):
    global _session_validator
    _session_validator = fn


def get_token_expiry_timedelta():
    expires_in = os.getenv("JWT_EXPIRES_IN", "3600s").strip().lower()
    if expires_in.endswith('s'):
        seconds = int(expires_in[:-1])
    elif expires_in.endswith('m'):
        seconds = int(expires_in[:-1]) * 60
    elif expires_in.endswith('h'):
        seconds = int(expires_in[:-1]) * 3600
    elif expires_in.endswith('d'):
        seconds = int(expires_in[:-1]) * 86400
    else:
        seconds = int(expires_in) * 60
    return timedelta(seconds=min(seconds, MAX_SESSION_SECONDS))


def create_token(user_id, username, email=None, role='user', expiry_timedelta=None, token_version=1):
    """Create strictly-scoped access JWT (omits raw email PII from token payload)."""
    delta = expiry_timedelta if expiry_timedelta is not None else get_token_expiry_timedelta()
    payload = {
        'token_type': 'access',
        'user_id': user_id,
        'username': username,
        'role': role or 'user',
        'token_version': int(token_version or 1),
        'jti': secrets.token_hex(12),
        'iat': datetime.now(timezone.utc),
        'exp': datetime.now(timezone.utc) + delta
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm=JWT_ALGORITHM)


_DISALLOWED_TOKEN_TYPES = {'mandatory_password_reset', 'beta_access', 'action_otp', 'auth_challenge'}


def verify_token(token):
    """Verify JWT access token strictly rejecting specially-scoped non-session tokens."""
    try:
        payload = jwt.decode(token, get_jwt_secret(), algorithms=[JWT_ALGORITHM])
        tok_type = payload.get('token_type')
        if tok_type and tok_type != 'access':
            return None
        if payload.get('purpose') in _DISALLOWED_TOKEN_TYPES or payload.get('beta_access') or payload.get('action_type'):
            return None
        return payload
    except jwt.ExpiredSignatureError:
        return None
    except jwt.InvalidTokenError as e:
        print(f"InvalidTokenError: {e}")
        return None


def token_required(f):
    """Decorator to protect endpoints with token validation and session revocation checks."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        token = None
        if 'Authorization' in request.headers:
            auth_header = request.headers['Authorization']
            try:
                parts = auth_header.split(" ")
                token = parts[1] if len(parts) > 1 else parts[0]
            except IndexError:
                return jsonify({'error': 'Invalid token format'}), 401

        if not token or token in ('null', 'undefined', ''):
            return jsonify({'error': 'Token missing'}), 401

        payload = verify_token(token)
        if not payload:
            return jsonify({'error': 'Token invalid or expired'}), 401

        if _session_validator is not None and not current_app.config.get('TESTING'):
            if not _session_validator(payload.get('user_id'), payload.get('token_version'), payload.get('jti')):
                return jsonify({'error': 'Session revoked or expired. Please sign in again.'}), 401

        g.user = payload
        return f(*args, **kwargs)

    return decorated_function