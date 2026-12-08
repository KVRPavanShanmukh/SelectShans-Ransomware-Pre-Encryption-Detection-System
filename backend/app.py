import os
import subprocess
import sys
import hmac
import hashlib
import base64
import secrets
import smtplib
import json
import math
import io
import zipfile
import random
import jwt
import threading
import time
import html
import urllib.request
import urllib.error


from pathlib import Path
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders

from dotenv import load_dotenv
_env_path = Path(__file__).resolve().parent / ".env"
if _env_path.exists():
    load_dotenv(dotenv_path=_env_path)
load_dotenv()

APP_ENV = os.getenv("APP_ENV", "production")
ALLOW_INSECURE_DEV_OTP = os.getenv("ALLOW_INSECURE_DEV_OTP_RESPONSE", "").lower() == "true"

# Strict environment variable enforcement — no hardcoded fallback secrets allowed
REQUIRED_ENV_VARS = ["JWT_SECRET", "DETECTOR_SECRET"]
for var in REQUIRED_ENV_VARS:
    if not os.getenv(var):
        raise RuntimeError(f"Missing required environment variable: {var}. Configure it in your environment or .env file.")

JWT_SECRET = os.environ["JWT_SECRET"]
DETECTOR_SECRET = os.environ["DETECTOR_SECRET"]
DATABASE_URL = os.environ.get("DATABASE_URL")

from apscheduler.schedulers.background import BackgroundScheduler

from flask import Flask, request, jsonify, send_file, after_this_request, g, current_app
from flask_cors import CORS
import psycopg2
from psycopg2 import pool as pg_pool
from psycopg2.extras import RealDictCursor
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix

from admin_routes import register_admin_routes
from jwt_utils import create_token, verify_token, token_required, register_session_validator
from security_utils import (
    is_valid_email,
    mask_email,
    mask_dob,
    mask_emails_in_text,
    encrypt_pii_value,
    is_encrypted_pii,
    validate_agent_server_url,
    rate_limiter,
    create_challenge_token,
    decode_challenge_uid,
    verify_scoped_action_token,
)
# PDF + Graph
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import inch
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


# =====================================================
# INITIAL SETUP
# =====================================================

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173")
allowed_origins = list(set(filter(None, [
    frontend_url,
    "http://localhost:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:5174"
])))
CORS(app, resources={r"/*": {"origins": "*" if os.getenv("APP_ENV", APP_ENV).lower() != "production" else allowed_origins}})

print("Starting SelectShans Backend...")


def _allow_dev_otp_response():
    return ALLOW_INSECURE_DEV_OTP and os.getenv("APP_ENV", APP_ENV).lower() != "production"


@app.after_request
def apply_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    if request.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store, no-cache, must-revalidate, private")
        response.headers.setdefault("Pragma", "no-cache")
    return response


@app.errorhandler(Exception)
def handle_exception(e):
    import traceback
    print("Unhandled Exception:", traceback.format_exc())
    if os.getenv("APP_ENV", APP_ENV).lower() != "production":
        return jsonify({"error": str(e)}), 500
    return jsonify({"error": "An internal server error occurred."}), 500

@app.route('/api/health', methods=['GET'])
def health_check():
    return jsonify({"status": "ok"}), 200

# =====================================================
# DATABASE CONFIG & AUTO-CREATION
# =====================================================

is_vercel = os.getenv("VERCEL") == "1"

class PooledConnectionWrapper:
    """
    Wraps a psycopg2 connection checked out from ThreadedConnectionPool.
    - Delegates .cursor() to return a cursor with RealDictCursor by default,
      ignoring MySQL-specific kwargs like dictionary=True or buffered=True.
    - Delegates .close() to put the connection back into the pool.
    - Ensures connection is rolled back if closed during an active transaction or error.
    - Forwards other attributes/methods to the underlying psycopg2 connection.
    """
    def __init__(self, conn, pool):
        self._conn = conn
        self._pool = pool
        self._closed = False

    def cursor(self, *args, **kwargs):
        # Strip MySQL-specific arguments (dictionary=True, buffered=True)
        kwargs.pop("dictionary", None)
        kwargs.pop("buffered", None)
        if "cursor_factory" not in kwargs:
            kwargs["cursor_factory"] = RealDictCursor
        return self._conn.cursor(*args, **kwargs)

    def close(self):
        if not self._closed and self._conn and self._pool:
            try:
                # If transaction in progress or in error, rollback before returning to pool
                if self._conn.status != psycopg2.extensions.STATUS_READY:
                    self._conn.rollback()
            except Exception:
                pass
            try:
                self._pool.putconn(self._conn)
            except Exception:
                pass
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type:
            try:
                self._conn.rollback()
            except Exception:
                pass
        self.close()

    def __getattr__(self, name):
        return getattr(self._conn, name)


class ResilientPostgresPool:
    def __init__(self, dsn=None, sslmode="require", is_vercel_env=False):
        self.dsn = dsn
        self.sslmode = sslmode
        self.is_vercel = is_vercel_env
        self._pool = None
        self._last_error = None
        self._init_pool()

    def _get_candidate_dsns(self):
        if not self.dsn:
            return []
        candidates = [self.dsn]
        try:
            from urllib.parse import urlparse, urlunparse
            parsed = urlparse(self.dsn)
            hostname = parsed.hostname or ""
            # If Supabase pooler on 5432, also try port 6543 (transaction mode pooler)
            if "pooler.supabase.com" in hostname and parsed.port == 5432:
                p6543 = parsed._replace(netloc=parsed.netloc.replace(":5432", ":6543"))
                candidates.append(urlunparse(p6543))

            # Also try direct connection db.<project-ref>.supabase.co:5432
            if "pooler.supabase.com" in hostname and parsed.username and "." in parsed.username:
                user_parts = parsed.username.split(".", 1)
                if user_parts[0] == "postgres" and len(user_parts) > 1:
                    project_ref = user_parts[1]
                    pwd_part = f":{parsed.password}" if parsed.password else ""
                    direct_netloc = f"postgres{pwd_part}@db.{project_ref}.supabase.co:5432"
                    direct_url = parsed._replace(netloc=direct_netloc)
                    candidates.append(urlunparse(direct_url))
        except Exception:
            pass
        return candidates

    def _init_pool(self):
        if not self.dsn:
            print("[WARN] PostgreSQL connection pool deferred (DATABASE_URL not set in environment)")
            self._pool = None
            self._last_error = "DATABASE_URL is not set in environment or .env"
            return

        candidates = self._get_candidate_dsns()
        last_exc = None

        for candidate in candidates:
            try:
                pool_kwargs = {
                    "minconn": 1,
                    "maxconn": 1 if self.is_vercel else 5,
                    "dsn": candidate
                }
                if "sslmode=" not in candidate:
                    pool_kwargs["sslmode"] = self.sslmode

                new_pool = pg_pool.ThreadedConnectionPool(**pool_kwargs)
                # Verify pool connectivity
                test_conn = new_pool.getconn()
                new_pool.putconn(test_conn)
                self._pool = new_pool
                self._last_error = None
                print("Supabase PostgreSQL pool ready.")
                return
            except Exception as e:
                last_exc = e

        self._pool = None
        self._last_error = str(last_exc)
        print(f"[WARN] PostgreSQL connection pool deferred (PostgreSQL offline or unreachable: {last_exc})")

    def get_connection(self):
        if self._pool is None and self.dsn:
            self._init_pool()
        if self._pool is None:
            err_detail = f": {self._last_error}" if self._last_error else ""
            raise RuntimeError(
                f"Database connection unavailable{err_detail}. "
                "If using Supabase, please verify that your project is not PAUSED in the Supabase Dashboard "
                "(free projects pause after 7 days of inactivity), and ensure your network can reach Supabase."
            )
        raw_conn = self._pool.getconn()
        return PooledConnectionWrapper(raw_conn, self._pool)

    def closeall(self):
        if self._pool:
            self._pool.closeall()


pool = ResilientPostgresPool(
    dsn=os.environ.get("DATABASE_URL"),
    sslmode=os.getenv("DB_SSLMODE", "require"),
    is_vercel_env=is_vercel
)

def init_db(db_pool):
    print("Initializing database schema...")
    schema_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")
    if not os.path.exists(schema_path):
        print("schema.sql not found at:", schema_path)
        return
        
    try:
        conn = db_pool.get_connection()
    except Exception as conn_err:
        print(f"[WARN] PostgreSQL not reachable for schema initialization at boot: {conn_err}")
        return

    try:
        with open(schema_path, "r", encoding="utf-8") as f:
            schema_sql = f.read()
            
        statements = []
        current_stmt = []
        for line in schema_sql.splitlines():
            line_str = line.strip()
            if line_str.startswith("--") or line_str.startswith("#") or not line_str:
                continue
            current_stmt.append(line)
            if line_str.endswith(";"):
                statements.append(" ".join(current_stmt))
                current_stmt = []
                
        # Schema migration ALTER statements to guarantee missing columns are added safely
        alter_statements = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS role VARCHAR(20) DEFAULT 'user';",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS dob TEXT;",
            "ALTER TABLE users ALTER COLUMN dob DROP DEFAULT;",
            "ALTER TABLE users ALTER COLUMN dob TYPE TEXT;",
            "ALTER TABLE users ALTER COLUMN sec_q TYPE TEXT;",
            "UPDATE users SET dob = NULL WHERE dob = '300706';",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS shikikan_access BOOLEAN DEFAULT FALSE;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS shikikan_requested BOOLEAN DEFAULT FALSE;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_online BOOLEAN DEFAULT FALSE;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_active TIMESTAMP;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS agent_enabled BOOLEAN DEFAULT TRUE;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS monitored_folder VARCHAR(500);",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS folder_snapshot JSONB;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS lockdown_active BOOLEAN DEFAULT FALSE;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS token_version INT DEFAULT 1;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS detector_token_version INT DEFAULT 1;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP;",
            "UPDATE users SET password_changed_at = COALESCE(created_at, CURRENT_TIMESTAMP) WHERE password_changed_at IS NULL;",
            "ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS address TEXT;",
            "ALTER TABLE user_profiles ALTER COLUMN phone TYPE TEXT;",
            "ALTER TABLE user_profiles ALTER COLUMN organization TYPE TEXT;",
            "ALTER TABLE user_profiles ALTER COLUMN address TYPE TEXT;",
            "ALTER TABLE user_profiles ALTER COLUMN notification_email TYPE TEXT;",
            "ALTER TABLE user_profiles ALTER COLUMN profile_data TYPE TEXT USING profile_data::text;",
            "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS user_id INT REFERENCES users(id) ON DELETE CASCADE;",
            "ALTER TABLE detector_activities ADD COLUMN IF NOT EXISTS directory VARCHAR(500);",
            "ALTER TABLE detector_activities ADD COLUMN IF NOT EXISTS target_file VARCHAR(255);",
            "ALTER TABLE detector_activities ADD COLUMN IF NOT EXISTS severity VARCHAR(20) DEFAULT 'MEDIUM';",
            "ALTER TABLE detector_activities ADD COLUMN IF NOT EXISTS event_count INT DEFAULT 1;",
            "ALTER TABLE detector_activities ADD COLUMN IF NOT EXISTS details TEXT;",
            "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS action_taken VARCHAR(255) DEFAULT 'Marked & Logged';",
            """
            CREATE TABLE IF NOT EXISTS pending_auth_challenges (
                id SERIAL PRIMARY KEY,
                identifier VARCHAR(255) NOT NULL,
                challenge_type VARCHAR(32) NOT NULL,
                otp_hash VARCHAR(128) NOT NULL,
                psk_hash VARCHAR(128) NOT NULL,
                attempts INT NOT NULL DEFAULT 0,
                expires_at TIMESTAMPTZ NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_pending_auth_ident_type ON pending_auth_challenges (identifier, challenge_type);",
            "CREATE INDEX IF NOT EXISTS idx_pending_auth_expires_at ON pending_auth_challenges (expires_at);"
        ]
        
        cursor = conn.cursor()
        for stmt in statements:
            if stmt.strip():
                try:
                    cursor.execute(stmt)
                except Exception:
                    pass
                    
        for stmt in alter_statements:
            try:
                cursor.execute(stmt)
                conn.commit()
            except Exception:
                try: conn.rollback()
                except Exception: pass

        # Seed default admin on fresh databases only if password is provided in environment
        try:
            default_admin_pw = (os.getenv("DEFAULT_ADMIN_PASSWORD") or "").strip()
            configured_admin_email = (
                os.getenv("ADMIN_ALERT_EMAIL")
                or (os.getenv("MAIL_USER") if _has_real_smtp_config() else None)
                or "admin@selectshans.local"
            ).strip().lower()
            cursor.execute("SELECT id, email FROM users WHERE username = 'admin'")
            existing_admin = cursor.fetchone()
            if not existing_admin and default_admin_pw:
                cursor.execute(
                    """
                    INSERT INTO users (username, password_hash, email, role, shikikan_access, password_changed_at)
                    VALUES (%s, %s, %s, 'admin', TRUE, CURRENT_TIMESTAMP)
                    ON CONFLICT (username) DO NOTHING
                    """,
                    ("admin", generate_password_hash(default_admin_pw), configured_admin_email)
                )
            elif existing_admin and existing_admin.get("email") == "admin@selectshans.local" and configured_admin_email != "admin@selectshans.local":
                cursor.execute(
                    "UPDATE users SET email = %s WHERE id = %s",
                    (configured_admin_email, existing_admin["id"])
                )
            if os.getenv("SEED_DEMO_USER", "").lower() == "true" and os.getenv("DEFAULT_DEMO_PASSWORD"):
                cursor.execute("SELECT id FROM users WHERE username = 'demo'")
                if not cursor.fetchone():
                    cursor.execute(
                        """
                        INSERT INTO users (username, password_hash, email, role, shikikan_access, password_changed_at)
                        VALUES (%s, %s, %s, 'user', FALSE, CURRENT_TIMESTAMP)
                        ON CONFLICT (username) DO NOTHING
                        """,
                        ("demo", generate_password_hash(os.environ["DEFAULT_DEMO_PASSWORD"]), "demo@selectshans.local")
                    )
            conn.commit()
        except Exception as seed_err:
            try: conn.rollback()
            except Exception: pass
            print(f"[WARN] Default user seeding skipped: {seed_err}")

        # Encrypt any legacy plaintext PII columns at rest (dob, sec_q, phone, organization, address, notification_email, profile_data)
        try:
            cursor.execute("SELECT id, dob, sec_q FROM users")
            for u_row in (cursor.fetchall() or []):
                new_dob = encrypt_pii_value(u_row["dob"]) if u_row.get("dob") and not is_encrypted_pii(u_row["dob"]) else None
                new_sec_q = encrypt_pii_value(u_row["sec_q"]) if u_row.get("sec_q") and not is_encrypted_pii(u_row["sec_q"]) else None
                if new_dob is not None or new_sec_q is not None:
                    cursor.execute(
                        "UPDATE users SET dob = COALESCE(%s, dob), sec_q = COALESCE(%s, sec_q) WHERE id = %s",
                        (new_dob, new_sec_q, u_row["id"]),
                    )
            cursor.execute("SELECT id, phone, organization, address, notification_email, profile_data FROM user_profiles")
            for p_row in (cursor.fetchall() or []):
                updates = {}
                for col in ("phone", "organization", "address", "notification_email", "profile_data"):
                    val = p_row.get(col)
                    if val and not is_encrypted_pii(str(val)):
                        updates[col] = encrypt_pii_value(str(val))
                if updates:
                    set_clause = ", ".join(f"{k} = %s" for k in updates.keys())
                    cursor.execute(
                        f"UPDATE user_profiles SET {set_clause} WHERE id = %s",
                        tuple(updates.values()) + (p_row["id"],),
                    )
            conn.commit()
        except Exception as enc_err:
            try: conn.rollback()
            except Exception: pass
            print(f"[WARN] PII at-rest encryption migration note: {enc_err}")

        cursor.close()
        conn.close()
        print("Database schema successfully initialized.")
        prune_stale_telemetry_records(db_pool)
    except Exception as e:
        print("Failed to initialize database schema:", e)

# Storage & Retention Management
def prune_stale_telemetry_records(db_pool):
    """
    Prunes records older than 30 days from high-volume telemetry tables
    to conserve PostgreSQL database storage on free-tier instances.
    """
    try:
        conn = db_pool.get_connection()
    except Exception as e:
        print(f"[STORAGE] Stale telemetry retention pruning skipped (database unreachable): {e}")
        return 0

    deleted_counts = {}
    try:
        cursor = conn.cursor()
        for table, col in [
            ("detector_logs", "created_at"),
            ("detector_activities", "created_at"),
            ("system_health_snapshots", "timestamp")
        ]:
            try:
                cursor.execute(f"DELETE FROM {table} WHERE {col} < CURRENT_TIMESTAMP - INTERVAL '30 days';")
                deleted_counts[table] = cursor.rowcount
            except Exception:
                try: conn.rollback()
                except Exception: pass
        conn.commit()
        cursor.close()
        total_pruned = sum(deleted_counts.values())
        if total_pruned > 0:
            print(f"[STORAGE] Pruned {total_pruned} telemetry rows older than 30 days: {deleted_counts}")
        return total_pruned
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        print(f"[STORAGE] Error pruning stale telemetry records: {e}")
        return 0
    finally:
        try: conn.close()
        except Exception: pass


def purge_expired_auth_challenges(conn):
    """Deletes expired challenges from PostgreSQL to keep Supabase storage compact."""
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM pending_auth_challenges WHERE expires_at <= CURRENT_TIMESTAMP;")
        conn.commit()
        cursor.close()
    except Exception:
        try: conn.rollback()
        except Exception: pass


def store_auth_challenge(conn, identifier, challenge_type, otp, psk, expiry_minutes=3):
    """
    Stores SHA-256 hashed OTP and PSK challenges in PostgreSQL (never plaintext).
    Automatically purges expired challenges to conserve storage.
    """
    ident = identifier.strip().lower()
    otp_hash = hashlib.sha256(str(otp).strip().encode()).hexdigest()
    psk_hash = hashlib.sha256(str(psk).strip().encode()).hexdigest()
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=expiry_minutes)

    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM pending_auth_challenges WHERE expires_at <= CURRENT_TIMESTAMP;")
    except Exception:
        pass

    try:
        cursor.execute(
            "DELETE FROM pending_auth_challenges WHERE LOWER(identifier) = %s AND challenge_type = %s;",
            (ident, challenge_type)
        )
    except Exception:
        try: conn.rollback()
        except Exception: pass

    cursor.execute(
        """
        INSERT INTO pending_auth_challenges (identifier, challenge_type, otp_hash, psk_hash, attempts, expires_at, created_at)
        VALUES (%s, %s, %s, %s, 0, %s, CURRENT_TIMESTAMP);
        """,
        (ident, challenge_type, otp_hash, psk_hash, expires_at)
    )
    conn.commit()
    cursor.close()


def verify_auth_challenge(conn, identifier, challenge_type, candidate_otp, candidate_psk):
    """
    Validates candidate OTP/PSK against SHA-256 hashes in pending_auth_challenges.
    Enforces maximum 3 attempts and immediately purges on success or excessive failures.
    Returns (is_valid: bool, error_message: str or None, http_status: int)
    """
    ident = identifier.strip().lower()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, identifier, otp_hash, psk_hash, attempts, expires_at
            FROM pending_auth_challenges
            WHERE LOWER(identifier) = %s AND challenge_type = %s;
            """,
            (ident, challenge_type)
        )
        row = cursor.fetchone()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        cursor.close()
        raise e

    if not row:
        cursor.close()
        return False, "Invalid or expired session", 401

    challenge_id = row["id"]
    attempts = row.get("attempts", 0)
    expires_at = row["expires_at"]

    now_utc = datetime.now(timezone.utc)
    if isinstance(expires_at, datetime):
        exp_tz = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=timezone.utc)
        is_expired = now_utc > exp_tz
    elif isinstance(expires_at, (int, float)):
        is_expired = now_utc.timestamp() > expires_at
    else:
        is_expired = True

    if is_expired:
        cursor.execute("DELETE FROM pending_auth_challenges WHERE id = %s;", (challenge_id,))
        conn.commit()
        cursor.close()
        return False, "OTP has expired. Please initiate login again.", 401

    if attempts >= 3:
        cursor.execute("DELETE FROM pending_auth_challenges WHERE id = %s;", (challenge_id,))
        conn.commit()
        cursor.close()
        return False, "Maximum verification attempts exceeded. Please login again.", 401

    cand_otp_hash = hashlib.sha256(str(candidate_otp).strip().encode()).hexdigest()
    cand_psk_hash = hashlib.sha256(str(candidate_psk).strip().encode()).hexdigest()

    match_otp = hmac.compare_digest(row["otp_hash"], cand_otp_hash)
    match_psk = hmac.compare_digest(row["psk_hash"], cand_psk_hash)

    if not (match_otp and match_psk):
        new_attempts = attempts + 1
        if new_attempts >= 3:
            cursor.execute("DELETE FROM pending_auth_challenges WHERE id = %s;", (challenge_id,))
            conn.commit()
            cursor.close()
            return False, "Maximum verification attempts exceeded. Please login again.", 401
        else:
            cursor.execute("UPDATE pending_auth_challenges SET attempts = %s WHERE id = %s;", (new_attempts, challenge_id))
            conn.commit()
            cursor.close()
            return False, "Invalid OTP/PSK", 401

    # On success: Immediately delete verified challenge row to conserve database storage
    cursor.execute("DELETE FROM pending_auth_challenges WHERE id = %s;", (challenge_id,))
    conn.commit()
    cursor.close()
    return True, None, 200


# Run schema initialization
if not is_vercel:
    init_db(pool)

# Register admin routes
register_admin_routes(app, pool)


# =====================================================
# GLOBALS
# =====================================================

DETECTOR_PACKAGE_DIR = Path(__file__).resolve().parent / "detector_package"
DETECTOR_SECRET = os.getenv("DETECTOR_SECRET")
OTP_EXPIRY = 3
PASSWORD_MAX_AGE_DAYS = 180  # Mandatory password rotation every 6 months


def validate_password_policy(password: str):
    """Enforces strong password rules for signup and password reset."""
    import re
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r'[A-Z]', password):
        return False, "Password must contain at least one uppercase letter."
    if not re.search(r'[!@#$%^&*(),.?":{}|<>]', password):
        return False, "Password must contain at least one special character."
    return True, None


def get_password_age_info(user_row: dict) -> dict:
    """Computes password age against the mandatory 6-month (180-day) policy."""
    now_utc = datetime.now(timezone.utc)
    changed_at = user_row.get("password_changed_at") or user_row.get("created_at")
    if isinstance(changed_at, datetime):
        changed_dt = changed_at if changed_at.tzinfo is not None else changed_at.replace(tzinfo=timezone.utc)
        age_days = max(0, (now_utc - changed_dt).days)
        iso_val = changed_dt.isoformat()
    else:
        age_days = 0
        iso_val = None
    expired = age_days >= PASSWORD_MAX_AGE_DAYS
    days_remaining = max(0, PASSWORD_MAX_AGE_DAYS - age_days)
    return {
        "expired": expired,
        "age_days": age_days,
        "days_remaining": days_remaining,
        "max_age_days": PASSWORD_MAX_AGE_DAYS,
        "password_changed_at": iso_val,
    }


# =====================================================
# UTILITY FUNCTIONS
# =====================================================

def create_detector_token(user_id, email, version=1, expiry_hours=24):
    exp_ts = int(time.time()) + (expiry_hours * 3600)
    raw = f"{user_id}|{email}|{exp_ts}|{int(version or 1)}|{secrets.token_hex(8)}"
    sig = hmac.new(DETECTOR_SECRET.encode(), raw.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{sig}|{raw}".encode()).decode()


def verify_detector_token(token):
    try:
        decoded = base64.urlsafe_b64decode(token.encode()).decode()
        sig, raw = decoded.split("|", 1)
        expected = hmac.new(DETECTOR_SECRET.encode(), raw.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        parts = raw.split("|")
        user_id = int(parts[0])
        email = parts[1]
        if len(parts) >= 5:
            exp_ts = int(parts[2])
            if int(time.time()) > exp_ts:
                return None
            token_version = int(parts[3])
        else:
            token_version = 1
        if not app.config.get("TESTING"):
            try:
                conn = pool.get_connection()
                try:
                    cur = conn.cursor()
                    cur.execute("SELECT detector_token_version, lockdown_active FROM users WHERE id = %s", (user_id,))
                    row = cur.fetchone()
                    cur.close()
                    if row:
                        if bool(row.get("lockdown_active")):
                            return None
                        if token_version < int(row.get("detector_token_version") or 1):
                            return None
                finally:
                    conn.close()
            except Exception:
                return None
        return {"user_id": user_id, "email": email, "version": token_version}
    except Exception:
        return None


def _validate_active_session(user_id, token_version, jti):
    if not user_id:
        return False
    try:
        conn = pool.get_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT token_version, lockdown_active FROM users WHERE id = %s", (user_id,))
            row = cur.fetchone()
            cur.close()
            if not row or bool(row.get("lockdown_active")):
                return False
            db_ver = int(row.get("token_version") or 1)
            if int(token_version or 0) < db_ver:
                return False
            return True
        finally:
            conn.close()
    except Exception:
        return False


register_session_validator(_validate_active_session)


def _bump_user_token_versions(conn, user_id, bump_detector=False):
    cur = conn.cursor()
    if bump_detector:
        cur.execute(
            "UPDATE users SET token_version = COALESCE(token_version, 1) + 1, detector_token_version = COALESCE(detector_token_version, 1) + 1 WHERE id = %s",
            (user_id,),
        )
    else:
        cur.execute(
            "UPDATE users SET token_version = COALESCE(token_version, 1) + 1 WHERE id = %s",
            (user_id,),
        )
    cur.close()


def _resolve_user_email(conn, user_id, fallback_user=None):
    cur = conn.cursor()
    try:
        cur.execute("SELECT email FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        if isinstance(row, dict) and row.get("email"):
            return row["email"]
    except Exception:
        pass
    finally:
        try:
            cur.close()
        except Exception:
            pass
    if isinstance(fallback_user, dict) and fallback_user.get("email"):
        return fallback_user["email"]
    return ""


# Memory store for active detectors (user_id -> last_ping_datetime)
_active_detectors = {}

def send_email_via_https_api(to_email, subject, body, attachment_path=None, html_body=None):
    """
    Dispatches transactional email via HTTPS REST API (Port 443) using Resend or Brevo.
    Eliminates external SDK bloat and works reliably on Render Free Tier where SMTP ports (587/465) are blocked.
    """
    resend_api_key = os.getenv("RESEND_API_KEY")
    brevo_api_key = os.getenv("BREVO_API_KEY")

    if not resend_api_key and not brevo_api_key:
        return None  # Neither HTTPS provider configured

    mail_from = os.getenv("MAIL_FROM") or os.getenv("MAIL_USER") or "soc-noreply@selectshans.local"

    attachment_b64 = None
    attachment_filename = None
    if attachment_path and os.path.exists(attachment_path):
        try:
            with open(attachment_path, "rb") as af:
                attachment_b64 = base64.b64encode(af.read()).decode("utf-8")
                attachment_filename = os.path.basename(attachment_path)
        except Exception as e:
            print(f"[EMAIL HTTPS] Failed to read attachment {attachment_path}: {e}")

    safe_html = html_body if html_body else f"<div style='font-family:sans-serif;white-space:pre-wrap;'>{html.escape(body)}</div>"

    # 1. Resend API (https://api.resend.com/emails)
    if resend_api_key:
        from_address = os.getenv("MAIL_FROM") or "SelectShans SOC <onboarding@resend.dev>"
        payload = {
            "from": from_address,
            "to": [to_email],
            "subject": subject,
            "text": body,
            "html": safe_html
        }
        if attachment_b64 and attachment_filename:
            payload["attachments"] = [{
                "filename": attachment_filename,
                "content": attachment_b64
            }]
        try:
            req = urllib.request.Request(
                "https://api.resend.com/emails",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {resend_api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "SelectShans-SOC-Gateway/2.0"
                },
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status in (200, 201):
                    return True
        except Exception as err:
            print(f"[EMAIL HTTPS] Resend API transmission failed: {err}")

    # 2. Brevo API (https://api.brevo.com/v3/smtp/email)
    if brevo_api_key:
        sender_email = mail_from if "@" in mail_from else "soc-noreply@selectshans.local"
        payload = {
            "sender": {"name": "SelectShans SOC", "email": sender_email},
            "to": [{"email": to_email}],
            "subject": subject,
            "textContent": body,
            "htmlContent": safe_html
        }
        if attachment_b64 and attachment_filename:
            payload["attachment"] = [{
                "name": attachment_filename,
                "content": attachment_b64
            }]
        try:
            req = urllib.request.Request(
                "https://api.brevo.com/v3/smtp/email",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "api-key": brevo_api_key,
                    "Content-Type": "application/json",
                    "User-Agent": "SelectShans-SOC-Gateway/2.0"
                },
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status in (200, 201):
                    return True
        except Exception as err:
            print(f"[EMAIL HTTPS] Brevo API transmission failed: {err}")

    return False


_PLACEHOLDER_EMAIL_VALUES = {
    "", "change_me", "your_email@gmail.com", "your-email@example.com", "your_app_password"
}

def _has_real_smtp_config():
    smtp_user = (os.getenv("MAIL_USER") or "").strip()
    smtp_pass = (os.getenv("MAIL_PASS") or "").strip()
    if not smtp_user or not smtp_pass:
        return False
    if smtp_user.lower() in _PLACEHOLDER_EMAIL_VALUES or smtp_pass.lower() in _PLACEHOLDER_EMAIL_VALUES:
        return False
    return True


def send_email_with_delivery_info(to_email, subject, body, attachment_path=None, html_body=None):
    """
    Dispatches transactional email and returns (handled_ok: bool, delivered_remotely: bool).
    In non-production environments without working email transport, falls back safely so
    calling flows (e.g. login) can expose dev OTP/PSK credentials cleanly.
    """
    # Precedence 1: HTTPS Transactional Email API (if BREVO_API_KEY or RESEND_API_KEY is configured)
    https_result = send_email_via_https_api(to_email, subject, body, attachment_path, html_body)
    if https_result is True:
        return True, True

    # Precedence 2: Standard SMTP (if real MAIL_USER and MAIL_PASS are configured and port is reachable)
    smtp_user = os.getenv("MAIL_USER")
    smtp_pass = os.getenv("MAIL_PASS")
    smtp_server = os.getenv("MAIL_HOST", "localhost")
    smtp_port = int(os.getenv("MAIL_PORT", 587))

    if _has_real_smtp_config():
        try:
            msg = MIMEMultipart('mixed')
            msg['From'] = smtp_user
            msg['To'] = to_email
            msg['Subject'] = subject

            alt_part = MIMEMultipart('alternative')
            alt_part.attach(MIMEText(body, 'plain'))
            if html_body:
                alt_part.attach(MIMEText(html_body, 'html'))
            msg.attach(alt_part)

            if attachment_path and os.path.exists(attachment_path):
                with open(attachment_path, "rb") as attachment:
                    part = MIMEBase("application", "octet-stream")
                    part.set_payload(attachment.read())
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", f"attachment; filename= {os.path.basename(attachment_path)}")
                msg.attach(part)

            server = smtplib.SMTP(smtp_server, smtp_port, timeout=10)
            server.starttls()
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
            server.quit()
            return True, True
        except Exception as e:
            print(f"[EMAIL SMTP] SMTP execution failed: {e}")

    # Precedence 3: Non-blocking console fallback (in local dev mode only; never log sensitive credentials or raw email PII)
    if os.getenv("APP_ENV", APP_ENV).lower() != "production":
        safe_subj = str(subject).encode('ascii', 'replace').decode('ascii')
        print(f"[DEV FALLBACK] Notification dispatched for {mask_email(to_email)} (Subject: {safe_subj})")
        return True, False

    return False, False


def send_email_safe(to_email, subject, body, attachment_path=None, html_body=None):
    handled_ok, _ = send_email_with_delivery_info(to_email, subject, body, attachment_path, html_body)
    return handled_ok


# =====================================================
# AUTH ROUTES
# =====================================================

@app.route('/api/signup', methods=['POST'])
def signup():
    if not rate_limiter.allow("signup", request.remote_addr or "unknown", limit=10, window_seconds=900):
        return jsonify({"error": "Too many registration attempts. Please try again later."}), 429

    data = request.json or {}

    if not all([data.get("username"), data.get("email"), data.get("password")]):
        return jsonify({"error": "All fields required"}), 400

    password = data.get("password") or ""
    ok_pw, pw_err = validate_password_policy(password)
    if not ok_pw:
        return jsonify({"error": pw_err}), 400

    norm_username = (data.get("username") or "").strip().lower()
    norm_email = (data.get("email") or "").strip().lower()

    if len(norm_username) < 3 or len(norm_username) > 50 or "@" in norm_username:
        return jsonify({"error": "Username must be 3-50 characters and cannot contain '@'."}), 400
    if not is_valid_email(norm_email):
        return jsonify({"error": "Valid email address required."}), 400

    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM users WHERE LOWER(username)=%s OR LOWER(email)=%s", (norm_username, norm_email))
        if cursor.fetchone():
            return jsonify({"error": "Account already exists with those credentials."}), 409

        try:
            cursor.execute("""
                INSERT INTO users (username, password_hash, email, role, shikikan_access)
                VALUES (%s, %s, %s, 'user', FALSE)
                RETURNING id
            """, (
                norm_username,
                generate_password_hash(password),
                norm_email
            ))
            _ = cursor.fetchone()
            conn.commit()
        except Exception:
            try: conn.rollback()
            except Exception: pass
            return jsonify({"error": "Account already exists with those credentials."}), 409
    finally:
        try: cursor.close()
        except: pass
        conn.close()

    return jsonify({"message": "User created"}), 201


@app.route('/api/login', methods=['POST'])
def login():
    ip_addr = request.remote_addr or "unknown"
    data = request.json or {}
    identifier = (data.get("username") or "").strip().lower()

    if not rate_limiter.allow("login_ip", ip_addr, limit=15, window_seconds=300) or (
        identifier and not rate_limiter.allow("login_id", identifier, limit=10, window_seconds=300)
    ):
        return jsonify({"error": "Too many login attempts. Please wait a few minutes and try again."}), 429

    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, username, email, password_hash, role FROM users WHERE LOWER(username)=%s OR LOWER(email)=%s",
            (identifier, identifier)
        )
        users = cursor.fetchall()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        raise e
    finally:
        try: cursor.close()
        except: pass
        conn.close()

    valid_user = None
    if users:
        for u in users:
            if u.get("password_hash"):
                try:
                    if check_password_hash(u["password_hash"], data.get("password")):
                        valid_user = u
                        break
                except ValueError:
                    pass

    if not valid_user:
        return jsonify({"error": "Invalid credentials"}), 401

    user = valid_user
    email = user["email"]
    masked_mail = mask_email(email)
    otp = ''.join(secrets.choice("0123456789") for _ in range(6))
    psk = ''.join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(8))

    challenge_conn = pool.get_connection()
    try:
        store_auth_challenge(challenge_conn, email, 'login', otp, psk, expiry_minutes=OTP_EXPIRY)
    except Exception as e:
        print(f"[AUTH] Failed to persist login challenge to PostgreSQL: {e}")
        return jsonify({"error": "Failed to initiate authentication challenge"}), 500
    finally:
        challenge_conn.close()

    html_body = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <style>
        .email-container {{
            background-color: #050a0e;
            color: #00ffcc;
            font-family: 'Courier New', Courier, monospace;
            padding: 40px;
            text-align: center;
            border: 2px solid #00ffcc;
            border-radius: 10px;
            max-width: 600px;
            margin: 0 auto;
        }}
        .header {{
            font-size: 24px;
            font-weight: bold;
            margin-bottom: 20px;
            text-transform: uppercase;
            letter-spacing: 2px;
            border-bottom: 1px solid #00ffcc;
            padding-bottom: 10px;
        }}
        .secret-box {{
            background-color: #0a1922;
            border: 1px dashed #00ffcc;
            padding: 20px;
            margin: 20px 0;
            border-radius: 5px;
        }}
        .label {{
            font-size: 14px;
            opacity: 0.8;
            margin-bottom: 5px;
        }}
        .value {{
            font-size: 36px;
            font-weight: bold;
            letter-spacing: 5px;
        }}
        .footer {{
            font-size: 12px;
            color: #888;
            margin-top: 30px;
        }}
    </style>
    </head>
    <body>
        <div class="email-container">
            <div class="header">SelectShans Security Protocol</div>
            <p>Authentication request detected for account <strong>{html.escape(user['username'])}</strong> ({html.escape(masked_mail)}).</p>
            <p>Use the following credentials to access the system.</p>
            
            <div class="secret-box">
                <div class="label">ONE-TIME PASSWORD (OTP)</div>
                <div class="value">{otp}</div>
            </div>
            
            <div class="secret-box">
                <div class="label">PRE-SHARED KEY (PSK)</div>
                <div class="value">{psk}</div>
            </div>
            
            <div class="footer">
                Warning: These credentials will expire in {OTP_EXPIRY} minutes.<br>
                Do not share these keys with anyone.
            </div>
        </div>
    </body>
    </html>
    """

    handled_ok, delivered_remotely = send_email_with_delivery_info(
        email,
        "SelectShans Login",
        f"OTP: {otp}\nPSK: {psk}\nValid for {OTP_EXPIRY} minutes.",
        html_body=html_body
    )
    if not handled_ok or (not delivered_remotely and not _allow_dev_otp_response()):
        if not delivered_remotely and os.getenv("APP_ENV", APP_ENV).lower() == "production":
            return jsonify({"error": "Failed to send OTP email. Please verify email transport configuration."}), 503
        if not handled_ok:
            return jsonify({"error": "Failed to dispatch verification email."}), 503

    challenge_ref = create_challenge_token(user["id"], "login", JWT_SECRET, expiry_seconds=OTP_EXPIRY * 60 + 60)
    resp = {"pending": True, "identifier": challenge_ref, "masked_email": masked_mail}
    if not delivered_remotely and _allow_dev_otp_response():
        resp.update({
            "dev_otp": otp,
            "dev_psk": psk,
            "notice": "Explicit dev OTP fallback enabled."
        })
    return jsonify(resp), 200


@app.route('/api/login/verify', methods=['POST'])
def verify():
    ip_addr = request.remote_addr or "unknown"
    if not rate_limiter.allow("login_verify", ip_addr, limit=20, window_seconds=300):
        return jsonify({"error": "Too many verification attempts. Please try again later."}), 429

    data = request.json or {}
    raw_identifier = str(data.get("identifier") or "").strip()
    candidate_otp = str(data.get("otp", "")).strip()
    candidate_psk = str(data.get("psk", "")).strip()

    if not raw_identifier:
        return jsonify({"error": "Identifier is required"}), 400

    is_token, challenge_uid, fallback_ident = decode_challenge_uid(raw_identifier, "login", JWT_SECRET)
    if is_token and challenge_uid is None:
        return jsonify({"error": "Invalid or expired verification session"}), 401

    conn = pool.get_connection()
    try:
        lookup_ident = fallback_ident
        if is_token:
            c_cur = conn.cursor()
            c_cur.execute("SELECT email FROM users WHERE id = %s", (challenge_uid,))
            c_row = c_cur.fetchone()
            c_cur.close()
            if not c_row or not c_row.get("email"):
                return jsonify({"error": "Invalid or expired session"}), 401
            lookup_ident = c_row["email"].strip().lower()

        is_valid, err_msg, status_code = verify_auth_challenge(conn, lookup_ident, 'login', candidate_otp, candidate_psk)
        if not is_valid:
            return jsonify({"error": err_msg}), status_code

        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, username, email, role, password_changed_at, created_at, COALESCE(token_version, 1) AS token_version, COALESCE(detector_token_version, 1) AS detector_token_version FROM users WHERE LOWER(email)=%s OR LOWER(username)=%s",
            (lookup_ident, lookup_ident)
        )
        user = cursor.fetchone()
        cursor.close()
    finally:
        conn.close()

    if not user:
        return jsonify({"error": "User account not found"}), 404

    role = user.get("role") or "user"
    age_info = get_password_age_info(user)
    if age_info["expired"]:
        reset_token = jwt.encode(
            {
                "token_type": "mandatory_password_reset",
                "user_id": user["id"],
                "username": user["username"],
                "role": role,
                "purpose": "mandatory_password_reset",
                "iat": datetime.now(timezone.utc),
                "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
            },
            JWT_SECRET,
            algorithm="HS256",
        )
        return jsonify({
            "password_reset_required": True,
            "reset_reason": f"Your password is {age_info['age_days']} days old. Mandatory password reset is required every 6 months ({PASSWORD_MAX_AGE_DAYS} days).",
            "reset_token": reset_token,
            "user_id": user["id"],
            "username": user["username"],
            "email": mask_email(user["email"]),
            "role": role,
            "password_age_days": age_info["age_days"],
        }), 200

    tok_ver = int(user.get("token_version") or 1)
    det_ver = int(user.get("detector_token_version") or 1)
    detector_token = create_detector_token(user["id"], user["email"], version=det_ver)
    jwt_token = create_token(user["id"], user["username"], None, role=role, token_version=tok_ver)

    return jsonify({
        "message": "Login successful",
        "token": jwt_token,
        "detector_token": detector_token,
        "user_id": user["id"],
        "username": user["username"],
        "email": mask_email(user["email"]),
        "role": role,
        "expires_in": 3600,  # 60 minutes in seconds (3600s)
        "password_changed_at": age_info["password_changed_at"],
        "password_days_remaining": age_info["days_remaining"],
        "password_max_age_days": PASSWORD_MAX_AGE_DAYS,
    }), 200


@app.route('/api/logout', methods=['POST'])
@token_required
def logout_session():
    user_id = g.user.get("user_id")
    if user_id:
        _active_detectors.pop(user_id, None)
        try:
            conn = pool.get_connection()
            try:
                _bump_user_token_versions(conn, user_id, bump_detector=False)
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
                    (user_id, "LOGOUT", "User signed out; JWT session invalidated server-side", request.remote_addr),
                )
                conn.commit()
                cur.close()
            finally:
                conn.close()
        except Exception as e:
            print("Logout DB revocation note:", e)
    return jsonify({"status": "logged_out"}), 200


@app.route('/api/password/reset/request', methods=['POST'])
def request_password_reset():
    ip_addr = request.remote_addr or "unknown"
    data = request.json or {}
    identifier = (data.get("identifier") or data.get("username") or data.get("email") or "").strip().lower()
    if not identifier:
        return jsonify({"error": "Username or email is required"}), 400

    if not rate_limiter.allow("pw_reset_ip", ip_addr, limit=8, window_seconds=900) or not rate_limiter.allow("pw_reset_id", identifier, limit=5, window_seconds=900):
        return jsonify({"error": "Too many password reset requests. Please try again later."}), 429

    generic_notice = "If a matching account exists, password reset verification credentials have been sent to its registered email."
    conn = pool.get_connection()
    user = None
    otp = ''.join(secrets.choice("0123456789") for _ in range(6))
    psk = ''.join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(8))
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, username, email, role FROM users WHERE LOWER(username)=%s OR LOWER(email)=%s",
            (identifier, identifier)
        )
        user = cursor.fetchone()
        cursor.close()
        if user:
            store_auth_challenge(conn, user["email"], 'password_reset', otp, psk, expiry_minutes=10)
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        raise e
    finally:
        conn.close()

    if not user:
        dummy_ref = create_challenge_token(0, "password_reset", JWT_SECRET, expiry_seconds=600)
        return jsonify({"pending": True, "identifier": dummy_ref, "message": generic_notice}), 200

    email = user["email"]
    masked_mail = mask_email(email)
    html_body = f"""
    <div style="background:#050a0e;color:#00ffcc;font-family:monospace;padding:30px;border:2px solid #00ffcc;border-radius:8px;max-width:560px;margin:0 auto;text-align:center;">
      <h2 style="margin-top:0;letter-spacing:2px;">SELECTSHANS PASSWORD RESET</h2>
      <p>A password reset was requested for <strong>{html.escape(user['username'])}</strong> ({html.escape(masked_mail)}).</p>
      <div style="background:#0a1922;border:1px dashed #00ffcc;padding:14px;margin:16px 0;">
        <div style="font-size:12px;opacity:0.8;">RESET OTP</div>
        <div style="font-size:28px;font-weight:bold;letter-spacing:4px;">{otp}</div>
      </div>
      <div style="background:#0a1922;border:1px dashed #00ffcc;padding:14px;margin:16px 0;">
        <div style="font-size:12px;opacity:0.8;">RESET PSK</div>
        <div style="font-size:24px;font-weight:bold;letter-spacing:3px;">{psk}</div>
      </div>
      <p style="font-size:12px;color:#94a3b8;">Valid for 10 minutes. Mandatory password rotation applies every 6 months.</p>
    </div>
    """

    handled_ok, delivered_remotely = send_email_with_delivery_info(
        email,
        "SelectShans Password Reset Verification",
        f"SelectShans Password Reset\nOTP: {otp}\nPSK: {psk}\nValid for 10 minutes.",
        html_body=html_body
    )
    if not handled_ok or (not delivered_remotely and not _allow_dev_otp_response() and os.getenv("APP_ENV", APP_ENV).lower() == "production"):
        return jsonify({"error": "Failed to send password reset OTP email."}), 503

    challenge_ref = create_challenge_token(user["id"], "password_reset", JWT_SECRET, expiry_seconds=660)
    resp = {
        "pending": True,
        "identifier": challenge_ref,
        "masked_email": masked_mail,
        "message": generic_notice
    }
    if not delivered_remotely and _allow_dev_otp_response():
        resp.update({"dev_otp": otp, "dev_psk": psk, "notice": "Explicit dev OTP fallback enabled."})
    return jsonify(resp), 200


@app.route('/api/password/reset/confirm', methods=['POST'])
def confirm_password_reset():
    ip_addr = request.remote_addr or "unknown"
    if not rate_limiter.allow("pw_reset_confirm", ip_addr, limit=15, window_seconds=900):
        return jsonify({"error": "Too many attempts. Please try again later."}), 429

    data = request.json or {}
    raw_identifier = str(data.get("identifier") or "").strip()
    candidate_otp = str(data.get("otp", "")).strip()
    candidate_psk = str(data.get("psk", "")).strip()
    new_password = data.get("new_password") or ""

    if not raw_identifier:
        return jsonify({"error": "Identifier is required"}), 400

    ok_pw, pw_err = validate_password_policy(new_password)
    if not ok_pw:
        return jsonify({"error": pw_err}), 400

    is_token, challenge_uid, fallback_ident = decode_challenge_uid(raw_identifier, "password_reset", JWT_SECRET)
    if is_token and (challenge_uid is None or challenge_uid <= 0):
        return jsonify({"error": "Invalid or expired reset session"}), 401

    conn = pool.get_connection()
    try:
        lookup_ident = fallback_ident
        if is_token:
            c_cur = conn.cursor()
            c_cur.execute("SELECT email FROM users WHERE id = %s", (challenge_uid,))
            c_row = c_cur.fetchone()
            c_cur.close()
            if not c_row or not c_row.get("email"):
                return jsonify({"error": "Invalid or expired reset session"}), 401
            lookup_ident = c_row["email"].strip().lower()

        is_valid, err_msg, status_code = verify_auth_challenge(conn, lookup_ident, 'password_reset', candidate_otp, candidate_psk)
        if not is_valid:
            return jsonify({"error": err_msg}), status_code

        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, username, email, password_hash FROM users WHERE LOWER(email)=%s OR LOWER(username)=%s",
            (lookup_ident, lookup_ident)
        )
        user = cursor.fetchone()
        if not user:
            cursor.close()
            return jsonify({"error": "User account not found"}), 404

        if user.get("password_hash") and check_password_hash(user["password_hash"], new_password):
            cursor.close()
            return jsonify({"error": "New password must be different from your current password."}), 400

        cursor.execute(
            "UPDATE users SET password_hash = %s, password_changed_at = CURRENT_TIMESTAMP, token_version = COALESCE(token_version, 1) + 1, detector_token_version = COALESCE(detector_token_version, 1) + 1 WHERE id = %s",
            (generate_password_hash(new_password), user["id"])
        )
        cursor.execute(
            "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
            (user["id"], "PASSWORD_RESET", f"Password reset via email OTP/PSK for {user['username']}; active sessions revoked", request.remote_addr)
        )
        conn.commit()
        cursor.close()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": "Failed to reset password"}), 500
    finally:
        conn.close()

    send_email_safe(
        user["email"],
        "SelectShans Password Reset Confirmation",
        f"Your SelectShans password for '{user['username']}' was successfully reset. All prior sessions were invalidated. Next mandatory rotation in {PASSWORD_MAX_AGE_DAYS} days."
    )
    return jsonify({"message": "Password reset successful. You can now log in with your new password."}), 200


@app.route('/api/password/change', methods=['POST'])
def change_password():
    auth_header = request.headers.get('Authorization', '')
    token = auth_header.split(' ')[1] if ' ' in auth_header else auth_header
    if not token or token in ('null', 'undefined', ''):
        return jsonify({"error": "Authentication token required"}), 401

    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        tok_type = payload.get("token_type")
        is_mandatory_reset = (payload.get("purpose") == "mandatory_password_reset" or tok_type == "mandatory_password_reset")
        if tok_type and tok_type not in ("access", "mandatory_password_reset"):
            return jsonify({"error": "Invalid token scope"}), 401
        if not payload.get("user_id"):
            return jsonify({"error": "Token invalid or expired"}), 401
        if not is_mandatory_reset and not current_app.config.get("TESTING"):
            if not _validate_active_session(payload.get("user_id"), payload.get("token_version"), payload.get("jti")):
                return jsonify({"error": "Session revoked or expired. Please sign in again."}), 401
    except Exception:
        return jsonify({"error": "Token invalid or expired"}), 401

    data = request.json or {}
    current_password = data.get("current_password") or ""
    new_password = data.get("new_password") or ""

    if not current_password or not new_password:
        return jsonify({"error": "Current password and new password are required"}), 400

    ok_pw, pw_err = validate_password_policy(new_password)
    if not ok_pw:
        return jsonify({"error": pw_err}), 400

    user_id = payload["user_id"]
    new_tok_ver = 1
    new_det_ver = 1
    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, username, email, role, password_hash, COALESCE(token_version, 1) AS token_version, COALESCE(detector_token_version, 1) AS detector_token_version FROM users WHERE id = %s",
            (user_id,)
        )
        user = cursor.fetchone()
        if not user:
            cursor.close()
            return jsonify({"error": "User account not found"}), 404

        if not check_password_hash(user["password_hash"], current_password):
            cursor.close()
            return jsonify({"error": "Current password is incorrect"}), 401

        if check_password_hash(user["password_hash"], new_password):
            cursor.close()
            return jsonify({"error": "New password must be different from your current password."}), 400

        new_tok_ver = int(user.get("token_version") or 1) + 1
        new_det_ver = int(user.get("detector_token_version") or 1) + 1
        cursor.execute(
            "UPDATE users SET password_hash = %s, password_changed_at = CURRENT_TIMESTAMP, token_version = %s, detector_token_version = %s WHERE id = %s",
            (generate_password_hash(new_password), new_tok_ver, new_det_ver, user_id)
        )
        action_name = "MANDATORY_PASSWORD_ROTATED" if is_mandatory_reset else "PASSWORD_CHANGED"
        cursor.execute(
            "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
            (user_id, action_name, f"Password updated for {user['username']} (6-month rotation policy; old sessions invalidated)", request.remote_addr)
        )
        conn.commit()
        cursor.close()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": "Failed to update password"}), 500
    finally:
        conn.close()

    send_email_safe(
        user["email"],
        "SelectShans Password Updated",
        f"Your password for '{user['username']}' has been updated. Next mandatory password rotation is in {PASSWORD_MAX_AGE_DAYS} days."
    )

    if is_mandatory_reset:
        role = user.get("role") or "user"
        detector_token = create_detector_token(user["id"], user["email"], version=new_det_ver)
        jwt_token = create_token(user["id"], user["username"], None, role=role, token_version=new_tok_ver)
        return jsonify({
            "message": "Password rotated successfully. Login complete.",
            "token": jwt_token,
            "detector_token": detector_token,
            "user_id": user["id"],
            "username": user["username"],
            "email": mask_email(user["email"]),
            "role": role,
            "expires_in": 3600,
            "password_days_remaining": PASSWORD_MAX_AGE_DAYS,
            "password_max_age_days": PASSWORD_MAX_AGE_DAYS,
        }), 200

    role = user.get("role") or "user"
    fresh_token = create_token(user["id"], user["username"], None, role=role, token_version=new_tok_ver)
    return jsonify({
        "status": "success",
        "message": "Password updated successfully.",
        "token": fresh_token,
        "password_days_remaining": PASSWORD_MAX_AGE_DAYS,
        "password_max_age_days": PASSWORD_MAX_AGE_DAYS,
    }), 200


@app.route('/api/password/status', methods=['GET'])
@token_required
def password_status():
    user_id = g.user['user_id']
    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT password_changed_at, created_at FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()
        cursor.close()
        if not user:
            return jsonify({"error": "User not found"}), 404
        return jsonify(get_password_age_info(user)), 200
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()



@app.route('/api/user/ping', methods=['POST'])
@token_required
def user_ping():
    user_id = g.user['user_id']
    conn = pool.get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("UPDATE users SET is_online = TRUE, last_active = NOW() WHERE id = %s", (user_id,))
        conn.commit()
        return jsonify({"status": "ok"}), 200
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": str(e)}), 500
    finally:
        cursor.close()
        conn.close()

@app.route('/api/users/request-shikikan', methods=['POST'])
@token_required
def request_shikikan():
    user_id = g.user['user_id']
    conn = pool.get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("UPDATE users SET shikikan_requested = TRUE WHERE id = %s", (user_id,))
        conn.commit()
        return jsonify({"status": "Requested access to Shiki-kan successfully"}), 200
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": str(e)}), 500
    finally:
        cursor.close()
        conn.close()

@app.route('/api/send-email', methods=['POST'])
@token_required
def api_send_email():
    if g.user.get("role") != "admin":
        return jsonify({"error": "Administrator privileges required for outbound relay."}), 403
    if not rate_limiter.allow("send_email", str(g.user.get("user_id")), limit=10, window_seconds=3600):
        return jsonify({"error": "Email dispatch rate limit exceeded."}), 429

    data = request.json or {}
    to_email = (data.get('to') or "").strip().lower()
    subject = str(data.get('subject') or "").strip()
    body = str(data.get('body') or "").strip()

    if not to_email or not subject or not body or not is_valid_email(to_email):
        return jsonify({"error": "Missing or invalid required fields"}), 400

    # Restrict recipients strictly to registered operators to prevent external phishing/spam relay
    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM users WHERE LOWER(email) = %s", (to_email,))
        target_user = cursor.fetchone()
        if not target_user:
            cursor.close()
            return jsonify({"error": "Recipient must be a registered operator account."}), 403
        cursor.execute(
            "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
            (g.user["user_id"], "ADMIN_EMAIL_DISPATCH", f"Notification dispatched to operator #{target_user['id']} ({mask_email(to_email)})", request.remote_addr)
        )
        conn.commit()
        cursor.close()
    finally:
        conn.close()

    success = send_email_safe(to_email, subject, body)
    if success:
        return jsonify({"message": "Email sent successfully"}), 200
    else:
        return jsonify({"error": "Failed to send email"}), 500

# =====================================================
# BETA LAYER ROUTES
# =====================================================

@app.route('/api/beta/login', methods=['POST'])
@token_required
def beta_login():
    current_user = g.user
    user_id = current_user["user_id"]
    if not rate_limiter.allow("beta_login", str(user_id), limit=6, window_seconds=300):
        return jsonify({"error": "Too many Shiki-kan verification requests. Please wait."}), 429

    data = request.json or {}
    requested_email = data.get("email", "").lower().strip()

    if not requested_email:
        return jsonify({"error": "Email is required"}), 400

    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT email, shikikan_access FROM users WHERE id=%s", (user_id,))
        user = cursor.fetchone()
        cursor.close()

        if not user:
            return jsonify({"error": "User not found"}), 404

        email = (user.get("email") or "").lower().strip()
        if requested_email != email:
            return jsonify({"error": "Unauthorized email address"}), 403

        is_admin = current_user.get("role") == "admin"
        has_shikikan = is_admin or bool(user.get("shikikan_access"))
        if not has_shikikan:
            return jsonify({"error": "Access Denied by Admin. Please request permission."}), 403

        int_otp = ''.join(secrets.choice("0123456789") for _ in range(4))
        str_otp = ''.join(secrets.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(3))

        store_auth_challenge(conn, email, 'beta', int_otp, str_otp, expiry_minutes=5)
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        raise e
    finally:
        conn.close()

    handled_ok, delivered_remotely = send_email_with_delivery_info(
        email,
        "SelectShans Beta Terminal Access",
        f"OTP: {int_otp}\nPSK: {str_otp}\nValid for 5 minutes."
    )
    if not handled_ok or (not delivered_remotely and not _allow_dev_otp_response() and os.getenv("APP_ENV", APP_ENV).lower() == "production"):
        return jsonify({"error": "Failed to send Beta OTP email"}), 503

    if not delivered_remotely and _allow_dev_otp_response():
        interleaved_dev = f"{int_otp[0]}{str_otp[0]}{int_otp[1]}{str_otp[1]}{int_otp[2]}{str_otp[2]}{int_otp[3]}"
        return jsonify({
            "message": "Beta OTP generated (Dev fallback enabled)",
            "code": interleaved_dev
        }), 200

    return jsonify({"message": "Beta OTP generated and sent to email", "masked_email": mask_email(email)}), 200

@app.route('/api/beta/verify', methods=['POST'])
@token_required
def beta_verify():
    current_user = g.user
    user_id = current_user["user_id"]
    if not rate_limiter.allow("beta_verify", str(user_id), limit=10, window_seconds=300):
        return jsonify({"error": "Too many attempts"}), 429

    data = request.json or {}
    interleaved_code = str(data.get("code", "")).strip()

    if len(interleaved_code) != 7:
        return jsonify({"error": "Invalid GHOST Layer Code format"}), 401

    cand_int = interleaved_code[0] + interleaved_code[2] + interleaved_code[4] + interleaved_code[6]
    cand_str = interleaved_code[1] + interleaved_code[3] + interleaved_code[5]

    conn = pool.get_connection()
    try:
        email = _resolve_user_email(conn, user_id, current_user).lower().strip()
        is_valid, err_msg, status_code = verify_auth_challenge(conn, email, 'beta', cand_int, cand_str)
        if not is_valid:
            if "expired" in (err_msg or "").lower():
                return jsonify({"error": "Beta OTP expired"}), 400
            elif "not found" in (err_msg or "").lower() or "session" in (err_msg or "").lower():
                return jsonify({"error": "No pending beta login"}), 400
            elif "maximum" in (err_msg or "").lower():
                return jsonify({"error": err_msg}), 400
            return jsonify({"error": "Invalid GHOST Layer Code"}), 401
    finally:
        conn.close()

    # Generate a user-bound, type-scoped beta token
    beta_token = jwt.encode(
        {
            "token_type": "beta_access",
            "user_id": user_id,
            "beta_access": True,
            "jti": secrets.token_hex(8),
            "exp": datetime.now(timezone.utc) + timedelta(hours=2),
        },
        os.getenv("JWT_SECRET"),
        algorithm="HS256"
    )

    return jsonify({"message": "GHOST Layer Access Granted", "beta_token": beta_token}), 200

# =====================================================
# TERMINAL ROUTES
# =====================================================

RANSOM_EXTENSIONS_SET = {
    ".locked", ".crypto", ".enc", ".crypt", ".wnry", ".vault", ".crypted",
    ".ransom", ".locky", ".cerber", ".zepto", ".ryuk", ".blackcat", ".darkside",
}
COMPRESSED_EXTENSIONS_SET = {
    ".zip", ".gz", ".7z", ".rar", ".png", ".jpg", ".jpeg", ".mp4", ".pdf", ".docx", ".xlsx",
}


def _calc_bytes_entropy(data_bytes):
    if not data_bytes:
        return 0.0
    sample = data_bytes[:65536]
    length = len(sample)
    counts = {}
    for b in sample:
        counts[b] = counts.get(b, 0) + 1
    entropy = 0.0
    for c in counts.values():
        p = c / length
        entropy -= p * math.log2(p)
    return round(entropy, 2)


def _scan_local_folder_snapshot(folder_path, max_items=200):
    items = []
    if not folder_path or not os.path.isdir(folder_path):
        return None
    base_len = len(folder_path.rstrip("\\/"))
    for root, dirs, files in os.walk(folder_path):
        dirs.sort()
        files.sort()
        for d in dirs:
            if len(items) >= max_items:
                break
            full_d = os.path.join(root, d)
            rel = full_d[base_len:].lstrip("\\/").replace("\\", "/")
            if rel:
                items.append({
                    "path": rel,
                    "kind": "dir",
                    "size": 0,
                    "ext": "",
                    "entropy": None,
                    "is_canary": False,
                })
        for f in files:
            if len(items) >= max_items:
                break
            full_f = os.path.join(root, f)
            rel = full_f[base_len:].lstrip("\\/").replace("\\", "/")
            if not rel:
                continue
            ext = os.path.splitext(f)[1].lower()
            try:
                size = os.path.getsize(full_f)
                with open(full_f, "rb") as fh:
                    entropy = _calc_bytes_entropy(fh.read(65536))
            except Exception:
                size = 0
                entropy = 0.0
            items.append({
                "path": rel,
                "kind": "file",
                "size": size,
                "ext": ext,
                "entropy": entropy,
                "is_canary": (f == ".selectshans_canary_decoy.xlsx"),
            })
        if len(items) >= max_items:
            break
    return {
        "root": folder_path,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "items": items,
    }


def _format_bytes(num_bytes):
    size = float(max(0, num_bytes or 0))
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{int(num_bytes or 0)} B"


def _load_shikikan_folder_context(user_id):
    monitored_folder = _agent_folders.get(user_id, "")
    snapshot = _folder_snapshots.get(user_id)
    agent_enabled = True
    lockdown_active = False
    activities = []
    unresolved_alerts = 0

    conn = pool.get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT monitored_folder, folder_snapshot, agent_enabled, lockdown_active FROM users WHERE id = %s",
            (user_id,),
        )
        user_row = cursor.fetchone()
        if user_row:
            if user_row.get("monitored_folder"):
                monitored_folder = user_row["monitored_folder"]
            if snapshot is None and user_row.get("folder_snapshot"):
                raw_snap = user_row["folder_snapshot"]
                if isinstance(raw_snap, str):
                    try:
                        raw_snap = json.loads(raw_snap)
                    except Exception:
                        raw_snap = None
                snapshot = _sanitize_folder_snapshot(raw_snap)
            agent_enabled = bool(user_row.get("agent_enabled", True))
            lockdown_active = bool(user_row.get("lockdown_active", False))

        cursor.execute("""
            SELECT event_type, directory, target_file, severity, score, event_count, details, created_at
            FROM detector_activities
            WHERE user_id = %s
            ORDER BY created_at DESC LIMIT 200
        """, (user_id,))
        activities = cursor.fetchall() or []

        cursor.execute("SELECT COUNT(*) AS cnt FROM alerts WHERE resolved = FALSE AND (user_id = %s OR user_id IS NULL)", (user_id,))
        alert_row = cursor.fetchone()
        if alert_row:
            unresolved_alerts = int(alert_row.get("cnt", 0) or 0)
    finally:
        try:
            cursor.close()
        except Exception:
            pass
        conn.close()

    if (snapshot is None or not snapshot.get("items")) and monitored_folder and os.path.isdir(monitored_folder):
        local_snap = _scan_local_folder_snapshot(monitored_folder)
        if local_snap is not None:
            snapshot = local_snap

    last_seen = _active_detectors.get(user_id)
    seconds_ago = (datetime.now(timezone.utc) - last_seen).total_seconds() if last_seen else None
    is_online = bool(agent_enabled and not lockdown_active and seconds_ago is not None and seconds_ago <= 30)

    return {
        "monitored_folder": monitored_folder or (snapshot.get("root") if snapshot else "") or "",
        "snapshot": snapshot or {"root": monitored_folder or "", "captured_at": None, "items": []},
        "agent_enabled": agent_enabled,
        "lockdown_active": lockdown_active,
        "is_online": is_online,
        "activities": activities,
        "unresolved_alerts": unresolved_alerts,
    }


def _render_shikikan_architecture(ctx):
    folder = ctx["monitored_folder"] or "Not selected"
    snap = ctx["snapshot"]
    items = snap.get("items") or []
    agent_state = "ONLINE (Continuous)" if ctx["is_online"] else ("REVOKED / LOCKED" if (not ctx["agent_enabled"] or ctx["lockdown_active"]) else "STANDBY / OFFLINE")
    captured_at = snap.get("captured_at") or "Awaiting FolderGuard telemetry ping"

    lines = [
        "MONITORED FOLDER ARCHITECTURE",
        "============================================================",
        f"  Target Path      : {folder}",
        f"  Agent State      : {agent_state}",
        f"  Snapshot Time    : {captured_at}",
    ]

    if not items:
        lines.extend([
            "",
            "  No folder tree snapshot has been received yet.",
            "  Start the FolderGuard endpoint agent from Host Activity and select a target folder.",
        ])
        return "\n".join(lines)

    dirs = [i for i in items if i.get("kind") == "dir"]
    files = [i for i in items if i.get("kind") != "dir"]
    total_size = sum(int(f.get("size") or 0) for f in files)
    canary_files = [f for f in files if f.get("is_canary")]
    canary_status = f"ARMED ({len(canary_files)} decoy)" if canary_files else "NOT DETECTED"

    lines.append(f"  Canary Integrity : {canary_status}")
    lines.append(f"  Structure Totals : {len(dirs)} directories | {len(files)} files | {_format_bytes(total_size)}")
    lines.append("")
    lines.append(f"  {folder}")

    sorted_items = sorted(items, key=lambda x: x.get("path", "").lower())
    for item in sorted_items:
        rel = item.get("path", "")
        parts = [p for p in rel.split("/") if p]
        depth = max(0, len(parts) - 1)
        name = parts[-1] if parts else rel
        indent = "  " + ("|   " * depth) + "|-- "
        if item.get("kind") == "dir":
            lines.append(f"{indent}[DIR] {name}/")
        else:
            size_str = _format_bytes(item.get("size"))
            ext = item.get("ext") or "(none)"
            ent = item.get("entropy")
            ent_str = f"H={ent:.2f}" if isinstance(ent, (int, float)) else "H=--"
            flags = []
            if item.get("is_canary"):
                flags.append("CANARY")
            if ext in RANSOM_EXTENSIONS_SET:
                flags.append("RANSOM-EXT")
            if isinstance(ent, (int, float)) and ent >= 7.2 and ext not in COMPRESSED_EXTENSIONS_SET:
                flags.append("HIGH-ENTROPY")
            flag_str = f"  <{' | '.join(flags)}>" if flags else ""
            lines.append(f"{indent}{name}  ({size_str}, ext={ext}, {ent_str}){flag_str}")

    return "\n".join(lines)


def _render_shikikan_system_health(ctx):
    folder = ctx["monitored_folder"] or "Not selected"
    snap = ctx["snapshot"]
    items = snap.get("items") or []
    files = [i for i in items if i.get("kind") != "dir"]
    activities = ctx["activities"]
    agent_state = "ONLINE" if ctx["is_online"] else ("REVOKED / LOCKDOWN" if (not ctx["agent_enabled"] or ctx["lockdown_active"]) else "OFFLINE")

    entropies = [float(f["entropy"]) for f in files if isinstance(f.get("entropy"), (int, float))]
    if entropies:
        min_ent = min(entropies)
        avg_ent = sum(entropies) / len(entropies)
        max_ent = max(entropies)
    else:
        min_ent = avg_ent = max_ent = 0.0

    high_entropy_files = [
        f for f in files
        if isinstance(f.get("entropy"), (int, float))
        and float(f["entropy"]) >= 7.2
        and (f.get("ext") or "") not in COMPRESSED_EXTENSIONS_SET
    ]
    ransom_ext_files = [f for f in files if (f.get("ext") or "") in RANSOM_EXTENSIONS_SET]

    sev_rank = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}
    grouped = {}
    for act in activities:
        etype = (act.get("event_type") or "unknown").strip()
        sev = (act.get("severity") or "MEDIUM").upper()
        score = int(act.get("score") or 0)
        count_val = int(act.get("event_count") or 1)
        g_entry = grouped.setdefault(etype, {
            "occurrences": 0,
            "event_count": 0,
            "max_severity": "LOW",
            "max_score": 0,
            "latest_file": act.get("target_file") or "-",
            "latest_details": act.get("details") or "",
        })
        g_entry["occurrences"] += 1
        g_entry["event_count"] += count_val
        if sev_rank.get(sev, 0) > sev_rank.get(g_entry["max_severity"], 0):
            g_entry["max_severity"] = sev
        if score > g_entry["max_score"]:
            g_entry["max_score"] = score

    penalty = 0
    for act in activities[:50]:
        sev = (act.get("severity") or "MEDIUM").upper()
        if sev == "CRITICAL":
            penalty += 18
        elif sev == "HIGH":
            penalty += 10
        elif sev == "MEDIUM":
            penalty += 5
        else:
            penalty += 2
    penalty = min(penalty, 60)
    penalty += min(len(high_entropy_files) * 12, 24)
    penalty += min(len(ransom_ext_files) * 15, 30)
    if ctx["lockdown_active"]:
        penalty += 15
    if ctx["unresolved_alerts"] > 0:
        penalty += min(ctx["unresolved_alerts"] * 4, 16)

    safety_score = max(0, min(100, 100 - penalty))
    if safety_score >= 85:
        safety_tier = "SAFE (OPTIMAL INTEGRITY)"
    elif safety_score >= 60:
        safety_tier = "GUARDED (ELEVATED WATCH)"
    elif safety_score >= 35:
        safety_tier = "DEGRADED (ANOMALIES ACTIVE)"
    else:
        safety_tier = "CRITICAL (COMPROMISE RISK)"

    lines = [
        "SYSTEM HEALTH — MONITORED FOLDER TELEMETRY",
        "============================================================",
        f"  Monitored Folder : {folder}",
        f"  Agent Status     : {agent_state}",
        f"  System Lockdown  : {'ACTIVE' if ctx['lockdown_active'] else 'CLEAR'}",
        f"  Safety Score     : {safety_score}/100  [{safety_tier}]",
        "",
        "[1] ENTROPY COLLECTION",
        f"  Files Analyzed   : {len(files)} ({len(entropies)} entropy samples)",
        f"  Shannon Range    : Min={min_ent:.2f} | Avg={avg_ent:.2f} | Max={max_ent:.2f} (Scale: 0.00 - 8.00)",
        f"  Suspicious Files : {len(high_entropy_files)} high-entropy (>=7.20), {len(ransom_ext_files)} ransomware-ext",
    ]

    if files:
        sorted_files = sorted(
            files,
            key=lambda f: float(f["entropy"]) if isinstance(f.get("entropy"), (int, float)) else -1.0,
            reverse=True,
        )
        for f in sorted_files[:25]:
            ent = f.get("entropy")
            ent_val = float(ent) if isinstance(ent, (int, float)) else 0.0
            ext = f.get("ext") or ""
            if ext in RANSOM_EXTENSIONS_SET or (ent_val >= 7.2 and ext not in COMPRESSED_EXTENSIONS_SET):
                tag = "CRITICAL"
            elif ent_val >= 6.0:
                tag = "ELEVATED"
            else:
                tag = "NORMAL"
            lines.append(f"    - {f.get('path')} : {ent_val:.2f}/8.00 [{tag}]")
        if len(files) > 25:
            lines.append(f"    ... +{len(files) - 25} more files in folder")
    else:
        lines.append("    No file entropy samples captured yet.")

    lines.extend([
        "",
        "[2] ANOMALIES FOUND (BY TYPE)",
        f"  Total Events     : {len(activities)} logged ({len(grouped)} unique types) | Unresolved Alerts: {ctx['unresolved_alerts']}",
    ])

    if grouped:
        for etype, info in sorted(grouped.items(), key=lambda kv: (sev_rank.get(kv[1]["max_severity"], 0), kv[1]["occurrences"]), reverse=True):
            label = etype.replace("_", " ").upper()
            lines.append(
                f"    - {label} : {info['occurrences']} alert(s) | Severity={info['max_severity']} | PeakScore={info['max_score']}/100 | Target={info['latest_file']}"
            )
    else:
        lines.append("    No anomalous events detected for this monitored folder.")

    return "\n".join(lines)


@app.route('/api/beta/terminal', methods=['POST'])
@token_required
def beta_terminal():
    current_user = g.user
    user_id = current_user.get("user_id")
    beta_token = request.headers.get("X-Beta-Token")
    if not beta_token:
        return jsonify({"error": "Beta token required"}), 403

    try:
        decoded = jwt.decode(
            beta_token,
            os.getenv("JWT_SECRET"),
            algorithms=["HS256"]
        )
        tok_type = decoded.get("token_type")
        if tok_type and tok_type != "beta_access":
            return jsonify({"error": "Invalid Beta token scope"}), 403
        if not decoded.get("beta_access"):
            return jsonify({"error": "Invalid Beta token"}), 403
        if int(decoded.get("user_id") or -1) != int(user_id):
            return jsonify({"error": "Beta token does not match authenticated user"}), 403
    except Exception:
        return jsonify({"error": "Invalid Beta token"}), 403

    if not current_app.config.get("TESTING"):
        conn_chk = pool.get_connection()
        try:
            c_chk = conn_chk.cursor()
            c_chk.execute("SELECT role, shikikan_access FROM users WHERE id = %s", (user_id,))
            u_chk = c_chk.fetchone()
            c_chk.close()
            if not u_chk or (u_chk.get("role") != "admin" and not bool(u_chk.get("shikikan_access"))):
                return jsonify({"error": "Shiki-kan clearance revoked or not granted."}), 403
        finally:
            conn_chk.close()

    data = request.json or {}
    command = data.get("command", "").strip().lower()
    
    if command == "help":
        return jsonify({"output": (
            "Available Shiki-kan commands:\n"
            "  help          - Show available Shiki-kan commands\n"
            "  architecture  - Display internal structure of the monitored folder\n"
            "  status        - Show System Health (entropies, anomalies, safety score)\n"
            "  processes     - View limited core & FolderGuard process summary"
        )})
    elif command == "architecture":
        try:
            ctx = _load_shikikan_folder_context(user_id)
            return jsonify({"output": _render_shikikan_architecture(ctx)})
        except Exception as e:
            return jsonify({"error": str(e)}), 500
    elif command in ("status", "health", "system health"):
        try:
            ctx = _load_shikikan_folder_context(user_id)
            return jsonify({"output": _render_shikikan_system_health(ctx)})
        except Exception as e:
            return jsonify({"error": str(e)}), 500
    elif command == "processes":
        conn = pool.get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT process_name, description FROM process_whitelist ORDER BY id ASC LIMIT 4")
            processes = cursor.fetchall()
            last_seen = _active_detectors.get(user_id)
            agent_online = bool(last_seen and (datetime.now(timezone.utc) - last_seen).total_seconds() <= 30)
            monitored = _agent_folders.get(user_id) or "Not bound"
            out = "Limited Shiki-kan Processes (Top 4 Core + FolderGuard):\n"
            for p in processes:
                out += f"  - {p['process_name']} ({p['description']})\n"
            out += f"  - FolderGuard-Agent ({'ONLINE' if agent_online else 'STANDBY'} :: {monitored})\n"
            return jsonify({"output": out})
        except Exception as e:
            try: conn.rollback()
            except Exception: pass
            return jsonify({"error": str(e)}), 500
        finally:
            try: cursor.close()
            except: pass
            conn.close()
    else:
        return jsonify({"output": f"Command not found: {command}. Type 'help' for available commands."})


# =====================================================
# DETECTOR DOWNLOAD
# =====================================================

@app.route('/api/detector-download', methods=['GET'])
def detector_download():
    token = request.args.get("token")
    info = verify_detector_token(token)

    if not info:
        return jsonify({"error": "Invalid or expired detector token"}), 401

    buffer = io.BytesIO()
    detector_pkg_dir = Path(__file__).resolve().parent / "detector_package"
    backend_url = os.getenv("BACKEND_API_URL", request.url_root.rstrip("/"))

    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        # Dynamic user-scoped config (masked email to keep PII out of downloaded ZIP)
        client_config = {
            "api_base": backend_url,
            "user_id": info["user_id"],
            "token": token,
            "email": mask_email(info["email"])
        }
        zf.writestr("config.json", json.dumps(client_config, indent=2))

        # Include all Python modules from detector_package
        for py_file in detector_pkg_dir.glob("*.py"):
            zf.write(py_file, arcname=py_file.name)

        # Include requirements.txt
        req_txt = detector_pkg_dir / "requirements.txt"
        if req_txt.exists():
            zf.write(req_txt, arcname="requirements.txt")
        else:
            zf.writestr("requirements.txt", "watchdog>=4.0.0\nrequests>=2.31.0\n")

        # Include run.bat
        run_bat = detector_pkg_dir / "run.bat"
        if run_bat.exists():
            zf.write(run_bat, arcname="run.bat")
        else:
            zf.writestr("run.bat", "@echo off\r\necho Starting SelectShans FolderGuard...\r\nstart \"\" python gui.py\r\n")

    buffer.seek(0)

    return send_file(
        buffer,
        mimetype="application/zip",
        as_attachment=True,
        download_name="SelectShans-FolderGuard.zip"
    )


@app.route('/api/agent.ps1', methods=['GET'])
def serve_agent_ps1():
    token = request.args.get("token")
    info = verify_detector_token(token)
    if not info:
        return "# Error: Invalid or expired detector token. Log in to SelectShans SOC first.", 401, {'Content-Type': 'text/plain; charset=utf-8'}

    # Support external backend URL passed explicitly via query param or env var or request.url_root
    custom_server = request.args.get("server")
    if custom_server and custom_server.strip():
        validated_url = validate_agent_server_url(custom_server)
        if not validated_url:
            return "# Error: Invalid server URL parameter.", 400, {'Content-Type': 'text/plain; charset=utf-8'}
        backend_url = validated_url
    else:
        raw_default = os.getenv("BACKEND_API_URL", request.url_root.rstrip("/"))
        backend_url = validate_agent_server_url(raw_default) or "http://127.0.0.1:5000"

    predefined_folder = request.args.get("folder", "").strip()
    if any(ch in predefined_folder for ch in ['\r', '\n', ';', '|', '&', '$', '`', '"']):
        return "# Error: Invalid folder parameter.", 400, {'Content-Type': 'text/plain; charset=utf-8'}
    predefined_folder_escaped = predefined_folder.replace("`", "``").replace('"', '`"').replace("$", "`$")
    masked_operator = mask_email(info['email'])

    ps_script = f"""# ============================================================
# SelectShans FolderGuard - Endpoint Monitoring Agent
# ============================================================
$ErrorActionPreference = 'SilentlyContinue'
$ServerUrl = "{backend_url}".TrimEnd('/')
$DetectorToken = "{token}"
$PredefinedFolder = "{predefined_folder_escaped}"

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "   SelectShans FolderGuard - Endpoint Monitoring Agent      " -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "[*] Endpoint User ID: {info['user_id']} ({masked_operator})" -ForegroundColor Gray
Write-Host "[*] Target Server:    $ServerUrl" -ForegroundColor Gray

# Verify backend connectivity before starting
try {{
    $healthRes = Invoke-RestMethod -Uri "$ServerUrl/api/health" -Method Get -TimeoutSec 6
    if ($healthRes.status -eq "ok") {{
        Write-Host "[+] Backend API health check passed at $ServerUrl" -ForegroundColor Green
    }}
}} catch {{
    Write-Host "[!] Warning: Could not reach $ServerUrl/api/health. Retrying via localhost..." -ForegroundColor Yellow
}}

# ------------------------------------------------------------
# Step 1: Select Monitored Folder
# ------------------------------------------------------------
$WatchFolder = ""
if (-not [string]::IsNullOrWhiteSpace($PredefinedFolder) -and (Test-Path $PredefinedFolder)) {{
    $WatchFolder = (Resolve-Path $PredefinedFolder).Path
    Write-Host "[+] Monitoring specified folder: $WatchFolder" -ForegroundColor Green
}} else {{
    Write-Host ""
    Write-Host "------------------------------------------------------------" -ForegroundColor Yellow
    Write-Host " SELECT FOLDER TO MONITOR CONTINUOUSLY" -ForegroundColor Yellow
    Write-Host "------------------------------------------------------------" -ForegroundColor Yellow
    Write-Host "  * Press [ENTER] to open the Windows Folder Picker," -ForegroundColor Cyan
    Write-Host "  * OR paste the full folder path (e.g. D:\\DemoFolder):" -ForegroundColor Cyan
    $promptInput = Read-Host " Target Folder [ENTER for Picker]"

    if ([string]::IsNullOrWhiteSpace($promptInput)) {{
        try {{
            Add-Type -AssemblyName System.Windows.Forms
            $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
            $dialog.Description = "Select Folder to Monitor with SelectShans FolderGuard"
            $dialog.ShowNewFolderButton = $true
            $dialog.RootFolder = "MyComputer"
            $topForm = New-Object System.Windows.Forms.Form
            $topForm.TopMost = $true
            $res = $dialog.ShowDialog($topForm)
            if ($res -eq [System.Windows.Forms.DialogResult]::OK -and -not [string]::IsNullOrWhiteSpace($dialog.SelectedPath)) {{
                $WatchFolder = $dialog.SelectedPath
            }}
            $topForm.Dispose()
            $dialog.Dispose()
        }} catch {{
            Write-Host "[!] Graphical picker unavailable in this shell." -ForegroundColor Gray
        }}
    }} else {{
        $WatchFolder = $promptInput.Trim().Trim('"').Trim("'")
    }}

    if ([string]::IsNullOrWhiteSpace($WatchFolder)) {{
        $WatchFolder = [System.IO.Path]::Combine($env:USERPROFILE, "Documents")
        Write-Host "[*] Defaulting to: $WatchFolder" -ForegroundColor Gray
    }}
}}

if (-not (Test-Path $WatchFolder)) {{
    New-Item -ItemType Directory -Path $WatchFolder -Force | Out-Null
}}
$WatchFolder = (Resolve-Path $WatchFolder).Path
Write-Host "[+] Protected Folder: $WatchFolder" -ForegroundColor Green

$canaryName = ".selectshans_canary_decoy.xlsx"
$canaryPath = Join-Path $WatchFolder $canaryName

function Get-FileEntropy($path) {{
    try {{
        if (-not (Test-Path $path -PathType Leaf)) {{ return 0.0 }}
        $bytes = [System.IO.File]::ReadAllBytes($path)
        if ($bytes.Length -eq 0) {{ return 0.0 }}
        $sampleLen = [Math]::Min($bytes.Length, 65536)
        $counts = New-Object int[] 256
        for ($i = 0; $i -lt $sampleLen; $i++) {{
            $counts[$bytes[$i]]++
        }}
        $entropy = 0.0
        for ($b = 0; $b -lt 256; $b++) {{
            if ($counts[$b] -gt 0) {{
                $p = $counts[$b] / [double]$sampleLen
                $entropy -= $p * [Math]::Log($p, 2)
            }}
        }}
        return [Math]::Round($entropy, 2)
    }} catch {{
        return 0.0
    }}
}}

function Get-FolderSnapshot($RootFolder) {{
    $itemsList = [System.Collections.Generic.List[object]]::new()
    try {{
        $normRoot = $RootFolder.TrimEnd('\', '/')
        $entries = Get-ChildItem -Path $RootFolder -Recurse -Force -ErrorAction SilentlyContinue | Select-Object -First 200
        foreach ($entry in $entries) {{
            if ($entry.FullName.Length -le $normRoot.Length) {{ continue }}
            $rel = $entry.FullName.Substring($normRoot.Length).TrimStart('\', '/').Replace('\', '/')
            if ([string]::IsNullOrWhiteSpace($rel)) {{ continue }}
            if ($entry.PSIsContainer) {{
                $itemsList.Add(@{{
                    path = $rel
                    kind = "dir"
                    size = 0
                    ext = ""
                    entropy = $null
                    is_canary = $false
                }})
            }} else {{
                $fExt = [System.IO.Path]::GetExtension($entry.Name).ToLower()
                $fEnt = Get-FileEntropy $entry.FullName
                $itemsList.Add(@{{
                    path = $rel
                    kind = "file"
                    size = [long]$entry.Length
                    ext = $fExt
                    entropy = $fEnt
                    is_canary = ($entry.Name -eq $canaryName)
                }})
            }}
        }}
    }} catch {{ }}
    return @{{
        root = $RootFolder
        captured_at = ([datetime]::UtcNow.ToString("o"))
        items = @($itemsList.ToArray())
    }}
}}

# ------------------------------------------------------------
# Step 2: Deploy Canary Decoy File
# ------------------------------------------------------------
try {{
    [System.IO.File]::WriteAllText($canaryPath, "SELECTSHANS_CANARY_INTEGRITY_CHECK_DO_NOT_MODIFY")
    Write-Host "[+] Canary decoy armed: $canaryPath" -ForegroundColor Green
}} catch {{
    Write-Host "[!] Could not deploy canary in $WatchFolder" -ForegroundColor Yellow
}}

# ------------------------------------------------------------
# Step 3: Re-authorize & Handshake Ping with Folder Snapshot
# ------------------------------------------------------------
try {{
    $initialSnapshot = Get-FolderSnapshot $WatchFolder
    $pingJson = @{{ token = $DetectorToken; folder = $WatchFolder; authorize = $true; snapshot = $initialSnapshot }} | ConvertTo-Json -Depth 6 -Compress
    $res = Invoke-RestMethod -Uri "$ServerUrl/api/detector/ping" -Method Post -Body $pingJson -ContentType "application/json" -TimeoutSec 10
    if ($res.status -eq "pong") {{
        Write-Host "[+] Connected to SOC Backend ($ServerUrl). Telemetry ACTIVE ($($initialSnapshot.items.Count) items indexed)." -ForegroundColor Green
    }}
}} catch {{
    Write-Host "[!] Error reaching $ServerUrl/api/detector/ping: $($_.Exception.Message)" -ForegroundColor Red
}}

# ------------------------------------------------------------
# Step 4: Thread-Safe FileSystemWatcher + ConcurrentQueue
# ------------------------------------------------------------
$eventQueue = [System.Collections.Concurrent.ConcurrentQueue[psobject]]::new()
$fsw = New-Object System.IO.FileSystemWatcher
$fsw.Path = $WatchFolder
$fsw.IncludeSubdirectories = $true
$fsw.InternalBufferSize = 65536
$fsw.NotifyFilter = [System.IO.NotifyFilters]::FileName -bor [System.IO.NotifyFilters]::LastWrite -bor [System.IO.NotifyFilters]::Size
$fsw.EnableRaisingEvents = $true

$onRenamed = Register-ObjectEvent $fsw Renamed -MessageData $eventQueue -Action {{
    $q = $Event.MessageData
    $q.Enqueue([PSCustomObject]@{{
        Kind = "Renamed"
        FullPath = $Event.SourceEventArgs.FullPath
        OldPath = $Event.SourceEventArgs.OldFullPath
        Time = [datetime]::UtcNow
    }})
}}
$onCreated = Register-ObjectEvent $fsw Created -MessageData $eventQueue -Action {{
    $q = $Event.MessageData
    $q.Enqueue([PSCustomObject]@{{
        Kind = "Created"
        FullPath = $Event.SourceEventArgs.FullPath
        OldPath = ""
        Time = [datetime]::UtcNow
    }})
}}
$onChanged = Register-ObjectEvent $fsw Changed -MessageData $eventQueue -Action {{
    $q = $Event.MessageData
    $q.Enqueue([PSCustomObject]@{{
        Kind = "Changed"
        FullPath = $Event.SourceEventArgs.FullPath
        OldPath = ""
        Time = [datetime]::UtcNow
    }})
}}
$onDeleted = Register-ObjectEvent $fsw Deleted -MessageData $eventQueue -Action {{
    $q = $Event.MessageData
    $q.Enqueue([PSCustomObject]@{{
        Kind = "Deleted"
        FullPath = $Event.SourceEventArgs.FullPath
        OldPath = ""
        Time = [datetime]::UtcNow
    }})
}}

$ransomExtensions = @(".locked", ".crypto", ".enc", ".crypt", ".wnry", ".vault", ".crypted", ".ransom", ".locky", ".cerber", ".zepto", ".ryuk", ".blackcat", ".darkside")
$compressedExtensions = @(".zip", ".gz", ".7z", ".rar", ".png", ".jpg", ".jpeg", ".mp4", ".pdf", ".docx", ".xlsx")
$renameTimes = [System.Collections.Generic.List[datetime]]::new()
$writeTimes = [System.Collections.Generic.List[datetime]]::new()
$deleteTimes = [System.Collections.Generic.List[datetime]]::new()
$lastAlertByKey = @{{}}

function Send-SecurityAlert($EventType, $TargetFile, $Severity, $Score, $Details, $EventCount) {{
    $key = "$EventType|$TargetFile"
    $now = [datetime]::UtcNow
    if ($lastAlertByKey.ContainsKey($key) -and ($now - $lastAlertByKey[$key]).TotalSeconds -lt 4) {{
        return
    }}
    $lastAlertByKey[$key] = $now
    try {{
        $payload = @{{
            token = $DetectorToken
            activities = @(
                @{{
                    event_type = $EventType
                    directory = $WatchFolder
                    target_file = $TargetFile
                    severity = $Severity
                    score = $Score
                    detector_id = "ps-endpoint-agent"
                    hostname = $env:COMPUTERNAME
                    event_count = $EventCount
                    action_taken = "Flagged & Streamed to SOC Console"
                    process_name = "FolderGuard-Agent"
                    details = $Details
                }}
            )
        }} | ConvertTo-Json -Depth 5
        Invoke-RestMethod -Uri "$ServerUrl/api/detector/sync-activities" -Method Post -Body $payload -ContentType "application/json" -TimeoutSec 6 | Out-Null
        Write-Host "[ALERT STREAMED] $Severity ($Score/100) - $EventType on $TargetFile :: $Details" -ForegroundColor Red
    }} catch {{
        Write-Host "[!] Failed to stream alert to $ServerUrl : $($_.Exception.Message)" -ForegroundColor Yellow
    }}
}}

Write-Host ""
Write-Host "[*] Monitoring '$WatchFolder' continuously (press Ctrl+C or revoke from Dashboard to stop)." -ForegroundColor Cyan

$tick = 0
try {{
    while ($true) {{
        $item = $null
        $hadEvents = $false
        while ($eventQueue.TryDequeue([ref]$item)) {{
            $hadEvents = $true
            $fullPath = $item.FullPath
            $oldPath = $item.OldPath
            $fileName = [System.IO.Path]::GetFileName($fullPath)
            $ext = [System.IO.Path]::GetExtension($fullPath).ToLower()
            $now = $item.Time

            if (($fullPath -like "*$canaryName*") -or ($oldPath -like "*$canaryName*")) {{
                Send-SecurityAlert "canary_tamper" $canaryName "CRITICAL" 95 "Canary decoy file tampered ($($item.Kind))" 1
                continue
            }}

            if ($item.Kind -eq "Renamed") {{
                if ($ransomExtensions -contains $ext) {{
                    Send-SecurityAlert "ransomware_extension_rename" $fileName "CRITICAL" 95 "File renamed with ransomware extension '$ext'" 1
                }}
                $renameTimes.Add($now)
                $renameTimes.RemoveAll([Predicate[datetime]]{{ param($t) ($now - $t).TotalSeconds -gt 5 }}) | Out-Null
                if ($renameTimes.Count -ge 3) {{
                    Send-SecurityAlert "mass_rename" $fileName "HIGH" 80 "Rapid file renaming burst: $($renameTimes.Count) files in 5s" $renameTimes.Count
                    $renameTimes.Clear()
                }}
            }}
            elseif ($item.Kind -eq "Created" -or $item.Kind -eq "Changed") {{
                if ($ransomExtensions -contains $ext) {{
                    Send-SecurityAlert "ransomware_extension_rename" $fileName "CRITICAL" 95 "Ransomware extension '$ext' written on disk" 1
                }} elseif (-not ($compressedExtensions -contains $ext)) {{
                    $ent = Get-FileEntropy $fullPath
                    if ($ent -ge 7.2) {{
                        Send-SecurityAlert "entropy_surge" $fileName "CRITICAL" 90 "High Shannon entropy ($ent / 8.00) indicates encryption in $fileName" 1
                    }}
                }}
                $writeTimes.Add($now)
                $writeTimes.RemoveAll([Predicate[datetime]]{{ param($t) ($now - $t).TotalSeconds -gt 5 }}) | Out-Null
                if ($writeTimes.Count -ge 5) {{
                    Send-SecurityAlert "mass_modification" $fileName "HIGH" 75 "Rapid file modification burst: $($writeTimes.Count) writes in 5s" $writeTimes.Count
                    $writeTimes.Clear()
                }}
            }}
            elseif ($item.Kind -eq "Deleted") {{
                $deleteTimes.Add($now)
                $deleteTimes.RemoveAll([Predicate[datetime]]{{ param($t) ($now - $t).TotalSeconds -gt 5 }}) | Out-Null
                if ($deleteTimes.Count -ge 4) {{
                    Send-SecurityAlert "mass_deletion" $fileName "HIGH" 75 "Rapid file deletion burst: $($deleteTimes.Count) deletes in 5s" $deleteTimes.Count
                    $deleteTimes.Clear()
                }}
            }}
        }}

        Start-Sleep -Milliseconds 250
        $tick++
        if ($hadEvents -and $tick -lt 18) {{
            $tick = 18
        }}
        if ($tick -ge 20) {{
            $tick = 0
            try {{
                $snap = Get-FolderSnapshot $WatchFolder
                $pingJson = @{{ token = $DetectorToken; folder = $WatchFolder; snapshot = $snap }} | ConvertTo-Json -Depth 6 -Compress
                $pingRes = Invoke-RestMethod -Uri "$ServerUrl/api/detector/ping" -Method Post -Body $pingJson -ContentType "application/json" -TimeoutSec 8
                if ($pingRes.enabled -eq $false) {{
                    Write-Host "`n[!] Agent permission was revoked or System Lockdown activated from Dashboard. Stopping agent." -ForegroundColor Yellow
                    break
                }}
            }} catch {{ }}
        }}
    }}
}} finally {{
    Write-Host "`n[*] Stopping FolderGuard Agent..." -ForegroundColor Yellow
    Unregister-Event -SourceIdentifier $onRenamed.Name -ErrorAction SilentlyContinue
    Unregister-Event -SourceIdentifier $onCreated.Name -ErrorAction SilentlyContinue
    Unregister-Event -SourceIdentifier $onChanged.Name -ErrorAction SilentlyContinue
    Unregister-Event -SourceIdentifier $onDeleted.Name -ErrorAction SilentlyContinue
    $fsw.Dispose()
    if (Test-Path $canaryPath) {{ Remove-Item $canaryPath -Force -ErrorAction SilentlyContinue }}
    Write-Host "[+] Canary disarmed. Agent stopped cleanly." -ForegroundColor Gray
}}
"""
    return ps_script, 200, {'Content-Type': 'text/plain; charset=utf-8'}



# =====================================================
# DETECTOR LOG RECEIVER
# =====================================================

@app.route('/api/detector/log', methods=['POST'])
def detector_log():
    data = request.get_json()
    info = verify_detector_token(data.get("token"))

    if not info:
        return jsonify({"error": "Invalid token"}), 401

    user_id = info["user_id"]
    user_email = info["email"]
    _active_detectors[user_id] = datetime.now(timezone.utc)

    event_type = data.get("event_type")
    directory = data.get("details", {}).get("directory")
    count = data.get("details", {}).get("count")

    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO detector_logs (user_id, event_type, directory, event_count)
            VALUES (%s, %s, %s, %s)
            RETURNING id
        """, (user_id, event_type, directory, count))
        _ = cursor.fetchone()

        if event_type == "mass_rename":
            cursor.execute("""
                INSERT INTO alerts (user_id, severity, process_name, pid, trigger_reason, action_taken, resolved)
                VALUES (%s, 'CRITICAL', 'FolderGuard Agent', %s, %s, 'Process Flagged & Security Alert Dispatched', FALSE)
                RETURNING id
            """, (user_id, count, f"Mass rename in {directory}"))
            _ = cursor.fetchone()

        conn.commit()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": str(e)}), 500
    finally:
        cursor.close()
        conn.close()

    print("Event stored:", event_type)

    # 🔥 CRITICAL EMAIL TRIGGER
    if event_type == "mass_rename":

        print("Triggering email to:", mask_email(user_email))

        success = send_email_safe(
            user_email,
            "⚠ SelectShans ALERT: Mass File Rename Detected",
            f"""
SelectShans detected suspicious file renaming activity.

Directory: {directory}
Files Renamed: {count}

This may indicate ransomware behavior.

Recommended Actions:
• Disconnect from internet
• Stop suspicious processes
• Run full system scan

Stay Secure,
SelectShans Engine
"""
        )
        if not success:
            return jsonify({"status": "event stored", "email_alert": "failed"}), 207

    return jsonify({"status": "event stored"}), 200


@app.route('/api/detector/sync-activities', methods=['POST'])
def detector_sync_activities():
    data = request.get_json() or {}
    token = data.get("token")
    info = verify_detector_token(token)

    if not info:
        return jsonify({"error": "Invalid token"}), 401

    user_id = info["user_id"]
    user_email = info["email"]
    _active_detectors[user_id] = datetime.now(timezone.utc)

    activities = data.get("activities", [])
    if not isinstance(activities, list):
        return jsonify({"error": "activities must be a list"}), 400

    # Cap incoming activities array to a maximum of 100 items
    activities = activities[:100]

    conn = pool.get_connection()
    cursor = conn.cursor()

    synced_count = 0
    critical_found = False
    last_event_msg = ""

    try:
        for act in activities:
            event_type = act.get("event_type", "anomalous_activity")
            directory = act.get("directory", "User Monitored Folder")
            target_file = act.get("target_file", "")
            severity = act.get("severity", "MEDIUM")
            score = act.get("score", 0)
            detector_id = act.get("detector_id", "unknown")
            hostname = act.get("hostname", "unknown")
            event_count = act.get("event_count", 1)
            action_taken = act.get("action_taken", "Marked & Logged by FolderGuard")
            process_name = act.get("process_name", "FolderGuard Agent")
            details = act.get("details", "")

            cursor.execute("""
                INSERT INTO detector_activities (user_id, event_type, directory, target_file, severity, score, detector_id, hostname, event_count, action_taken, process_name, details)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (user_id, event_type, directory, target_file, severity, score, detector_id, hostname, event_count, action_taken, process_name, details))
            _ = cursor.fetchone()
            
            synced_count += 1
            
            if severity in ["HIGH", "CRITICAL"] or event_type in ["mass_rename", "canary_breach", "canary_tamper", "entropy_surge", "ransomware_extension_rename"]:
                critical_found = True
                last_event_msg = f"{event_type.replace('_', ' ').title()} in {directory} ({target_file or 'Multiple files'})"
                trigger_reason = f"Anomalous behavior: {last_event_msg}"
                if details:
                    trigger_reason = f"{last_event_msg} | {details[:160]}"
                
                cursor.execute("""
                    INSERT INTO alerts (user_id, severity, process_name, pid, trigger_reason, action_taken, resolved)
                    VALUES (%s, %s, %s, %s, %s, %s, FALSE)
                    RETURNING id
                """, (user_id, severity, process_name, event_count, trigger_reason, action_taken))
                _ = cursor.fetchone()

        conn.commit()
    except Exception as e:
        print("Error syncing detector activities:", e)
        conn.rollback()
        return jsonify({"error": str(e)}), 500
    finally:
        cursor.close()
        conn.close()

    # 🔥 TRIGGER WEBSITE EMAIL TO USER IF CRITICAL ANOMALOUS ACTIVITY WAS SYNCED
    if critical_found:
        print(f"Triggering website email notification to {mask_email(user_email)} for synced anomalous activity...")
        send_email_safe(
            user_email,
            "[ALERT] SelectShans: Anomalous Activity Detected in Monitored Folder",
            f"""
SelectShans FolderGuard Agent detected anomalous activities on your host machine.

Monitored Folder: {activities[0].get('directory') if activities else 'User Folder'}
Event Summary: {last_event_msg}
Total Anomalous Events Logged: {synced_count}

Action Executed: Marked in website anomalous activity list & logged in SOC console.

Please log into the SelectShans website dashboard to inspect the internal activity list and verify host security.

Stay Secure,
SelectShans Engine
"""
        )

    return jsonify({"status": "activities synced", "synced_count": synced_count}), 200


@app.route('/api/detector/activities', methods=['GET'])
@token_required
def get_detector_activities():
    current_user_id = g.user['user_id']
    is_admin = g.user.get('role') == 'admin'
    target_user_id = request.args.get("user_id", type=int)

    # Restrict user_id query so non-admins can only query their own telemetry
    if not is_admin or not target_user_id:
        target_user_id = current_user_id

    conn = pool.get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT id, event_type, directory, target_file, severity, score, detector_id, hostname, event_count, action_taken, process_name, details, created_at
            FROM detector_activities
            WHERE user_id = %s
            ORDER BY created_at DESC LIMIT 100
        """, (target_user_id,))
        rows = cursor.fetchall()
        for r in rows:
            if r.get("created_at"):
                r["created_at"] = r["created_at"].isoformat()
        return jsonify(rows), 200
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        print("Error fetching detector activities:", e)
        return jsonify({"error": str(e)}), 500
    finally:
        cursor.close()
        conn.close()


_agent_folders = {}  # user_id -> monitored folder path
_folder_snapshots = {}  # user_id -> latest folder architecture & entropy snapshot


def _sanitize_folder_snapshot(raw_snapshot):
    if not isinstance(raw_snapshot, dict):
        return None
    raw_items = raw_snapshot.get("items")
    if not isinstance(raw_items, list):
        return None
    items = []
    for entry in raw_items[:250]:
        if not isinstance(entry, dict):
            continue
        rel_path = str(entry.get("path") or "").strip().replace("\\", "/")
        if not rel_path:
            continue
        kind = "dir" if str(entry.get("kind") or "").lower() == "dir" else "file"
        ent_val = entry.get("entropy")
        try:
            entropy = round(float(ent_val), 2) if ent_val is not None and kind == "file" else None
        except (TypeError, ValueError):
            entropy = None
        try:
            size = int(entry.get("size") or 0) if kind == "file" else 0
        except (TypeError, ValueError):
            size = 0
        items.append({
            "path": rel_path,
            "kind": kind,
            "size": size,
            "ext": str(entry.get("ext") or "").lower(),
            "entropy": entropy,
            "is_canary": bool(entry.get("is_canary")),
        })
    return {
        "root": str(raw_snapshot.get("root") or "").strip(),
        "captured_at": str(raw_snapshot.get("captured_at") or datetime.now(timezone.utc).isoformat()),
        "items": items,
    }


@app.route('/api/detector/ping', methods=['POST'])
def detector_ping():
    data = request.get_json() or {}
    token = data.get("token")
    info = verify_detector_token(token)

    if not info:
        return jsonify({"error": "Invalid token"}), 401

    user_id = info["user_id"]
    folder = (data.get("folder") or "").strip()
    authorize = bool(data.get("authorize"))
    snapshot = _sanitize_folder_snapshot(data.get("snapshot"))

    if folder:
        _agent_folders[user_id] = folder
    if snapshot is not None:
        if not snapshot.get("root") and folder:
            snapshot["root"] = folder
        _folder_snapshots[user_id] = snapshot

    snapshot_json = json.dumps(snapshot) if snapshot is not None else None

    agent_enabled = True
    lockdown_active = False
    try:
        conn = pool.get_connection()
        try:
            cursor = conn.cursor()
            if authorize:
                # Never allow an unverified endpoint ping to override an OTP-locked system lockdown
                if snapshot_json is not None:
                    cursor.execute(
                        "UPDATE users SET agent_enabled = CASE WHEN COALESCE(lockdown_active, FALSE) THEN FALSE ELSE TRUE END, monitored_folder = COALESCE(NULLIF(%s, ''), monitored_folder), folder_snapshot = %s::jsonb WHERE id = %s",
                        (folder, snapshot_json, user_id)
                    )
                else:
                    cursor.execute(
                        "UPDATE users SET agent_enabled = CASE WHEN COALESCE(lockdown_active, FALSE) THEN FALSE ELSE TRUE END, monitored_folder = COALESCE(NULLIF(%s, ''), monitored_folder) WHERE id = %s",
                        (folder, user_id)
                    )
                conn.commit()
            elif folder or snapshot_json is not None:
                if snapshot_json is not None:
                    cursor.execute(
                        "UPDATE users SET monitored_folder = COALESCE(NULLIF(%s, ''), monitored_folder), folder_snapshot = %s::jsonb WHERE id = %s",
                        (folder, snapshot_json, user_id)
                    )
                else:
                    cursor.execute(
                        "UPDATE users SET monitored_folder = %s WHERE id = %s AND (monitored_folder IS DISTINCT FROM %s)",
                        (folder, user_id, folder)
                    )
                conn.commit()
            cursor.execute("SELECT agent_enabled, lockdown_active, monitored_folder FROM users WHERE id = %s", (user_id,))
            row = cursor.fetchone()
            if row:
                agent_enabled = bool(row.get("agent_enabled", True)) and not bool(row.get("lockdown_active", False))
                lockdown_active = bool(row.get("lockdown_active", False))
                if not folder and row.get("monitored_folder"):
                    _agent_folders[user_id] = row["monitored_folder"]
            cursor.close()
        except Exception:
            try: conn.rollback()
            except Exception: pass
        finally:
            conn.close()
    except Exception:
        pass

    if agent_enabled:
        _active_detectors[user_id] = datetime.now(timezone.utc)
    else:
        _active_detectors.pop(user_id, None)

    return jsonify({
        "status": "pong",
        "active": agent_enabled,
        "enabled": agent_enabled,
        "lockdown_active": lockdown_active,
        "monitored_folder": _agent_folders.get(user_id, ""),
        "snapshot_items": len(snapshot["items"]) if snapshot is not None else len((_folder_snapshots.get(user_id) or {}).get("items", []))
    }), 200


@app.route('/api/detector/status', methods=['GET'])
@token_required
def detector_status():
    current_user_id = g.user['user_id']
    is_admin = g.user.get('role') == 'admin'
    target_user_id = request.args.get("user_id", type=int)

    # Restrict user_id query so non-admins can only query their own detector status
    if not is_admin or not target_user_id:
        target_user_id = current_user_id

    agent_enabled = True
    monitored_folder = _agent_folders.get(target_user_id, "")
    try:
        conn = pool.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT agent_enabled, lockdown_active, monitored_folder FROM users WHERE id = %s", (target_user_id,))
            row = cursor.fetchone()
            if row:
                agent_enabled = bool(row.get("agent_enabled", True)) and not bool(row.get("lockdown_active", False))
                if row.get("monitored_folder"):
                    monitored_folder = row["monitored_folder"]
            cursor.close()
        except Exception:
            try: conn.rollback()
            except Exception: pass
        finally:
            conn.close()
    except Exception:
        pass

    last_ping = _active_detectors.get(target_user_id)
    is_active = bool(last_ping and agent_enabled and (datetime.now(timezone.utc) - last_ping).total_seconds() < 15)
    return jsonify({
        "active": is_active,
        "agent_enabled": agent_enabled,
        "monitored_folder": monitored_folder,
    }), 200


@app.route('/api/detector/stop-agent', methods=['POST'])
@token_required
def stop_detector_agent():
    user_id = g.user['user_id']
    _active_detectors.pop(user_id, None)
    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET agent_enabled = FALSE WHERE id = %s", (user_id,))
        cursor.execute(
            "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
            (user_id, "AGENT_PERMISSION_REVOKED", "User revoked endpoint folder monitoring permission", request.remote_addr)
        )
        conn.commit()
        cursor.close()
        return jsonify({"status": "stopped", "agent_enabled": False}), 200
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@app.route('/api/detector/authorize-agent', methods=['POST'])
@token_required
def authorize_detector_agent():
    user_id = g.user['user_id']
    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET agent_enabled = TRUE, lockdown_active = FALSE WHERE id = %s", (user_id,))
        cursor.execute(
            "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
            (user_id, "AGENT_PERMISSION_GRANTED", "User re-authorized endpoint folder monitoring agent", request.remote_addr)
        )
        conn.commit()
        cursor.close()
        return jsonify({"status": "authorized", "agent_enabled": True}), 200
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


# =====================================================
# MULTI-MODULE EMAIL OTP VERIFICATION & REAL-TIME SHIELD / SOAR / ENCRYPTION LAB
# =====================================================

_VALID_ACTION_OTP_TYPES = {"active_shield", "manual_lockdown", "soar_panel", "learn_hub"}


@app.route('/api/otp/action/request', methods=['POST'])
@token_required
def request_action_otp():
    user_id = g.user['user_id']
    if not rate_limiter.allow("action_otp_req", str(user_id), limit=8, window_seconds=300):
        return jsonify({"error": "Too many OTP requests. Please wait a few minutes."}), 429

    data = request.json or {}
    action_type = (data.get("action_type") or "").strip().lower()
    if action_type not in _VALID_ACTION_OTP_TYPES:
        return jsonify({"error": "Unsupported OTP action type"}), 400

    otp = ''.join(secrets.choice("0123456789") for _ in range(6))

    conn = pool.get_connection()
    try:
        email = _resolve_user_email(conn, user_id, g.user)
        if not email:
            return jsonify({"error": "User email not configured"}), 400
        store_auth_challenge(conn, email, f"action_{action_type}", otp, action_type, expiry_minutes=5)
    finally:
        conn.close()

    masked_mail = mask_email(email)
    label = action_type.replace("_", " ").title()
    html_body = f"""
    <div style="background:#0f172a;color:#f8fafc;font-family:sans-serif;padding:28px;border:2px solid #2563eb;border-radius:8px;max-width:520px;margin:0 auto;text-align:center;">
      <h2 style="color:#38bdf8;margin-top:0;">SelectShans Security Verification</h2>
      <p>Verification requested for: <strong>{html.escape(label)}</strong></p>
      <div style="background:#1e293b;border:1px dashed #38bdf8;padding:16px;margin:18px 0;border-radius:6px;">
        <div style="font-size:12px;color:#94a3b8;">ONE-TIME PASSWORD (OTP)</div>
        <div style="font-size:32px;font-weight:bold;letter-spacing:6px;color:#ffffff;">{otp}</div>
      </div>
      <p style="font-size:12px;color:#94a3b8;">Valid for 5 minutes. Do not share this code.</p>
    </div>
    """

    handled_ok, delivered_remotely = send_email_with_delivery_info(
        email,
        f"SelectShans OTP: {label}",
        f"Your SelectShans verification OTP for {label} is: {otp}\nValid for 5 minutes.",
        html_body=html_body
    )
    if not handled_ok or (not delivered_remotely and not _allow_dev_otp_response() and os.getenv("APP_ENV", APP_ENV).lower() == "production"):
        return jsonify({"error": "Failed to send verification OTP email."}), 503

    resp = {
        "pending": True,
        "action_type": action_type,
        "email": masked_mail,
        "message": f"OTP sent to {masked_mail} for {label}."
    }
    if not delivered_remotely and _allow_dev_otp_response():
        resp.update({
            "dev_otp": otp,
            "notice": "Explicit dev OTP fallback enabled."
        })
    return jsonify(resp), 200


@app.route('/api/otp/action/verify', methods=['POST'])
@token_required
def verify_action_otp():
    user_id = g.user['user_id']
    if not rate_limiter.allow("action_otp_verify", str(user_id), limit=15, window_seconds=300):
        return jsonify({"error": "Too many verification attempts"}), 429

    data = request.json or {}
    action_type = (data.get("action_type") or "").strip().lower()
    candidate_otp = str(data.get("otp") or "").strip()
    if action_type not in _VALID_ACTION_OTP_TYPES:
        return jsonify({"error": "Unsupported OTP action type"}), 400

    conn = pool.get_connection()
    try:
        email = _resolve_user_email(conn, user_id, g.user)
        is_valid, err_msg, status_code = verify_auth_challenge(conn, email, f"action_{action_type}", candidate_otp, action_type)
        if not is_valid:
            return jsonify({"error": err_msg}), status_code

        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
            (user_id, f"OTP_VERIFIED_{action_type.upper()}", f"Email OTP verified for {action_type}", request.remote_addr)
        )
        conn.commit()
        cursor.close()
    finally:
        conn.close()

    action_token = jwt.encode(
        {
            "token_type": "action_otp",
            "user_id": user_id,
            "action_type": action_type,
            "jti": secrets.token_hex(8),
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        },
        JWT_SECRET,
        algorithm="HS256"
    )
    return jsonify({"verified": True, "action_type": action_type, "action_token": action_token}), 200


@app.route('/api/learn/topics', methods=['GET'])
@token_required
def get_learn_topics():
    user_id = g.user['user_id']
    action_token = request.headers.get("X-Action-Token", "")
    if not verify_scoped_action_token(action_token, "learn_hub", user_id, JWT_SECRET):
        return jsonify({"error": "Email OTP verification (learn_hub) is required to access architecture details."}), 403
    return jsonify({
        "authorized": True,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "protection": "Enforced via server-side HMAC-SHA256 action_otp JWT"
    }), 200


@app.route('/api/shield/status', methods=['GET'])
@token_required
def get_shield_status():
    user_id = g.user['user_id']
    action_token = request.headers.get("X-Action-Token", "")
    if not verify_scoped_action_token(action_token, "active_shield", user_id, JWT_SECRET):
        return jsonify({"error": "Email OTP verification (active_shield) is required."}), 403

    last_ping = _active_detectors.get(user_id)
    agent_online = bool(last_ping and (datetime.now(timezone.utc) - last_ping).total_seconds() < 15)

    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT agent_enabled, lockdown_active, monitored_folder FROM users WHERE id = %s", (user_id,))
        u_row = cursor.fetchone() or {}
        lockdown_active = bool(u_row.get("lockdown_active", False))
        agent_enabled = bool(u_row.get("agent_enabled", True))
        monitored_folder = u_row.get("monitored_folder") or _agent_folders.get(user_id, "")

        cursor.execute("SELECT COUNT(*) as cnt FROM alerts WHERE resolved = FALSE AND (user_id = %s OR user_id IS NULL)", (user_id,))
        unresolved_alerts = (cursor.fetchone() or {}).get("cnt", 0)

        cursor.execute(
            "SELECT COUNT(*) as cnt FROM detector_activities WHERE user_id = %s AND severity IN ('HIGH', 'CRITICAL')",
            (user_id,)
        )
        blocked_count = (cursor.fetchone() or {}).get("cnt", 0)

        cursor.execute(
            """
            SELECT id, event_type, directory, target_file, severity, details, created_at
            FROM detector_activities
            WHERE user_id = %s
            ORDER BY created_at DESC
            LIMIT 10
            """,
            (user_id,)
        )
        recent_activities = cursor.fetchall() or []
        cursor.close()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()

    honeypots = []
    canary_breached = any("canary" in (a.get("event_type") or "").lower() for a in recent_activities)
    if monitored_folder:
        clean_folder = monitored_folder.rstrip("/\\")
        canary_file = f"{clean_folder}\\.selectshans_canary_decoy.xlsx"
        honeypots.append({
            "path": canary_file,
            "status": "TAMPER DETECTED" if canary_breached else ("ARMED & WATCHED" if agent_online else "DEPLOYED (AGENT OFFLINE)"),
            "secure": not canary_breached,
        })
    for act in recent_activities:
        if "canary" in (act.get("event_type") or "").lower():
            honeypots.append({
                "path": f"{act.get('directory', '')}/{act.get('target_file', 'canary')}",
                "status": f"{act.get('severity', 'CRITICAL')} BREACH",
                "secure": False,
                "timestamp": act["created_at"].isoformat() if act.get("created_at") else None,
            })

    honeypots_active = (1 if (monitored_folder and agent_online and agent_enabled and not lockdown_active) else 0)
    return jsonify({
        "agent_online": agent_online and agent_enabled and not lockdown_active,
        "agent_enabled": agent_enabled,
        "lockdown_active": lockdown_active,
        "monitored_folder": monitored_folder,
        "honeypots_active": honeypots_active,
        "threats_flagged": blocked_count + unresolved_alerts,
        "unresolved_alerts": unresolved_alerts,
        "honeypots": honeypots,
    }), 200


@app.route('/api/shield/lockdown', methods=['POST'])
@token_required
def toggle_manual_lockdown():
    user_id = g.user['user_id']
    if not rate_limiter.allow("shield_lockdown", str(user_id), limit=6, window_seconds=300):
        return jsonify({"error": "Too many lockdown attempts"}), 429

    data = request.json or {}
    activate = bool(data.get("activate", True))
    candidate_otp = str(data.get("otp") or "").strip()
    if not candidate_otp:
        return jsonify({"error": "OTP verification is required for Manual System Lockdown."}), 400

    conn = pool.get_connection()
    try:
        email = _resolve_user_email(conn, user_id, g.user)
        is_valid, err_msg, status_code = verify_auth_challenge(conn, email, "action_manual_lockdown", candidate_otp, "manual_lockdown")
        if not is_valid:
            return jsonify({"error": err_msg}), status_code

        cursor = conn.cursor()
        if activate:
            _active_detectors.pop(user_id, None)
            cursor.execute("UPDATE users SET lockdown_active = TRUE, agent_enabled = FALSE, detector_token_version = COALESCE(detector_token_version, 1) + 1 WHERE id = %s", (user_id,))
            cursor.execute(
                """
                INSERT INTO alerts (user_id, severity, process_name, pid, trigger_reason, action_taken, resolved)
                VALUES (%s, 'CRITICAL', 'SOC Active Shield', 0, %s, 'Manual System Lockdown Activated — Endpoint Isolated', FALSE)
                """,
                (user_id, f"Manual System Lockdown triggered by {g.user['username']}",)
            )
            cursor.execute(
                "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
                (user_id, "MANUAL_LOCKDOWN_ACTIVATED", "System lockdown engaged after OTP verification", request.remote_addr)
            )
        else:
            cursor.execute("UPDATE users SET lockdown_active = FALSE, agent_enabled = TRUE WHERE id = %s", (user_id,))
            cursor.execute(
                "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
                (user_id, "MANUAL_LOCKDOWN_DEACTIVATED", "System lockdown released after OTP verification", request.remote_addr)
            )
        conn.commit()
        cursor.close()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": "Lockdown transition failed"}), 500
    finally:
        conn.close()

    send_email_safe(
        email,
        "SelectShans Alert: System Lockdown " + ("ACTIVATED" if activate else "RELEASED"),
        f"Manual System Lockdown was {'ACTIVATED' if activate else 'DEACTIVATED'} for {g.user['username']}."
    )
    return jsonify({"lockdown_active": activate, "agent_enabled": not activate}), 200


@app.route('/api/encryption-lab/generate-key', methods=['POST'])
@token_required
def encryption_lab_generate_key():
    user_id = g.user['user_id']
    if not rate_limiter.allow("enc_lab_key", str(user_id), limit=10, window_seconds=300):
        return jsonify({"error": "Rate limit exceeded for key generation"}), 429

    data = request.json or {}
    file_count = int(data.get("file_count") or 0)
    decryption_key = f"SHANS-{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}"

    conn = pool.get_connection()
    try:
        email = _resolve_user_email(conn, user_id, g.user)
        store_auth_challenge(conn, email, "encryption_lab", decryption_key, "enc_lab", expiry_minutes=60)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
            (user_id, "ENCRYPTION_LAB_ENCRYPTED", f"Encrypted {file_count} item(s) in Encryption Lab; decryption key emailed", request.remote_addr)
        )
        conn.commit()
        cursor.close()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": "Key generation failed"}), 500
    finally:
        conn.close()

    masked_mail = mask_email(email)
    html_body = f"""
    <div style="background:#0f172a;color:#f8fafc;font-family:sans-serif;padding:28px;border:2px solid #2563eb;border-radius:8px;max-width:540px;margin:0 auto;text-align:center;">
      <h2 style="color:#38bdf8;margin-top:0;">SelectShans Encryption Lab — Decryption Key</h2>
      <p>You encrypted <strong>{file_count}</strong> file(s) in the Encryption Lab.</p>
      <div style="background:#1e293b;border:1px dashed #38bdf8;padding:16px;margin:18px 0;border-radius:6px;">
        <div style="font-size:12px;color:#94a3b8;">PERSONAL DECRYPTION KEY</div>
        <div style="font-size:24px;font-weight:bold;letter-spacing:2px;color:#ffffff;font-family:monospace;">{decryption_key}</div>
      </div>
      <p style="font-size:12px;color:#94a3b8;">Enter this key in the Encryption Lab to restore your files. Valid for 60 minutes.</p>
    </div>
    """
    handled_ok, delivered_remotely = send_email_with_delivery_info(
        email,
        "SelectShans Encryption Lab — Your Decryption Key",
        f"Your personal Encryption Lab decryption key is: {decryption_key}\nFiles encrypted: {file_count}\nValid for 60 minutes.",
        html_body=html_body
    )

    resp = {
        "status": "key_generated",
        "email": masked_mail,
        "emailed": bool(delivered_remotely),
        "message": f"Decryption key sent to your registered email ({masked_mail})." if delivered_remotely else "Key generated.",
    }
    if not delivered_remotely and _allow_dev_otp_response():
        resp["dev_key"] = decryption_key
    return jsonify(resp), 200


@app.route('/api/encryption-lab/verify-key', methods=['POST'])
@token_required
def encryption_lab_verify_key():
    data = request.json or {}
    candidate_key = str(data.get("key") or "").strip()
    user_id = g.user['user_id']
    if not candidate_key:
        return jsonify({"error": "Decryption key is required"}), 400

    conn = pool.get_connection()
    try:
        email = _resolve_user_email(conn, user_id, g.user)
        is_valid, err_msg, status_code = verify_auth_challenge(conn, email, "encryption_lab", candidate_key, "enc_lab")
        if not is_valid:
            return jsonify({"error": err_msg or "Invalid decryption key"}), status_code
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
            (user_id, "ENCRYPTION_LAB_DECRYPTED", "Files restored in Encryption Lab; audit recorded in PostgreSQL", request.remote_addr)
        )
        conn.commit()
        cursor.close()
        return jsonify({"verified": True, "message": "Decryption key verified. Files restored."}), 200
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": "Key verification failed"}), 500
    finally:
        conn.close()

# =====================================================
# LOG FILE UPLOAD
# =====================================================

@app.route('/api/detector/upload-log', methods=['POST'])
def upload_log():
    token = request.form.get("token")
    file = request.files.get("file")

    info = verify_detector_token(token)
    if not info or not file:
        return jsonify({"error": "Invalid request"}), 400

    if request.content_length and request.content_length > 5 * 1024 * 1024:
        return jsonify({"error": "Log file exceeds 5 MB limit"}), 413

    import tempfile
    temp_path = None
    try:
        fd, temp_path = tempfile.mkstemp(prefix=f"detlog_{info['user_id']}_", suffix=".log")
        os.close(fd)
        raw_bytes = file.read(5 * 1024 * 1024 + 1)
        if len(raw_bytes) > 5 * 1024 * 1024:
            return jsonify({"error": "Log file exceeds 5 MB limit"}), 413
        with open(temp_path, "wb") as tf:
            tf.write(raw_bytes)

        sent = send_email_safe(
            info["email"],
            "📁 SelectShans Log File Report",
            "Attached is your detector log file.",
            temp_path
        )
    finally:
        if temp_path and os.path.exists(temp_path):
            try: os.remove(temp_path)
            except Exception: pass

    if sent:
        return jsonify({"status": "Log file sent"}), 200
    else:
        return jsonify({"error": "Failed to send email"}), 500

# =====================================================
# STATIC FILE ANALYSIS
# =====================================================
from static_analyzer import analyze_file_data, calculate_entropy_fast, MAX_ANALYSIS_BYTES
from werkzeug.utils import secure_filename

@app.route('/api/analyze-file', methods=['POST'])
@token_required
def analyze_file():
    user_id = g.user.get('user_id')
    if not rate_limiter.allow("analyze_file", str(user_id), limit=40, window_seconds=300):
        return jsonify({"error": "Rate limit exceeded for sandbox analysis."}), 429

    # Check for file parameter in multipart form
    if 'file' not in request.files and 'files' not in request.files:
        return jsonify({"error": "No file uploaded. Please select a file to scan."}), 400
    
    file = request.files.get('file') or request.files.get('files')
    if not file or file.filename == '':
        return jsonify({"error": "No selected file"}), 400

    # Path traversal protection: preserve relative path display if passed via form, but sanitize base filename
    raw_rel_path = request.form.get('relative_path', '').strip()
    # Sanitize relative path to prevent directory traversal
    clean_rel_parts = [secure_filename(part) for part in raw_rel_path.replace('\\', '/').split('/') if part and part not in ('.', '..')]
    safe_rel_path = "/".join(clean_rel_parts) if clean_rel_parts else secure_filename(file.filename)
    safe_filename = secure_filename(os.path.basename(file.filename)) or "unnamed_payload"

    try:
        # Check actual length without silently truncating
        file.seek(0, os.SEEK_END)
        actual_size = file.tell()
        file.seek(0)

        # Check if oversized
        is_oversized = actual_size > MAX_ANALYSIS_BYTES
        if is_oversized:
            result = analyze_file_data(
                filename=safe_filename,
                file_data=b"",
                is_truncated=True,
                original_size=actual_size
            )
            result["relative_path"] = safe_rel_path
            return jsonify(result), 413

        # Read full content safely within limit
        file_data = file.read(MAX_ANALYSIS_BYTES + 1)
        if len(file_data) > MAX_ANALYSIS_BYTES:
            result = analyze_file_data(
                filename=safe_filename,
                file_data=b"",
                is_truncated=True,
                original_size=actual_size
            )
            result["relative_path"] = safe_rel_path
            return jsonify(result), 413

        # Run heuristic and signature analysis
        t0 = time.perf_counter()
        result = analyze_file_data(
            filename=safe_filename,
            file_data=file_data,
            is_truncated=False,
            original_size=actual_size
        )
        result["relative_path"] = safe_rel_path
        result["scan_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        result["analyzed_at"] = datetime.now(timezone.utc).isoformat()

        # Log alert to SOC alerts database if malicious or high-risk suspicious
        if result.get("verdict") == "MALICIOUS" or (result.get("verdict") == "SUSPICIOUS" and result.get("risk_score", 0) >= 60):
            try:
                conn = pool.get_connection()
                try:
                    cursor = conn.cursor()
                    indicators_str = "; ".join(result.get("indicators", []))
                    cursor.execute("""
                        INSERT INTO alerts (user_id, severity, process_name, pid, trigger_reason, action_taken, resolved)
                        VALUES (%s, %s, %s, %s, %s, %s, FALSE)
                        RETURNING id
                    """, (
                        user_id,
                        result.get("severity", "HIGH"),
                        f"Threat Sandbox: {safe_filename}",
                        0,
                        f"Verdict {result.get('verdict')} ({result.get('risk_score')}%): {indicators_str}",
                        "Flagged in Sandbox Telemetry"
                    ))
                    _ = cursor.fetchone()
                    conn.commit()
                except Exception as db_err:
                    try: conn.rollback()
                    except Exception: pass
                    print("Note: Could not log sandbox alert to database:", db_err)
                finally:
                    try: cursor.close()
                    except: pass
                    conn.close()
            except Exception as pool_err:
                print("Note: Could not acquire connection for sandbox alert:", pool_err)

        return jsonify(result), 200
        
    except Exception as e:
        print("Analysis error:", e)
        return jsonify({
            "filename": safe_filename,
            "relative_path": safe_rel_path,
            "verdict": "ERROR",
            "severity": "HIGH",
            "risk_score": None,
            "indicators": ["Internal analysis error occurred during scanning."],
            "status": "FAILED",
            "error": "Internal processing failure"
        }), 500




# =====================================================
# PDF REPORT GENERATION
# =====================================================

_PROCESS_ELABORATION_CATALOG = {
    "explorer.exe": "Windows Shell & File Manager responsible for desktop navigation, folder browsing, and user-initiated file copies/renames. Monitored for sudden headless bulk rename spikes that could indicate process injection.",
    "svchost.exe": "Windows Service Host process hosting background OS services (networking, Defender updates, scheduled tasks). Continuously verified against whitelist baselines to ensure legitimate service behavior without mass user-file encryption.",
    "chrome.exe": "Google Chrome browser handling web downloads and cache writes. Normal browser downloads into Downloads are permitted while cross-folder encryption writes or canary file access remain strictly blocked.",
    "winword.exe": "Microsoft Word document editor creating temporary lock (~$) and .docx archives cleanly. Monitored to differentiate legitimate document saves from unauthorized mass file overwrites.",
    "excel.exe": "Microsoft Excel spreadsheet processor generating .xlsx zipped XML archives. Excluded from false-positive compression entropy alerts while guarded against rapid multi-folder file tampering.",
    "notepad.exe": "Lightweight Windows text editor producing low-entropy plain text writes. Used as a clean baseline executable; any abnormal burst of high-entropy writes triggers anomaly inspection.",
    "code.exe": "Visual Studio Code IDE managing source trees and build artifacts. Expected to modify project text files frequently without renaming files to ransomware extensions or altering decoy files.",
    "powershell.exe": "Windows PowerShell automation shell used both by administrators and SelectShans FolderGuard agent. Closely correlated via Sysmon and FolderGuard for script-driven mass file modifications or canary access.",
    "cmd.exe": "Windows Command Prompt shell. Audited strictly for scripted rename loops (ren/del bursts) or shadow-copy deletion commands inside protected folders.",
    "python.exe": "Python runtime environment used for analytics, automation scripts, and backend tooling. High-frequency I/O or high-entropy writes in user folders are scored immediately for ransomware behavior.",
    "folderguard-agent": "Primary SelectShans endpoint agent running FileSystemWatcher + ConcurrentQueue on your chosen host folder. Continuously monitors creations, modifications, renames, deletions, canary integrity, and Shannon entropy while streaming folder snapshots every 5 seconds.",
    "systemd": "Linux core init & service supervisor managing container/system daemons. Whitelisted core process monitored to confirm service uptime.",
    "sshd": "Secure Shell daemon managing authenticated remote administrative sessions. Whitelisted infrastructure process outside user folder write paths.",
}


def _describe_process_elaboration(proc_name, raw_desc="", is_suspicious=False):
    key = (proc_name or "").strip().lower()
    base = _PROCESS_ELABORATION_CATALOG.get(key)
    if base:
        if raw_desc and raw_desc.lower() not in base.lower():
            return f"{base} Registered profile: {raw_desc}."
        return base
    clean_desc = (raw_desc or "").strip()
    if is_suspicious:
        return (
            f"Unverified or anomalous process '{proc_name}' triggered security telemetry"
            + (f" ({clean_desc}). " if clean_desc else ". ")
            + "FolderGuard flagged its rapid I/O, canary access, or high-entropy encryption signature for immediate operator review and potential containment."
        )
    if clean_desc:
        return (
            f"Whitelisted executable ({clean_desc}). Permitted to perform normal read/write operations inside monitored directories, "
            f"while remaining continuously audited by FolderGuard against canary tampering, ransomware extensions, and Shannon entropy spikes (>= 7.20)."
        )
    return (
        f"Registered endpoint process '{proc_name}'. Monitored continuously by FolderGuard behavioral guards for anomalous bulk rename bursts, "
        f"entropy surges, or unauthorized decoy modifications."
    )


def _build_pdf_visualizations(
    temp_dir,
    user_id,
    safety_score,
    files,
    dirs,
    activities,
    alerts,
    rows,
    whitelist_count,
):
    chart_paths = []
    suffix = secrets.token_hex(4)

    # Combine telemetry event frequencies from both detector_activities & detector_logs
    event_counts = {}
    sev_counts = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for act in activities:
        etype = str(act.get("event_type") or "telemetry_event").replace("_", " ").title()
        event_counts[etype] = event_counts.get(etype, 0) + 1
        sev = str(act.get("severity") or "MEDIUM").upper()
        if sev in sev_counts:
            sev_counts[sev] += 1
        else:
            sev_counts["MEDIUM"] += 1
    if not activities and rows:
        for r in rows:
            if isinstance(r, dict):
                etype = str(r.get("event_type") or "Event").replace("_", " ").title()
                event_counts[etype] = event_counts.get(etype, 0) + int(r.get("count") or 0)
    for a in alerts:
        sev = str(a.get("severity") or "MEDIUM").upper()
        if not activities and sev in sev_counts:
            sev_counts[sev] += 1

    # --- CHART 1: Safety Score Gauge + Severity Posture Breakdown ---
    try:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.6, 2.9), dpi=160)
        fig.patch.set_facecolor("#ffffff")

        score_val = max(0, min(100, int(safety_score)))
        score_color = "#007CC3" if score_val >= 85 else "#f59e0b" if score_val >= 60 else "#e11d48"
        ax1.pie(
            [score_val, max(0, 100 - score_val)],
            startangle=90,
            colors=[score_color, "#e2e8f0"],
            wedgeprops={"width": 0.34, "edgecolor": "white", "linewidth": 2},
            counterclock=False,
        )
        ax1.text(0, 0.06, f"{score_val}%", ha="center", va="center", fontsize=18, fontweight="bold", color=score_color)
        tier_lbl = "SAFE" if score_val >= 85 else "GUARDED" if score_val >= 60 else "AT RISK" if score_val >= 35 else "CRITICAL"
        ax1.text(0, -0.24, tier_lbl, ha="center", va="center", fontsize=8.5, fontweight="bold", color="#475569")
        ax1.set_title("Folder Safety & Integrity Score", fontsize=10, fontweight="bold", color="#0f172a", pad=6)

        sev_labels = ["CRITICAL", "HIGH", "MEDIUM", "LOW"]
        sev_vals = [sev_counts[k] for k in sev_labels]
        sev_colors = ["#e11d48", "#f97316", "#f59e0b", "#007CC3"]
        bars = ax2.barh(sev_labels[::-1], sev_vals[::-1], color=sev_colors[::-1], height=0.55)
        ax2.set_title("Detected Anomaly Severity Profile", fontsize=10, fontweight="bold", color="#0f172a", pad=6)
        ax2.set_xlabel("Event / Alert Count", fontsize=8, color="#475569")
        ax2.tick_params(axis="both", labelsize=8)
        ax2.grid(axis="x", linestyle="--", alpha=0.4)
        ax2.set_xlim(0, max(max(sev_vals) + 1, 4))
        for b in bars:
            w = b.get_width()
            ax2.text(w + 0.1, b.get_y() + b.get_height() / 2, str(int(w)), va="center", fontsize=8, fontweight="bold", color="#1e293b")
        ax2.spines["top"].set_visible(False)
        ax2.spines["right"].set_visible(False)

        plt.tight_layout(pad=1.2)
        p1 = os.path.join(temp_dir, f"chart_posture_{user_id}_{suffix}.png")
        fig.savefig(p1)
        plt.close(fig)
        chart_paths.append(("posture", p1))
    except Exception as e:
        print("PDF posture chart error:", e)
        plt.close("all")

    # --- CHART 2: Monitored Folder File-Level Shannon Entropy Map ---
    try:
        fig, ax = plt.subplots(figsize=(7.6, 3.0), dpi=160)
        fig.patch.set_facecolor("#ffffff")
        if files:
            top_files = sorted(
                files,
                key=lambda f: float(f.get("entropy") or 0.0),
                reverse=True,
            )[:12]
            names = [
                (str(f.get("path") or "file").split("/")[-1])[:22]
                for f in top_files
            ]
            ents = [float(f.get("entropy") or 0.0) for f in top_files]
            bar_colors = []
            for f, ent in zip(top_files, ents):
                ext = str(f.get("ext") or "").lower()
                if f.get("is_canary"):
                    bar_colors.append("#0f766e")
                elif ext in RANSOM_EXTENSIONS_SET or (ent >= 7.2 and ext not in COMPRESSED_EXTENSIONS_SET):
                    bar_colors.append("#e11d48")
                elif ent >= 6.0:
                    bar_colors.append("#f59e0b")
                else:
                    bar_colors.append("#007CC3")
            x_pos = range(len(names))
            bars = ax.bar(x_pos, ents, color=bar_colors, width=0.58)
            ax.axhline(7.2, color="#e11d48", linestyle="--", linewidth=1.2, label="Encryption Threshold (7.20)")
            ax.axhline(6.0, color="#f59e0b", linestyle=":", linewidth=1.0, label="Elevated Watch (6.00)")
            ax.set_xticks(list(x_pos))
            ax.set_xticklabels(names, rotation=24, ha="right", fontsize=7.5)
            ax.set_ylim(0, 8.6)
            ax.set_ylabel("Shannon Entropy (0 - 8)", fontsize=8.5, color="#475569")
            ax.set_title("Monitored Folder File Entropy Distribution (Live Snapshot)", fontsize=10, fontweight="bold", color="#0f172a", pad=8)
            ax.grid(axis="y", linestyle="--", alpha=0.4)
            ax.legend(loc="upper right", fontsize=7.5, frameon=True)
            for b, ent in zip(bars, ents):
                ax.text(b.get_x() + b.get_width() / 2, ent + 0.14, f"{ent:.2f}", ha="center", va="bottom", fontsize=7, fontweight="bold", color="#1e293b")
        else:
            ax.bar(["Awaiting Snapshot"], [0.0], color=["#94a3b8"], width=0.35)
            ax.axhline(7.2, color="#e11d48", linestyle="--", linewidth=1.2, label="Encryption Threshold (7.20)")
            ax.set_ylim(0, 8.6)
            ax.set_ylabel("Shannon Entropy (0 - 8)", fontsize=8.5, color="#475569")
            ax.set_title("Monitored Folder File Entropy Distribution (Start Agent to Index Files)", fontsize=10, fontweight="bold", color="#0f172a", pad=8)
            ax.text(0, 3.6, "No folder files indexed yet.\nRun the FolderGuard endpoint agent on your target folder\nto populate live per-file Shannon entropy bars.", ha="center", va="center", fontsize=8.5, color="#475569", bbox=dict(boxstyle="round,pad=0.5", facecolor="#f8fafc", edgecolor="#cbd5e1"))
            ax.legend(loc="upper right", fontsize=7.5)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

        plt.tight_layout(pad=1.1)
        p2 = os.path.join(temp_dir, f"chart_entropy_{user_id}_{suffix}.png")
        fig.savefig(p2)
        plt.close(fig)
        chart_paths.append(("entropy", p2))
    except Exception as e:
        print("PDF entropy chart error:", e)
        plt.close("all")

    # --- CHART 3: Event Category Distribution + Activity Timeline ---
    try:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.6, 2.9), dpi=160)
        fig.patch.set_facecolor("#ffffff")

        if event_counts:
            sorted_ev = sorted(event_counts.items(), key=lambda kv: kv[1], reverse=True)[:6]
            ev_labels = [kv[0][:18] for kv in sorted_ev]
            ev_vals = [kv[1] for kv in sorted_ev]
            palette = ["#007CC3", "#e11d48", "#f59e0b", "#0f766e", "#6366f1", "#475569"]
            bars = ax1.bar(ev_labels, ev_vals, color=palette[:len(ev_labels)], width=0.55)
            ax1.set_ylim(0, max(ev_vals) + 1)
            for b in bars:
                h = b.get_height()
                ax1.text(b.get_x() + b.get_width() / 2, h + 0.08, str(int(h)), ha="center", va="bottom", fontsize=7.5, fontweight="bold")
        else:
            ev_labels = ["Clean Baseline"]
            ev_vals = [0]
            ax1.bar(ev_labels, ev_vals, color=["#007CC3"], width=0.4)
            ax1.set_ylim(0, 3)
        ax1.set_title("Telemetry Anomaly Categories", fontsize=10, fontweight="bold", color="#0f172a", pad=6)
        ax1.set_ylabel("Occurrences", fontsize=8, color="#475569")
        ax1.tick_params(axis="x", rotation=18, labelsize=7.5)
        ax1.tick_params(axis="y", labelsize=8)
        ax1.grid(axis="y", linestyle="--", alpha=0.4)
        ax1.spines["top"].set_visible(False)
        ax1.spines["right"].set_visible(False)

        # Activity Risk Score Progression across recent events
        if activities:
            chrono = list(reversed(activities[:20]))
            idx_list = list(range(1, len(chrono) + 1))
            scores = [int(a.get("score") or 50) for a in chrono]
            ax2.plot(idx_list, scores, marker="o", markersize=4, linewidth=1.8, color="#e11d48", label="Risk Score")
            ax2.fill_between(idx_list, scores, color="#fda4af", alpha=0.3)
            ax2.set_ylim(0, 108)
            ax2.set_xlabel("Recent Event Sequence (Oldest -> Latest)", fontsize=7.5, color="#475569")
        else:
            ax2.plot([1, 2, 3, 4], [0, 0, 0, 0], marker="o", markersize=4, linewidth=1.8, color="#007CC3", label="Baseline Risk = 0")
            ax2.set_ylim(0, 100)
            ax2.set_xlabel("Monitoring Intervals", fontsize=7.5, color="#475569")
            ax2.text(2.5, 45, "Zero Anomalies Observed\nClean Baseline", ha="center", va="center", fontsize=8, color="#0f766e")
        ax2.set_title("Folder Threat Intensity Sequence", fontsize=10, fontweight="bold", color="#0f172a", pad=6)
        ax2.set_ylabel("Threat Score (0-100)", fontsize=8, color="#475569")
        ax2.tick_params(axis="both", labelsize=7.5)
        ax2.grid(True, linestyle="--", alpha=0.4)
        ax2.spines["top"].set_visible(False)
        ax2.spines["right"].set_visible(False)

        plt.tight_layout(pad=1.2)
        p3 = os.path.join(temp_dir, f"chart_timeline_{user_id}_{suffix}.png")
        fig.savefig(p3)
        plt.close(fig)
        chart_paths.append(("timeline", p3))
    except Exception as e:
        print("PDF timeline chart error:", e)
        plt.close("all")

    # --- CHART 4: Folder Content Composition & Process Coverage ---
    try:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.6, 2.8), dpi=160)
        fig.patch.set_facecolor("#ffffff")

        normal_cnt = 0
        canary_cnt = 0
        suspicious_cnt = 0
        for f in files:
            ext = str(f.get("ext") or "").lower()
            ent = float(f.get("entropy") or 0.0)
            if f.get("is_canary"):
                canary_cnt += 1
            elif ext in RANSOM_EXTENSIONS_SET or (ent >= 7.2 and ext not in COMPRESSED_EXTENSIONS_SET):
                suspicious_cnt += 1
            else:
                normal_cnt += 1
        dir_cnt = len(dirs)
        comp_items = [
            ("Normal Files", normal_cnt, "#007CC3"),
            ("Subfolders", dir_cnt, "#64748b"),
            ("Canary Decoys", canary_cnt, "#0f766e"),
            ("Flagged/Encrypted", suspicious_cnt, "#e11d48"),
        ]
        non_zero = [c for c in comp_items if c[1] > 0]
        if non_zero:
            ax1.pie(
                [c[1] for c in non_zero],
                labels=[f"{c[0]} ({c[1]})" for c in non_zero],
                colors=[c[2] for c in non_zero],
                autopct="%1.0f%%",
                pctdistance=0.75,
                textprops={"fontsize": 7.5},
                wedgeprops={"edgecolor": "white", "linewidth": 1.5},
            )
        else:
            ax1.pie([1], labels=["No Snapshot Yet"], colors=["#cbd5e1"], textprops={"fontsize": 8})
        ax1.set_title("Monitored Folder Content Composition", fontsize=10, fontweight="bold", color="#0f172a", pad=6)

        flagged_procs = len({str(a.get("process_name")) for a in (alerts + activities) if a.get("process_name") and str(a.get("severity") or "").upper() in ("HIGH", "CRITICAL")})
        proc_cats = ["Whitelisted\nProcesses", "Core Defense\nEngines", "Flagged\nProcesses"]
        proc_vals = [int(whitelist_count or 0), 6, flagged_procs]
        proc_cols = ["#007CC3", "#0f766e", "#e11d48"]
        bars2 = ax2.bar(proc_cats, proc_vals, color=proc_cols, width=0.48)
        ax2.set_title("Process Monitoring Coverage", fontsize=10, fontweight="bold", color="#0f172a", pad=6)
        ax2.set_ylabel("Count", fontsize=8, color="#475569")
        ax2.set_ylim(0, max(proc_vals + [4]) + 3)
        ax2.tick_params(axis="both", labelsize=8)
        ax2.grid(axis="y", linestyle="--", alpha=0.4)
        for b in bars2:
            h = b.get_height()
            ax2.text(b.get_x() + b.get_width() / 2, h + 0.15, str(int(h)), ha="center", va="bottom", fontsize=8, fontweight="bold")
        ax2.spines["top"].set_visible(False)
        ax2.spines["right"].set_visible(False)

        plt.tight_layout(pad=1.2)
        p4 = os.path.join(temp_dir, f"chart_composition_{user_id}_{suffix}.png")
        fig.savefig(p4)
        plt.close(fig)
        chart_paths.append(("composition", p4))
    except Exception as e:
        print("PDF composition chart error:", e)
        plt.close("all")

    return chart_paths


def generate_pdf_report(user_id, user_email):
    conn = pool.get_connection()
    cursor = conn.cursor()

    # 1. Fetch Detector Logs (without date restriction so data is always present)
    rows = []
    try:
        cursor.execute("""
            SELECT event_type, COUNT(*) as count, MAX(created_at) as last_seen
            FROM detector_logs
            WHERE user_id = %s OR user_id IS NULL
            GROUP BY event_type
        """, (user_id,))
        rows = cursor.fetchall()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        print("Detector logs query error:", e)

    if not rows:
        rows = []

    # 2. Fetch Recent Security Alerts (scoped to user unless admin/legacy null row)
    alerts = []
    try:
        cursor.execute("""
            SELECT id, severity, process_name, trigger_reason, action_taken, resolved, timestamp
            FROM alerts
            WHERE user_id = %s OR user_id IS NULL
            ORDER BY timestamp DESC
            LIMIT 8
        """, (user_id,))
        alerts = cursor.fetchall()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        print("Alerts query error:", e)

    # 3. Fetch Unresolved Alerts Count & Whitelisted Process Count
    unresolved_count = 0
    protected_files = 0
    try:
        cursor.execute("SELECT COUNT(*) as count FROM alerts WHERE resolved = FALSE AND (user_id = %s OR user_id IS NULL)", (user_id,))
        row_u = cursor.fetchone()
        if row_u:
            unresolved_count = int(row_u.get("count", 0) or 0)
        cursor.execute("SELECT COUNT(*) as count FROM process_whitelist")
        row_p = cursor.fetchone()
        if row_p:
            protected_files = int(row_p.get("count", 0) or 0)
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        print("Metrics query error:", e)

    # 4. Extended Queries: Folder Snapshot, Real-Time Detector Activities, & Full Process Whitelist
    monitored_folder = _agent_folders.get(user_id, "")
    snapshot = _folder_snapshots.get(user_id)
    agent_enabled = True
    lockdown_active = False
    try:
        cursor.execute(
            "SELECT monitored_folder, folder_snapshot, agent_enabled, lockdown_active FROM users WHERE id = %s",
            (user_id,),
        )
        u_row = cursor.fetchone()
        if isinstance(u_row, dict):
            if u_row.get("monitored_folder"):
                monitored_folder = u_row["monitored_folder"]
            if snapshot is None and u_row.get("folder_snapshot"):
                raw_s = u_row["folder_snapshot"]
                if isinstance(raw_s, str):
                    try:
                        raw_s = json.loads(raw_s)
                    except Exception:
                        raw_s = None
                snapshot = _sanitize_folder_snapshot(raw_s)
            if "agent_enabled" in u_row:
                agent_enabled = bool(u_row.get("agent_enabled", True))
            if "lockdown_active" in u_row:
                lockdown_active = bool(u_row.get("lockdown_active", False))
    except Exception:
        try: conn.rollback()
        except Exception: pass

    activities = []
    try:
        cursor.execute("""
            SELECT event_type, directory, target_file, severity, score, event_count, action_taken, process_name, details, created_at
            FROM detector_activities
            WHERE user_id = %s
            ORDER BY created_at DESC LIMIT 80
        """, (user_id,))
        fetched_acts = cursor.fetchall()
        if isinstance(fetched_acts, list):
            activities = [a for a in fetched_acts if isinstance(a, dict)]
    except Exception:
        try: conn.rollback()
        except Exception: pass

    whitelist_rows = []
    try:
        cursor.execute("SELECT id, process_name, description FROM process_whitelist ORDER BY id ASC")
        fetched_wl = cursor.fetchall()
        if isinstance(fetched_wl, list):
            whitelist_rows = [p for p in fetched_wl if isinstance(p, dict) and p.get("process_name")]
    except Exception:
        try: conn.rollback()
        except Exception: pass

    try: cursor.close()
    except Exception: pass
    conn.close()

    if (snapshot is None or not snapshot.get("items")) and monitored_folder and os.path.isdir(monitored_folder):
        local_snap = _scan_local_folder_snapshot(monitored_folder)
        if local_snap is not None:
            snapshot = local_snap

    snap_items = (snapshot or {}).get("items") or []
    files = [i for i in snap_items if i.get("kind") != "dir"]
    dirs = [i for i in snap_items if i.get("kind") == "dir"]

    # 100% Real-Time Folder Health & Anomaly Scoring
    high_entropy_files = [
        f for f in files
        if isinstance(f.get("entropy"), (int, float))
        and float(f["entropy"]) >= 7.2
        and (f.get("ext") or "") not in COMPRESSED_EXTENSIONS_SET
    ]
    ransom_ext_files = [f for f in files if (f.get("ext") or "") in RANSOM_EXTENSIONS_SET]
    canary_files = [f for f in files if f.get("is_canary")]

    penalty = 0
    for act in activities[:50]:
        sev = str(act.get("severity") or "MEDIUM").upper()
        penalty += 18 if sev == "CRITICAL" else 10 if sev == "HIGH" else 5 if sev == "MEDIUM" else 2
    penalty = min(penalty, 60)
    penalty += min(len(high_entropy_files) * 12, 24)
    penalty += min(len(ransom_ext_files) * 15, 30)
    if lockdown_active:
        penalty += 15
    if unresolved_count > 0:
        penalty += min(unresolved_count * 4, 16)
    safety_score = max(0, min(100, 100 - penalty))

    if unresolved_count > 0 or activities or high_entropy_files or ransom_ext_files:
        anomaly_score = max(min(100, unresolved_count * 25), 100 - safety_score)
        threat_level = "CRITICAL" if anomaly_score >= 70 else "HIGH" if anomaly_score >= 40 else "ELEVATED"
    else:
        anomaly_score = 0
        threat_level = "LOW (CLEAN)"

    last_seen_dt = _active_detectors.get(user_id)
    agent_online = bool(agent_enabled and not lockdown_active and last_seen_dt and (datetime.now(timezone.utc) - last_seen_dt).total_seconds() <= 30)
    agent_status_label = "ACTIVE STREAM (ONLINE)" if agent_online else ("LOCKED / REVOKED" if (not agent_enabled or lockdown_active) else "STANDBY / OFFLINE")

    import tempfile
    temp_dir = tempfile.gettempdir()
    os.makedirs(temp_dir, exist_ok=True)
    chart_entries = _build_pdf_visualizations(
        temp_dir=temp_dir,
        user_id=user_id,
        safety_score=safety_score,
        files=files,
        dirs=dirs,
        activities=activities,
        alerts=alerts,
        rows=rows,
        whitelist_count=len(whitelist_rows) or protected_files,
    )

    pdf_path = os.path.join(temp_dir, f"SelectShans_Security_Report_{user_id}.pdf")
    try:
        doc = SimpleDocTemplate(
            pdf_path,
            pagesize=A4,
            rightMargin=32,
            leftMargin=32,
            topMargin=32,
            bottomMargin=32
        )
        elements = []
        styles = getSampleStyleSheet()

        title_style = ParagraphStyle(
            'DocTitle',
            parent=styles['Heading1'],
            fontName='Helvetica-Bold',
            fontSize=18,
            leading=22,
            textColor=colors.HexColor('#0f172a'),
            alignment=0
        )
        subtitle_style = ParagraphStyle(
            'DocSubTitle',
            parent=styles['Normal'],
            fontName='Helvetica',
            fontSize=8.5,
            leading=12,
            textColor=colors.HexColor('#475569')
        )
        section_heading = ParagraphStyle(
            'SectionHeading',
            parent=styles['Heading2'],
            fontName='Helvetica-Bold',
            fontSize=12,
            leading=15,
            textColor=colors.HexColor('#007CC3'),
            spaceBefore=12,
            spaceAfter=6
        )
        cell_style = ParagraphStyle(
            'CellText',
            parent=styles['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=10.5,
            textColor=colors.HexColor('#1e293b')
        )
        caption_style = ParagraphStyle(
            'ChartCaption',
            parent=styles['Normal'],
            fontName='Helvetica-Oblique',
            fontSize=8,
            leading=11,
            textColor=colors.HexColor('#475569'),
            spaceAfter=8
        )

        # 1. Header Banner (mask PII email in generated report)
        elements.append(Paragraph("SelectShans - Folder Security & Process Intelligence Report", title_style))
        elements.append(Spacer(1, 4))
        elements.append(Paragraph(
            f"<b>Operator Account:</b> {html.escape(mask_email(str(user_email)))} &nbsp;|&nbsp; "
            f"<b>Monitored Folder:</b> {html.escape(str(monitored_folder or 'Not bound yet'))} &nbsp;|&nbsp; "
            f"<b>Generated:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}",
            subtitle_style
        ))
        elements.append(Spacer(1, 6))

        line_table = Table([['']], colWidths=[530], rowHeights=[2.5])
        line_table.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#007CC3'))]))
        elements.append(line_table)
        elements.append(Spacer(1, 10))

        # 2. Executive Summary Metrics Table
        elements.append(Paragraph("1. Executive Folder Threat Summary & KPIs", section_heading))
        canary_summary = f"ARMED ({len(canary_files)} decoy file)" if canary_files else ("INDEXING" if not files else "MISSING / TAMPERED")
        metrics_data = [
            ["Metric Indicator", "Current Value", "Real-Time Folder Assessment"],
            ["Monitored Folder Safety Score", f"{safety_score}/100", f"Threat Status: {threat_level} (Anomaly Score: {anomaly_score}%)"],
            ["Target Directory Indexed", f"{len(files)} Files / {len(dirs)} Dirs", html.escape(str(monitored_folder or "Awaiting folder selection via FolderGuard"))],
            ["Canary Decoy Protection", canary_summary, f"High-Entropy Files: {len(high_entropy_files)} | Ransomware Ext: {len(ransom_ext_files)}"],
            ["Whitelisted Processes Protected", f"{len(whitelist_rows) or protected_files} Executables", "All processes audited & elaborated in Section 4"],
            ["Unresolved Critical Alerts", f"{unresolved_count} Incidents", "Immediate Review Required" if unresolved_count > 0 else "Clean Baseline"],
            ["Host FolderGuard Agent", agent_status_label, "Lockdown: ACTIVE" if lockdown_active else "Continuous Telemetry Operational"]
        ]
        t_metrics = Table(metrics_data, colWidths=[165, 130, 235])
        t_metrics.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0f172a')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8.5),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('BACKGROUND', (0, 1), (-1, 1), colors.HexColor('#f8fafc')),
            ('BACKGROUND', (0, 5), (-1, 5), colors.HexColor('#fff1f2') if unresolved_count > 0 else colors.HexColor('#ffffff')),
            ('PADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(t_metrics)
        elements.append(Spacer(1, 10))

        # 3. Multiple Visual Analytics Explaining User's Folder State
        elements.append(Paragraph("2. Multi-Layer Visual Analytics — What Is Happening in Your Folder", section_heading))
        caption_map = {
            "posture": "Figure 2.1: Left — Overall Folder Safety Score (0-100%) based on file entropy, canary integrity, and active alerts. Right — Distribution of detected anomalies across severity tiers.",
            "entropy": "Figure 2.2: Per-file Shannon entropy (scale 0-8) across files inside your monitored folder. Files crossing the red dashed 7.20 threshold indicate encryption or randomized ransomware payloads.",
            "timeline": "Figure 2.3: Left — Frequency of observed telemetry anomaly categories (canary tamper, extension rename, entropy surge, mass write/delete). Right — Threat risk score progression over recent events.",
            "composition": "Figure 2.4: Left — File composition inside your monitored folder (normal documents, subfolders, canary decoys, flagged files). Right — Total process defense coverage across whitelisted executables, core engines, and flagged processes.",
        }
        for key, cpath in chart_entries:
            if os.path.exists(cpath):
                elements.append(Image(cpath, width=7.25 * inch, height=2.65 * inch))
                elements.append(Paragraph(caption_map.get(key, ""), caption_style))

        # 4. Monitored Folder File-by-File Inspection Table
        elements.append(Paragraph("3. Monitored Folder Contents & Telemetry Event Log", section_heading))
        if files:
            folder_table = [["Relative Path in Folder", "Type", "Size", "Entropy", "Integrity Status"]]
            sorted_files = sorted(files, key=lambda f: float(f.get("entropy") or 0.0), reverse=True)[:35]
            for f in sorted_files:
                ent = f.get("entropy")
                ent_val = float(ent) if isinstance(ent, (int, float)) else 0.0
                ext = str(f.get("ext") or "(none)").lower()
                if f.get("is_canary"):
                    f_status = "CANARY DECOY ARMED"
                elif ext in RANSOM_EXTENSIONS_SET:
                    f_status = "CRITICAL (RANSOM EXT)"
                elif ent_val >= 7.2 and ext not in COMPRESSED_EXTENSIONS_SET:
                    f_status = "CRITICAL (HIGH ENTROPY)"
                elif ent_val >= 6.0:
                    f_status = "ELEVATED WATCH"
                else:
                    f_status = "CLEAN"
                folder_table.append([
                    Paragraph(html.escape(str(f.get("path") or "")), cell_style),
                    ext,
                    _format_bytes(f.get("size")),
                    f"{ent_val:.2f}/8.00",
                    Paragraph(f"<b>{f_status}</b>", cell_style),
                ])
            t_files = Table(folder_table, colWidths=[215, 55, 65, 65, 130])
            t_files.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#007CC3')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('PADDING', (0, 0), (-1, -1), 4),
            ]))
            elements.append(t_files)
            elements.append(Spacer(1, 8))

        if activities:
            act_table = [["Timestamp", "Anomaly Type", "Target File", "Severity", "Details"]]
            for act in activities[:15]:
                ts_val = act.get("created_at")
                ts_str = ts_val.strftime('%Y-%m-%d %H:%M') if isinstance(ts_val, datetime) else str(ts_val or "Recent")[:19]
                act_table.append([
                    ts_str,
                    html.escape(str(act.get("event_type") or "")),
                    Paragraph(html.escape(mask_emails_in_text(str(act.get("target_file") or "-"))), cell_style),
                    str(act.get("severity") or "MEDIUM"),
                    Paragraph(html.escape(mask_emails_in_text(str(act.get("details") or "Logged by FolderGuard"))), cell_style),
                ])
            t_acts = Table(act_table, colWidths=[85, 110, 100, 60, 175])
            t_acts.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1e293b')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 7.8),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('PADDING', (0, 0), (-1, -1), 4),
            ]))
            elements.append(t_acts)
            elements.append(Spacer(1, 8))
        else:
            if rows:
                telemetry_table_data = [["Event Category", "Occurrences", "Last Detected Timestamp"]]
                for r in rows:
                    last_seen = r.get("last_seen") if isinstance(r, dict) else None
                    ts_str = last_seen.strftime('%Y-%m-%d %H:%M:%S') if isinstance(last_seen, datetime) else str(last_seen or "Recent")
                    ev_type = str(r.get("event_type", "Event") if isinstance(r, dict) else "Event")
                    cnt_val = str(r.get("count", 1) if isinstance(r, dict) else 1)
                    telemetry_table_data.append([ev_type, cnt_val, ts_str])
            else:
                telemetry_table_data = [
                    ["Telemetry Channel", "Observed Events", "Integrity Status"],
                    ["Real-Time Sensor Feed", "0 Anomalies", "CLEAN - No active encryption signatures detected"]
                ]
            t_telemetry = Table(telemetry_table_data, colWidths=[180, 120, 230])
            t_telemetry.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#007CC3')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8.5),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
                ('PADDING', (0, 0), (-1, -1), 5),
            ]))
            elements.append(t_telemetry)
            elements.append(Spacer(1, 10))

        # 5. Complete Process-by-Process Elaboration (Core Defense + Every Whitelisted/Observed Process)
        elements.append(Paragraph("4. Complete Process Breakdown & Detailed Elaboration", section_heading))
        elements.append(Paragraph(
            "Every protection pipeline and endpoint executable tracked by SelectShans is explained below so you have full visibility into how each process operates and interacts with your monitored folder:",
            subtitle_style,
        ))
        elements.append(Spacer(1, 6))

        process_rows_table = [["Process Name", "Category / Status", "Detailed Behavioral Role & User Elaboration"]]
        core_engines = [
            ("FolderGuard-Agent", f"CORE ENGINE ({'ONLINE' if agent_online else 'STANDBY'})",
             "Runs locally on your machine using FileSystemWatcher + ConcurrentQueue. Watches every create, write, rename, and delete inside your chosen folder without blocking applications, and syncs live structure/entropy snapshots to this SOC dashboard."),
            ("Canary-Trap Service", f"DECOY GUARD ({canary_summary})",
             "Places a hidden tripwire file (.selectshans_canary_decoy.xlsx) inside your monitored folder. Because ransomware iterates blindly across all files, any touch, rename, or edit on this canary immediately triggers a CRITICAL alert."),
            ("Shannon-Entropy Analyzer", "BEHAVIORAL ENGINE (ACTIVE)",
             "Calculates byte-level randomness (Shannon entropy 0.00-8.00) on created or modified files. Plain text and standard documents measure 3.0-5.5, whereas encrypted payloads cross 7.20/8.00 and are immediately flagged."),
            ("Burst & Extension Guard", "HEURISTIC ENGINE (ACTIVE)",
             "Tracks sliding 5-second windows for rapid bulk renames (>=3), rapid modifications (>=5), rapid deletions (>=4), and 14 known ransomware extensions (.locked, .crypto, .enc, .wnry, .ryuk, etc.)."),
            ("Active-Shield Honeypot", "CONTAINMENT LAYER (ACTIVE)",
             "Deploys OS-level protective barriers and process monitoring checks; supports OTP-authenticated manual system lockdown to revoke agent authorization and quarantine suspicious execution."),
            ("Sysmon Correlator", "KERNEL TELEMETRY (ACTIVE)",
             "Correlates Windows Sysmon Process Creation (Event ID 1), File Create (ID 11), and Rename/Stream activity with endpoint folder events to identify which process initiated a suspicious burst."),
        ]
        for pname, pcat, pdesc in core_engines:
            process_rows_table.append([
                Paragraph(f"<b>{html.escape(pname)}</b>", cell_style),
                Paragraph(html.escape(pcat), cell_style),
                Paragraph(html.escape(pdesc), cell_style),
            ])

        seen_proc_names = {p[0].lower() for p in core_engines}
        for wp in whitelist_rows:
            pname = str(wp.get("process_name") or "").strip()
            if not pname or pname.lower() in seen_proc_names:
                continue
            seen_proc_names.add(pname.lower())
            raw_desc = str(wp.get("description") or "").strip()
            elab = _describe_process_elaboration(pname, raw_desc, is_suspicious=False)
            process_rows_table.append([
                Paragraph(f"<b>{html.escape(pname)}</b>", cell_style),
                Paragraph("WHITELISTED (TRUSTED)", cell_style),
                Paragraph(html.escape(elab), cell_style),
            ])

        for item in (alerts + activities):
            pname = str(item.get("process_name") or "").strip()
            if not pname or pname.lower() in seen_proc_names:
                continue
            seen_proc_names.add(pname.lower())
            sev = str(item.get("severity") or "HIGH").upper()
            reason = str(item.get("trigger_reason") or item.get("details") or "").strip()
            elab = _describe_process_elaboration(pname, reason, is_suspicious=True)
            process_rows_table.append([
                Paragraph(f"<b>{html.escape(pname)}</b>", cell_style),
                Paragraph(f"<b>FLAGGED ({html.escape(sev)})</b>", cell_style),
                Paragraph(html.escape(elab), cell_style),
            ])

        t_procs = Table(process_rows_table, colWidths=[115, 115, 300], repeatRows=1)
        t_procs.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0f172a')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
            ('PADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(t_procs)
        elements.append(Spacer(1, 10))

        # 6. Security Alerts Log
        if alerts:
            elements.append(Paragraph("5. Incident Response & Security Alerts Log", section_heading))
            alert_table_data = [["ID", "Severity", "Process Name", "Trigger Reason", "Status"]]
            for a in alerts:
                status_txt = "RESOLVED" if a.get("resolved") else "UNRESOLVED"
                alert_table_data.append([
                    str(a.get("id", "")),
                    str(a.get("severity", "")),
                    html.escape(str(a.get("process_name", ""))),
                    Paragraph(html.escape(mask_emails_in_text(str(a.get("trigger_reason", "")))), cell_style),
                    status_txt
                ])

            t_alerts = Table(alert_table_data, colWidths=[30, 65, 120, 235, 80], repeatRows=1)
            t_alerts.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e11d48')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('PADDING', (0, 0), (-1, -1), 4),
            ]))
            elements.append(t_alerts)
            elements.append(Spacer(1, 10))

        # 7. Actionable Security Recommendations
        elements.append(Paragraph("6. Recommended Security Posture Actions", section_heading))
        recs = []
        if high_entropy_files or ransom_ext_files:
            recs.append(f"URGENT: Inspect {len(high_entropy_files)} high-entropy and {len(ransom_ext_files)} ransomware-extension files detected inside '{monitored_folder or 'your folder'}' and restore from clean backups.")
        if not agent_online:
            recs.append("Start the FolderGuard endpoint agent on your host machine so continuous file monitoring and folder snapshots remain live.")
        recs.extend([
            "Keep your whitelist tightly scoped in Settings so unknown executables triggering mass writes are immediately escalated.",
            "Maintain offline/immutable backups of critical folders and verify decryption keys stored via your registered email.",
            "Enforce 6-month password rotation and Multi-Factor OTP authentication for all admin, Active Shield, and Shiki-kan actions."
        ])
        for rec in recs:
            elements.append(Paragraph(f"• {html.escape(rec)}", styles['Normal']))
            elements.append(Spacer(1, 3))

        doc.build(elements)
    finally:
        for _, cpath in chart_entries:
            if os.path.exists(cpath):
                try: os.remove(cpath)
                except Exception: pass

    return pdf_path


@app.route('/api/admin/security-report', methods=['GET'])
@token_required
def get_security_report_pdf():
    user_id = g.user['user_id']
    target_user_id = request.args.get('user_id', type=int)
    is_admin = g.user.get('role') == 'admin'
    
    target_id_to_fetch = target_user_id if (is_admin and target_user_id) else user_id
    
    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id, email FROM users WHERE id = %s", (target_id_to_fetch,))
        user = cursor.fetchone()
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        raise e
    finally:
        try: cursor.close()
        except Exception: pass
        conn.close()

    if user:
        u_id = user["id"]
        u_email = user["email"]
    else:
        u_id = user_id
        u_email = g.user.get("email", "operator@selectshans.local")

    try:
        pdf_path = generate_pdf_report(u_id, u_email)
        if not pdf_path or not os.path.exists(pdf_path):
            return jsonify({"error": "Failed to generate security report PDF"}), 500
            
        @after_this_request
        def remove_file(response):
            try:
                if os.path.exists(pdf_path):
                    os.remove(pdf_path)
            except Exception as e:
                print(f"Error removing temp pdf: {e}")
            return response
            
        return send_file(
            pdf_path,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"SelectShans_Security_Report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route('/api/admin/realtime-stats', methods=['GET'])
@token_required
def get_realtime_stats():
    user_id = g.user['user_id']
        
    conn = pool.get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        # Calculate real anomaly score scoped to user (or global for admins)
        if g.user.get("role") == "admin":
            cursor.execute("SELECT COUNT(*) as count FROM alerts WHERE resolved = FALSE")
        else:
            cursor.execute("SELECT COUNT(*) as count FROM alerts WHERE resolved = FALSE AND (user_id = %s OR user_id IS NULL)", (user_id,))
        unresolved_alerts = cursor.fetchone()["count"]
        anomaly_score = min(100, unresolved_alerts * 25) if unresolved_alerts > 0 else 0
        
        # Files protected (count process whitelist)
        cursor.execute("SELECT COUNT(*) as count FROM process_whitelist")
        files_protected = cursor.fetchone()["count"]
        
        # Active connections (active detectors + active sessions)
        active_detectors_count = sum(1 for ping in _active_detectors.values() if (datetime.now(timezone.utc) - ping).total_seconds() < 15)
        
        active_sessions = 0
        try:
            cursor.execute("SELECT COUNT(*) as count FROM users WHERE is_online = TRUE AND last_active >= NOW() - INTERVAL '5 minutes'")
            active_sessions = cursor.fetchone()["count"]
        except Exception:
            try: conn.rollback()
            except Exception: pass
            active_sessions = 1

        active_connections = max(1, active_detectors_count + active_sessions)
        
        # Real-time chart data reflecting live anomaly telemetry
        chart_data = [{"name": i, "cpu": anomaly_score} for i in range(20)]
            
        return jsonify({
            "anomaly_score": anomaly_score,
            "files_protected": files_protected,
            "active_connections": active_connections,
            "chart_data": chart_data
        }), 200
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": str(e)}), 500
    finally:
        try: cursor.close()
        except Exception: pass
        conn.close()


def send_pdf_email(to_email, pdf_path):
    send_email_safe(
        to_email,
        "📊 SelectShans Daily Security Report",
        "Attached is your daily security report.",
        pdf_path
    )


def send_daily_summary():
    print("Running daily summary job...")
    prune_stale_telemetry_records(pool)

    conn = pool.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT DISTINCT user_id
            FROM detector_logs
            WHERE DATE(created_at) = CURRENT_DATE - INTERVAL '1 day'
        """)

        users = cursor.fetchall()

        for row in users:
            cursor.execute("SELECT email FROM users WHERE id=%s", (row["user_id"],))
            user = cursor.fetchone()

            if user:
                pdf_path = generate_pdf_report(row["user_id"], user["email"])
                if pdf_path:
                    send_pdf_email(user["email"], pdf_path)
                    try: os.remove(pdf_path)
                    except Exception: pass
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        print("Error in send_daily_summary:", e)
    finally:
        try: cursor.close()
        except Exception: pass
        conn.close()


# =====================================================
# TOKEN MANAGEMENT ENDPOINTS
# =====================================================

# Global tracking for active and passive sessions
_session_activity_lock = threading.Lock()
_active_user_last_seen = {}       # user_id -> datetime
_user_cumulative_extension = {}   # user_id -> total_extended_seconds (max 600s = 10 min)

# Network metrics caching (60s measurement window)
_net_metrics_cache = {
    "last_bytes_sent": 0,
    "last_bytes_recv": 0,
    "last_timestamp": 0,
    "current_mbps": None,
    "measured_window_sec": 60,
    "status": "UNAVAILABLE"
}

def update_network_metrics():
    """Lightweight real-world throughput measurement over sampling interval via psutil"""
    try:
        import psutil
        now = time.time()
        net_io = psutil.net_io_counters()
        total_bytes = net_io.bytes_sent + net_io.bytes_recv
        
        last_total = _net_metrics_cache["last_bytes_sent"] + _net_metrics_cache["last_bytes_recv"]
        last_t = _net_metrics_cache["last_timestamp"]
        
        if last_t > 0 and (now - last_t) >= 1.0:
            elapsed = now - last_t
            byte_diff = total_bytes - last_total
            if byte_diff >= 0:
                # Convert bytes/sec to Megabits per second (Mbps)
                mbps = round((byte_diff * 8) / (elapsed * 1_000_000), 2)
                _net_metrics_cache["current_mbps"] = mbps
                _net_metrics_cache["status"] = "MEASURED"
                _net_metrics_cache["measured_window_sec"] = int(elapsed)
        
        _net_metrics_cache["last_bytes_sent"] = net_io.bytes_sent
        _net_metrics_cache["last_bytes_recv"] = net_io.bytes_recv
        _net_metrics_cache["last_timestamp"] = now
    except Exception as e:
        _net_metrics_cache["status"] = "UNAVAILABLE"
        _net_metrics_cache["current_mbps"] = None

@app.route('/api/session/stats', methods=['GET'])
def get_session_stats():
    """
    Returns authentic server-scoped session metrics and real network throughput.
    Definitions:
      - Active Sessions: Users with verified activity within the active threshold (last 5 minutes)
      - Passive Sessions: Users logged in but idle/inactive between 5 and 30 minutes
      - Network Throughput: Measured server interface network load in Mbps
    """
    update_network_metrics()
    now_utc = datetime.now(timezone.utc)
    
    active_count = 0
    passive_count = 0

    with _session_activity_lock:
        # Prune very old entries (> 24 hours)
        stale_threshold = now_utc - timedelta(hours=24)
        to_prune = [uid for uid, dt in _active_user_last_seen.items() if dt < stale_threshold]
        for uid in to_prune:
            _active_user_last_seen.pop(uid, None)
            _user_cumulative_extension.pop(uid, None)

        for uid, last_dt in _active_user_last_seen.items():
            diff_seconds = (now_utc - last_dt).total_seconds()
            if diff_seconds <= 300:  # <= 5 min: Active
                active_count += 1
            elif diff_seconds <= 1800:  # 5 min - 30 min: Passive
                passive_count += 1

    # Ensure baseline includes any host detector pings
    active_detectors_count = sum(1 for ping in _active_detectors.values() if (now_utc - ping).total_seconds() < 30)

    # If database connection is active, cross-reference with users table
    try:
        conn = pool.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) as cnt FROM users WHERE is_online = TRUE AND last_active >= NOW() - INTERVAL '5 minutes'")
            db_active = cursor.fetchone()["cnt"]
            cursor.execute("SELECT COUNT(*) as cnt FROM users WHERE last_active >= NOW() - INTERVAL '30 minutes' AND last_active < NOW() - INTERVAL '5 minutes'")
            db_passive = cursor.fetchone()["cnt"]
            
            active_count = max(active_count, db_active)
            passive_count = max(passive_count, db_passive)
        except Exception:
            try: conn.rollback()
            except Exception: pass
        finally:
            try: cursor.close()
            except Exception: pass
            conn.close()
    except Exception:
        pass

    total_active_sessions = max(1, active_count)  # At least current session querying
    
    return jsonify({
        "status": "success",
        "timestamp": now_utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "metrics": {
            "active_sessions": total_active_sessions,
            "passive_sessions": passive_count,
            "active_detectors": active_detectors_count,
            "network_throughput_mbps": _net_metrics_cache["current_mbps"],
            "network_metrics_status": _net_metrics_cache["status"],
            "measurement_window_seconds": _net_metrics_cache["measured_window_sec"],
            "is_measured": _net_metrics_cache["status"] == "MEASURED"
        },
        "policy": {
            "max_extension_minutes": 10,
            "cumulative_max_minutes": 10,
            "description": "Each passive session extension grants a random duration bounded between 1 and 10 minutes, with a strict server-enforced cumulative limit of 10 minutes total per session."
        }
    }), 200

@app.route('/api/session/extend', methods=['POST'])
def extend_session():
    return jsonify({"error": "Session extension is disabled. Please log in again."}), 403

@app.route('/api/token/refresh', methods=['POST'])
def disabled_token_refresh():
    return jsonify({"error": "Token refresh is disabled."}), 403

@app.route('/api/alerts', methods=['GET'])
@token_required
def get_alerts():
    user_id = g.user['user_id']
    is_admin = g.user.get('role') == 'admin'
    action_token = request.headers.get("X-Action-Token", "")
    if not verify_scoped_action_token(action_token, "soar_panel", user_id, JWT_SECRET):
        return jsonify({"error": "Email OTP verification (soar_panel) is required to view SOAR alerts."}), 403

    conn = pool.get_connection()
    cursor = conn.cursor()
    try:
        if is_admin:
            cursor.execute("SELECT * FROM alerts ORDER BY timestamp DESC LIMIT 100")
        else:
            cursor.execute("SELECT * FROM alerts WHERE user_id = %s ORDER BY timestamp DESC LIMIT 100", (user_id,))
        alerts = cursor.fetchall()
        for a in alerts:
            if a.get("timestamp"):
                a["timestamp"] = a["timestamp"].isoformat()
        return jsonify(alerts), 200
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": str(e)}), 500
    finally:
        try: cursor.close()
        except Exception: pass
        conn.close()


@app.route('/api/alerts/<int:alert_id>/resolve', methods=['POST'])
@token_required
def resolve_alert(alert_id):
    user_id = g.user['user_id']
    is_admin = g.user.get('role') == 'admin'
    action_token = request.headers.get("X-Action-Token", "")
    if not verify_scoped_action_token(action_token, "soar_panel", user_id, JWT_SECRET):
        return jsonify({"error": "Email OTP verification (soar_panel) is required to resolve alerts."}), 403

    conn = pool.get_connection()
    cursor = conn.cursor()
    try:
        if is_admin:
            cursor.execute("UPDATE alerts SET resolved = TRUE WHERE id = %s", (alert_id,))
        else:
            cursor.execute("UPDATE alerts SET resolved = TRUE WHERE id = %s AND user_id = %s", (alert_id, user_id))
        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({"error": "Alert not found or unauthorized"}), 404
        cursor.execute(
            "INSERT INTO audit_log (user_id, action, description, ip_address) VALUES (%s, %s, %s, %s)",
            (user_id, "ALERT_RESOLVED", f"Alert #{alert_id} marked resolved via SOAR panel", request.remote_addr)
        )
        conn.commit()
        return jsonify({"status": "success", "message": f"Alert {alert_id} resolved"}), 200
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        return jsonify({"error": str(e)}), 500
    finally:
        try: cursor.close()
        except Exception: pass
        conn.close()





@app.route('/api/cron/daily-summary', methods=['GET', 'POST'])
def run_daily_summary():
    """Endpoint for Vercel Cron to trigger daily summary."""
    auth_header = request.headers.get("Authorization")
    cron_secret = os.getenv("CRON_SECRET")
    
    if not cron_secret:
        return jsonify({"error": "Cron secret not configured"}), 500
        
    expected_header = f"Bearer {cron_secret}"
    
    if not auth_header or not hmac.compare_digest(auth_header, expected_header):
        return jsonify({"error": "Unauthorized"}), 401
        
    send_daily_summary()
    return jsonify({"status": "daily summary job completed"}), 200



# =====================================================
# RUN SERVER
# =====================================================

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    debug_mode = (os.getenv("APP_ENV", APP_ENV).lower() != "production") and (os.getenv("ALLOW_DEBUG", "").lower() == "true")
    app.run(host="0.0.0.0", port=port, debug=debug_mode)
