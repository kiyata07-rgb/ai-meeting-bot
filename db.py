"""
Universal Database Module for Meeting Bot (Phase 2.1)
Supports SQLite (local file) and PostgreSQL (Railway / Neon / Supabase) seamlessly.
"""

import os
import json
import sqlite3
import datetime
import zoneinfo
import logging
import time
from werkzeug.security import generate_password_hash, check_password_hash

logger = logging.getLogger("db")
BANGKOK_TZ = zoneinfo.ZoneInfo("Asia/Bangkok")
WORKSPACE_DIR = os.path.dirname(os.path.abspath(__file__))
SQLITE_DB_PATH = os.path.join(WORKSPACE_DIR, "meeting_bot.db")

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(WORKSPACE_DIR, ".env"))
except Exception:
    pass

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
DATABASE_PASSWORD = os.environ.get("DATABASE_PASSWORD", "").strip()

import urllib.parse
import re

if DATABASE_PASSWORD and "[YOUR-PASSWORD]" in DATABASE_URL:
    encoded_pw = urllib.parse.quote(DATABASE_PASSWORD, safe="")
    DATABASE_URL = DATABASE_URL.replace("[YOUR-PASSWORD]", encoded_pw)

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

if DATABASE_URL and ("supabase.co" in DATABASE_URL or "pooler.supabase.com" in DATABASE_URL) and "sslmode=" not in DATABASE_URL:
    sep = "&" if "?" in DATABASE_URL else "?"
    DATABASE_URL += f"{sep}sslmode=require"

# Prepare fallback pooler URL for Supabase if direct IPv6 connection fails
_FALLBACK_POOLER_URL = None
if DATABASE_URL and "supabase.co" in DATABASE_URL:
    m = re.search(r"postgresql://([^:]+):([^@]+)@db\.([a-zA-Z0-9_-]+)\.supabase\.co(?::(\d+))?/([^?]+)", DATABASE_URL)
    if m:
        u, p, ref, port, dbname = m.groups()
        pooler_user = f"postgres.{ref}" if "." not in u else u
        _FALLBACK_POOLER_URL = f"postgresql://{pooler_user}:{p}@aws-0-ap-southeast-1.pooler.supabase.com:5432/{dbname}?sslmode=require"
        # On Windows / IPv4 environments, direct IPv6 host resolution times out; prefer pooler directly
        import sys
        if sys.platform == "win32":
            DATABASE_URL = _FALLBACK_POOLER_URL

_USE_POSTGRES = False
_PG_MODULE = None

if DATABASE_URL and "[YOUR-PASSWORD]" not in DATABASE_URL:
    try:
        import psycopg2
        import psycopg2.extras
        _PG_MODULE = psycopg2
        _USE_POSTGRES = True
        logger.info("Universal DB: Initialized with PostgreSQL backend.")
    except ImportError:
        logger.warning("Universal DB: DATABASE_URL is set but psycopg2 is not installed. Falling back to SQLite.")
        _USE_POSTGRES = False
elif DATABASE_URL and "[YOUR-PASSWORD]" in DATABASE_URL:
    logger.warning("Universal DB: DATABASE_URL contains placeholder [YOUR-PASSWORD]. Please set DATABASE_PASSWORD in .env. Falling back to SQLite.")

import threading
_PG_POOL = None
_PG_POOL_LOCK = threading.Lock()

def _get_pg_pool():
    """Lazily initialize and return a ThreadedConnectionPool for PostgreSQL."""
    global _PG_POOL, DATABASE_URL
    if _PG_POOL is not None:
        return _PG_POOL
    with _PG_POOL_LOCK:
        if _PG_POOL is not None:
            return _PG_POOL
        from psycopg2.pool import ThreadedConnectionPool
        try:
            _PG_POOL = ThreadedConnectionPool(minconn=1, maxconn=10, dsn=DATABASE_URL)
            logger.info("Universal DB: ThreadedConnectionPool established.")
            return _PG_POOL
        except Exception as e:
            err_str = str(e).lower()
            if _FALLBACK_POOLER_URL and ("could not translate host name" in err_str or "temporary failure" in err_str or "timeout" in err_str or "connection to server" in err_str):
                logger.warning(f"Direct connection to Supabase failed ({e}). Initializing ThreadedConnectionPool via Supabase IPv4 Pooler...")
                DATABASE_URL = _FALLBACK_POOLER_URL
                _PG_POOL = ThreadedConnectionPool(minconn=1, maxconn=10, dsn=DATABASE_URL)
                logger.info("Universal DB: ThreadedConnectionPool established via IPv4 Pooler.")
                return _PG_POOL
            raise

class PooledConnectionWrapper:
    """Wraps a pooled connection so close() returns it to the pool instead of closing the socket."""
    def __init__(self, conn, pool):
        self._conn = conn
        self._pool = pool
        self._returned = False

    def close(self):
        if not self._returned:
            self._returned = True
            if self._pool and self._conn:
                try:
                    if getattr(self._conn, "closed", 0) != 0:
                        self._pool.putconn(self._conn, close=True)
                    else:
                        if hasattr(_PG_MODULE, "extensions") and self._conn.status == _PG_MODULE.extensions.STATUS_IN_TRANSACTION:
                            self._conn.rollback()
                        self._pool.putconn(self._conn)
                except Exception:
                    try:
                        self._pool.putconn(self._conn, close=True)
                    except Exception:
                        pass

    def __enter__(self):
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return self._conn.__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()

    def __getattr__(self, name):
        return getattr(self._conn, name)

def get_connection():
    """Return a database connection appropriate for the active backend with auto-pooler fallback and connection pooling."""
    global DATABASE_URL
    if _USE_POSTGRES and _PG_MODULE:
        pool = _get_pg_pool()
        conn = pool.getconn()
        if getattr(conn, "closed", 0) != 0:
            try:
                pool.putconn(conn, close=True)
            except Exception:
                pass
            conn = pool.getconn()
        return PooledConnectionWrapper(conn, pool)
    else:
        conn = sqlite3.connect(SQLITE_DB_PATH, timeout=20.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
        except Exception:
            pass
        return conn

class PingResult(dict):
    """Result object supporting both dict access (.get('ok'), ['ok']) and tuple unpacking."""
    def __iter__(self):
        return iter((self.get("ok"), self.get("latency_ms"), self.get("backend"), self.get("error")))

def ping_database():
    """
    Test database connection by executing a quick SELECT 1 query.
    Returns: PingResult dict {"ok": bool, "latency_ms": int, "backend": str, "error": str or None}
    """
    t0 = time.time()
    backend = "postgresql" if _USE_POSTGRES else "sqlite"
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT 1;")
            res = cur.fetchone()
            latency = int((time.time() - t0) * 1000)
            if res:
                return PingResult({"ok": True, "latency_ms": latency, "backend": backend, "error": None})
            return PingResult({"ok": False, "latency_ms": latency, "backend": backend, "error": "Empty response from database"})
    except Exception as e:
        latency = int((time.time() - t0) * 1000)
        return PingResult({"ok": False, "latency_ms": latency, "backend": backend, "error": str(e)})

def execute_query(sql, params=None, fetch="all", commit=False):
    """
    Execute an SQL query with parameter normalization (? -> %s for Postgres).
    fetch options: 'all', 'one', 'none', 'insert_id'
    """
    conn = get_connection()
    try:
        cursor = conn.cursor()
        query = sql
        if _USE_POSTGRES:
            # Convert ? placeholders to %s for PostgreSQL
            query = sql.replace("?", "%s")

        cursor.execute(query, params or ())

        result = None
        if commit:
            conn.commit()

        if fetch == "all":
            rows = cursor.fetchall()
            if _USE_POSTGRES:
                # Convert tuple rows to dict using column names
                colnames = [desc[0] for desc in cursor.description] if cursor.description else []
                result = [dict(zip(colnames, row)) for row in rows]
            else:
                result = [dict(row) for row in rows]
        elif fetch == "one":
            row = cursor.fetchone()
            if row:
                if _USE_POSTGRES:
                    colnames = [desc[0] for desc in cursor.description]
                    result = dict(zip(colnames, row))
                else:
                    result = dict(row)
            else:
                result = None
        elif fetch == "insert_id":
            if _USE_POSTGRES:
                # For postgres, RETURNING id is used or cursor.lastrowid
                result = cursor.fetchone()[0] if cursor.description else None
            else:
                result = cursor.lastrowid

        cursor.close()
        return result
    except Exception as e:
        if commit:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.error(f"DB Error executing '{sql[:60]}...': {e}")
        raise
    finally:
        conn.close()

def init_db():
    """Create initial schema if not exists and seed default Admin account."""
    if _USE_POSTGRES:
        create_users = """
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            email VARCHAR(255) UNIQUE NOT NULL,
            password_hash VARCHAR(255) NOT NULL,
            full_name VARCHAR(255) NOT NULL,
            nickname VARCHAR(100) NOT NULL,
            department VARCHAR(150),
            role VARCHAR(50) DEFAULT 'user',
            status VARCHAR(50) DEFAULT 'pending',
            line_user_id VARCHAR(100),
            created_at VARCHAR(100) NOT NULL,
            approved_at VARCHAR(100),
            approved_by VARCHAR(255)
        );
        """
        create_settings = """
        CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER PRIMARY KEY,
            aliases TEXT DEFAULT '[]',
            morning_briefing_time VARCHAR(20) DEFAULT '08:30',
            notify_line BOOLEAN DEFAULT TRUE,
            calendar_id VARCHAR(255) DEFAULT '',
            updated_at VARCHAR(100)
        );
        """
        create_tokens = """
        CREATE TABLE IF NOT EXISTS user_tokens (
            user_id INTEGER PRIMARY KEY,
            token_json TEXT,
            updated_at VARCHAR(100)
        );
        """
        create_meeting_notes = """
        CREATE TABLE IF NOT EXISTS meeting_notes (
            id SERIAL PRIMARY KEY,
            event_id VARCHAR(255) UNIQUE NOT NULL,
            user_id INTEGER,
            notes TEXT,
            updated_at VARCHAR(100)
        );
        """
    else:
        create_users = """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            full_name TEXT NOT NULL,
            nickname TEXT NOT NULL,
            department TEXT,
            role TEXT DEFAULT 'user',
            status TEXT DEFAULT 'pending',
            line_user_id TEXT,
            created_at TEXT NOT NULL,
            approved_at TEXT,
            approved_by TEXT
        );
        """
        create_settings = """
        CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER PRIMARY KEY,
            aliases TEXT DEFAULT '[]',
            morning_briefing_time TEXT DEFAULT '08:30',
            notify_line INTEGER DEFAULT 1,
            calendar_id TEXT DEFAULT '',
            updated_at TEXT
        );
        """
        create_tokens = """
        CREATE TABLE IF NOT EXISTS user_tokens (
            user_id INTEGER PRIMARY KEY,
            token_json TEXT,
            updated_at TEXT
        );
        """
        create_meeting_notes = """
        CREATE TABLE IF NOT EXISTS meeting_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT UNIQUE NOT NULL,
            user_id INTEGER,
            notes TEXT,
            updated_at TEXT
        );
        """

    execute_query(create_users, commit=True, fetch="none")
    execute_query(create_settings, commit=True, fetch="none")
    execute_query(create_tokens, commit=True, fetch="none")
    execute_query(create_meeting_notes, commit=True, fetch="none")

    # Safe column migration for existing tables
    try:
        if _USE_POSTGRES:
            execute_query("ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS calendar_id VARCHAR(255) DEFAULT ''", commit=True, fetch="none")
        else:
            execute_query("ALTER TABLE user_settings ADD COLUMN calendar_id TEXT DEFAULT ''", commit=True, fetch="none")
    except Exception:
        pass

    # Ensure performance indexes exist
    indexes = [
        "CREATE INDEX IF NOT EXISTS idx_users_line_user_id ON users(line_user_id);",
        "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);",
        "CREATE INDEX IF NOT EXISTS idx_users_status ON users(status);",
        "CREATE INDEX IF NOT EXISTS idx_meeting_notes_event ON meeting_notes(event_id);"
    ]
    for idx_sql in indexes:
        try:
            execute_query(idx_sql, commit=True, fetch="none")
        except Exception:
            pass

    # Seed Admin Account if no admin exists
    seed_default_admin()

def seed_default_admin():
    """Ensure default Super Admin (Nong Pond) exists in the database."""
    admin_emails = ["pond@merudy.com", "nattakorn@merudy.com"]
    admin_user = None
    for em in admin_emails:
        u = get_user_by_email(em)
        if u:
            admin_user = u
            break

    if not admin_user:
        now_str = datetime.datetime.now(BANGKOK_TZ).isoformat()
        primary_admin_email = os.environ.get("ADMIN_EMAIL", "admin@example.com").strip().lower()
        initial_pw = os.environ.get("ADMIN_INITIAL_PASSWORD", "changeme123").strip()
        pw_hash = generate_password_hash(initial_pw)
        line_uid = os.environ.get("LINE_USER_ID", "").strip()

        create_sql = """
        INSERT INTO users (email, password_hash, full_name, nickname, department, role, status, line_user_id, created_at, approved_at, approved_by)
        VALUES (?, ?, ?, ?, ?, 'admin', 'active', ?, ?, ?, 'system')
        """
        execute_query(create_sql, (
            primary_admin_email,
            pw_hash,
            os.environ.get("ADMIN_FULL_NAME", "Admin User"),
            os.environ.get("ADMIN_NICKNAME", "Admin"),
            "Software Tester (QA)",
            line_uid,
            now_str,
            now_str
        ), commit=True, fetch="none")

        new_admin = get_user_by_email(primary_admin_email)
        if new_admin:
            # Seed admin settings with common aliases
            admin_aliases = json.dumps(["ปอนด์", "น้องปอนด์", "pond", "nattakorn"], ensure_ascii=False)
            set_user_settings(new_admin["id"], aliases=admin_aliases)
            logger.info(f"Universal DB: Created initial Admin account: {primary_admin_email}")

# ================= USER OPERATIONS =================

def get_user_by_email(email):
    """Retrieve user record by email (case-insensitive)."""
    if not email:
        return None
    sql = "SELECT * FROM users WHERE LOWER(email) = LOWER(?) LIMIT 1"
    return execute_query(sql, (email.strip(),), fetch="one")

def get_user_by_id(user_id):
    """Retrieve user record by integer ID."""
    sql = "SELECT * FROM users WHERE id = ? LIMIT 1"
    return execute_query(sql, (user_id,), fetch="one")

def get_user_by_line_id(line_user_id):
    """Retrieve active user linked to a LINE user ID."""
    if not line_user_id:
        return None
    sql = "SELECT * FROM users WHERE line_user_id = ? AND status = 'active' LIMIT 1"
    return execute_query(sql, (line_user_id.strip(),), fetch="one")

def get_attendees_line_recipients(attendee_emails):
    """
    Given a list of attendee email strings, return a list of dicts:
    [{'user_id': int, 'email': str, 'nickname': str, 'full_name': str, 'line_user_id': str}]
    only for active users with non-empty line_user_id and notify_line=True.
    """
    if not attendee_emails:
        return []

    clean_emails = list(set([e.strip().lower() for e in attendee_emails if e and "@" in e]))
    if not clean_emails:
        return []

    recipients = []
    for em in clean_emails:
        u = get_user_by_email(em)
        if u and u.get("status") == "active" and u.get("line_user_id"):
            settings = get_user_settings(u["id"])
            if settings and settings.get("notify_line") is False:
                continue
            recipients.append({
                "user_id": u["id"],
                "email": u["email"],
                "nickname": u.get("nickname") or u.get("full_name") or em,
                "full_name": u.get("full_name", ""),
                "line_user_id": u["line_user_id"].strip()
            })
    return recipients

def create_user(email, password, full_name, nickname, department="", role="user", status="pending"):
    """
    Create a new user. Password will be securely hashed with werkzeug.
    Returns the created user record as dict.
    """
    clean_email = email.strip().lower()
    existing = get_user_by_email(clean_email)
    if existing:
        raise ValueError(f"อีเมล '{clean_email}' มีผู้ใช้งานในระบบแล้ว")

    pw_hash = generate_password_hash(password)
    now_str = datetime.datetime.now(BANGKOK_TZ).isoformat()

    sql = """
    INSERT INTO users (email, password_hash, full_name, nickname, department, role, status, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """
    execute_query(sql, (clean_email, pw_hash, full_name.strip(), nickname.strip(), department.strip(), role, status, now_str), commit=True, fetch="none")
    user = get_user_by_email(clean_email)

    # Initialize default settings with nickname as initial alias
    if user:
        initial_aliases = json.dumps([nickname.strip()], ensure_ascii=False)
        set_user_settings(user["id"], aliases=initial_aliases)

    return user

def authenticate_user(email, password):
    """
    Verify credentials and return user dict if successful.
    Raises ValueError with descriptive Thai message on failure or pending/rejected status.
    """
    clean_email = email.strip().lower()
    user = get_user_by_email(clean_email)
    if not user:
        raise ValueError("ไม่พบบัญชีผู้ใช้งานนี้ในระบบ")

    if not check_password_hash(user["password_hash"], password):
        raise ValueError("รหัสผ่านไม่ถูกต้อง")

    if user["status"] == "pending":
        raise ValueError("บัญชีของคุณอยู่ระหว่างรอการอนุมัติจากคุณปอนด์ (Admin)")
    elif user["status"] == "rejected":
        raise ValueError("บัญชีนี้ไม่ได้รับการอนุมัติ กรุณาติดต่อคุณปอนด์ (Admin)")
    elif user["status"] == "suspended":
        raise ValueError("บัญชีนี้ถูกระงับการใช้งานชั่วคราว กรุณาติดต่อ Admin")

    return user

def update_user_status(user_id, status, approved_by=None):
    """Update user status ('active', 'pending', 'rejected', 'suspended')."""
    now_str = datetime.datetime.now(BANGKOK_TZ).isoformat()
    sql = """
    UPDATE users SET status = ?, approved_at = ?, approved_by = ? WHERE id = ?
    """
    execute_query(sql, (status, now_str if status == "active" else None, approved_by, user_id), commit=True, fetch="none")
    return get_user_by_id(user_id)

def get_all_users():
    """Return all users ordered by creation date descending."""
    sql = "SELECT id, email, full_name, nickname, department, role, status, line_user_id, created_at, approved_at, approved_by FROM users ORDER BY id DESC"
    return execute_query(sql, fetch="all")

def get_pending_users():
    """Return all users with pending status."""
    sql = "SELECT id, email, full_name, nickname, department, role, status, created_at FROM users WHERE status = 'pending' ORDER BY id ASC"
    return execute_query(sql, fetch="all")

def update_user_profile(user_id, full_name=None, nickname=None, department=None):
    """Update profile fields for a user."""
    user = get_user_by_id(user_id)
    if not user:
        return None
    fn = full_name.strip() if full_name is not None else user["full_name"]
    nn = nickname.strip() if nickname is not None else user["nickname"]
    dept = department.strip() if department is not None else user["department"]

    sql = "UPDATE users SET full_name = ?, nickname = ?, department = ? WHERE id = ?"
    execute_query(sql, (fn, nn, dept, user_id), commit=True, fetch="none")
    return get_user_by_id(user_id)

def update_user_password(user_id, new_password):
    """Change a user's password."""
    if len(new_password) < 6:
        raise ValueError("รหัสผ่านต้องมีความยาวอย่างน้อย 6 ตัวอักษร")
    pw_hash = generate_password_hash(new_password)
    sql = "UPDATE users SET password_hash = ? WHERE id = ?"
    execute_query(sql, (pw_hash, user_id), commit=True, fetch="none")
    return True

def link_user_line_id(user_id, line_user_id):
    """Link a LINE User ID to a user account."""
    sql = "UPDATE users SET line_user_id = ? WHERE id = ?"
    execute_query(sql, (line_user_id.strip() if line_user_id else None, user_id), commit=True, fetch="none")
    return get_user_by_id(user_id)

def get_user_by_line_id(line_user_id):
    """Retrieve user record by LINE User ID."""
    if not line_user_id:
        return None
    sql = "SELECT * FROM users WHERE line_user_id = ? LIMIT 1"
    return execute_query(sql, (line_user_id.strip(),), fetch="one")

def delete_user(user_id):
    """Permanently delete a user and all related records by user_id."""
    if not user_id:
        return False
    try:
        execute_query("DELETE FROM user_settings WHERE user_id = ?", (user_id,), commit=True, fetch="none")
        execute_query("DELETE FROM user_tokens WHERE user_id = ?", (user_id,), commit=True, fetch="none")
        execute_query("DELETE FROM meeting_notes WHERE user_id = ?", (user_id,), commit=True, fetch="none")
        execute_query("DELETE FROM users WHERE id = ?", (user_id,), commit=True, fetch="none")
        logger.info(f"Universal DB: Deleted user #{user_id}")
        return True
    except Exception as e:
        logger.error(f"Error deleting user #{user_id}: {e}")
        return False

def cleanup_test_users():
    """
    Purge all test/dummy users from database (e.g. postback_test_*, testuser_*, supabase_test@*).
    Strictly preserves legitimate real users (pond@merudy.com, predee.c@merudy.com, and legitimate corporate accounts).
    Uses a single batch transaction for lightning-fast performance.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        find_sql = """
        SELECT id FROM users 
        WHERE id != 1 AND (
            LOWER(email) LIKE ? 
            OR LOWER(email) LIKE ?
            OR LOWER(email) LIKE ?
            OR LOWER(email) LIKE ?
        )
        """
        if _USE_POSTGRES:
            find_sql = find_sql.replace("?", "%s")
        params = ('postback_test_%', 'testuser_%', '%supabase_test%', 'test_%@merudy.com')
        cur.execute(find_sql, params)
        rows = cur.fetchall()
        test_ids = [r[0] if isinstance(r, (list, tuple)) else r["id"] for r in rows]
        if not test_ids:
            cur.close()
            conn.close()
            return 0

        placeholders = ",".join(["%s" if _USE_POSTGRES else "?"] * len(test_ids))
        cur.execute(f"DELETE FROM user_settings WHERE user_id IN ({placeholders})", test_ids)
        cur.execute(f"DELETE FROM user_tokens WHERE user_id IN ({placeholders})", test_ids)
        cur.execute(f"DELETE FROM meeting_notes WHERE user_id IN ({placeholders})", test_ids)
        cur.execute(f"DELETE FROM users WHERE id IN ({placeholders})", test_ids)
        conn.commit()
        cur.close()
        logger.info(f"Universal DB: Batch cleaned up {len(test_ids)} test users successfully.")
        return len(test_ids)
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        logger.error(f"Error cleaning up test users: {e}")
        return 0
    finally:
        conn.close()


def get_active_calendar_users():
    """
    Retrieve all active users along with their configured calendar_id and aliases.
    Useful for multi-calendar synchronization and UI selectors.
    """
    sql = """
    SELECT u.id, u.email, u.full_name, u.nickname, u.role, u.department, u.line_user_id,
           COALESCE(s.calendar_id, '') as calendar_id,
           COALESCE(s.aliases, '[]') as aliases
    FROM users u
    LEFT JOIN user_settings s ON u.id = s.user_id
    WHERE u.status = 'active'
    ORDER BY u.role DESC, u.id ASC
    """
    rows = execute_query(sql, fetch="all") or []
    result = []
    for r in rows:
        try:
            aliases = json.loads(r["aliases"]) if r.get("aliases") else []
        except Exception:
            aliases = []

        cal_id = r.get("calendar_id", "").strip()
        if not cal_id:
            # Default: primary for admin, email for team members
            cal_id = "primary" if r.get("role") == "admin" else r.get("email", "")

        result.append({
            "id": r["id"],
            "email": r["email"],
            "full_name": r["full_name"],
            "nickname": r["nickname"],
            "role": r["role"],
            "department": r.get("department", ""),
            "line_user_id": r.get("line_user_id"),
            "calendar_id": cal_id,
            "aliases": aliases
        })
    return result

# ================= USER SETTINGS & ALIASES =================

def get_user_settings(user_id):
    """Retrieve settings for a user, returning default if not set."""
    sql = "SELECT * FROM user_settings WHERE user_id = ? LIMIT 1"
    res = execute_query(sql, (user_id,), fetch="one")
    if not res:
        return {
            "user_id": user_id,
            "aliases": [],
            "morning_briefing_time": "08:30",
            "notify_line": True,
            "calendar_id": ""
        }
    try:
        aliases = json.loads(res["aliases"]) if res.get("aliases") else []
    except Exception:
        aliases = []
    return {
        "user_id": user_id,
        "aliases": aliases,
        "morning_briefing_time": res.get("morning_briefing_time", "08:30"),
        "notify_line": bool(res.get("notify_line", 1)),
        "calendar_id": res.get("calendar_id", "") or ""
    }

def set_user_settings(user_id, aliases=None, morning_briefing_time=None, notify_line=None, calendar_id=None):
    """Insert or update user settings."""
    existing = execute_query("SELECT user_id FROM user_settings WHERE user_id = ? LIMIT 1", (user_id,), fetch="one")
    now_str = datetime.datetime.now(BANGKOK_TZ).isoformat()

    alias_json = json.dumps(aliases, ensure_ascii=False) if isinstance(aliases, list) else aliases

    if existing:
        updates = []
        params = []
        if alias_json is not None:
            updates.append("aliases = ?")
            params.append(alias_json)
        if morning_briefing_time is not None:
            updates.append("morning_briefing_time = ?")
            params.append(morning_briefing_time)
        if notify_line is not None:
            updates.append("notify_line = ?")
            params.append(True if notify_line else False)
        if calendar_id is not None:
            updates.append("calendar_id = ?")
            params.append(calendar_id.strip())
        updates.append("updated_at = ?")
        params.append(now_str)
        params.append(user_id)

        sql = f"UPDATE user_settings SET {', '.join(updates)} WHERE user_id = ?"
        execute_query(sql, tuple(params), commit=True, fetch="none")
    else:
        sql = """
        INSERT INTO user_settings (user_id, aliases, morning_briefing_time, notify_line, calendar_id, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """
        execute_query(sql, (
            user_id,
            alias_json or "[]",
            morning_briefing_time or "08:30",
            True if (notify_line is None or notify_line) else False,
            (calendar_id or "").strip(),
            now_str
        ), commit=True, fetch="none")

    return get_user_settings(user_id)

def get_meeting_notes(event_id):
    """Retrieve talking points/notes for a specific event."""
    if not event_id:
        return {"notes": "", "updated_at": ""}
    query = "SELECT notes, updated_at FROM meeting_notes WHERE event_id = %s" if _USE_POSTGRES else "SELECT notes, updated_at FROM meeting_notes WHERE event_id = ?"
    row = execute_query(query, (event_id,), fetch="one")
    if row:
        if isinstance(row, dict):
            return {"notes": row.get("notes") or "", "updated_at": row.get("updated_at") or ""}
        return {"notes": row[0] or "", "updated_at": row[1] or ""}
    return {"notes": "", "updated_at": ""}

def save_meeting_notes(event_id, notes, user_id=None):
    """Save or update talking points/notes for a specific event."""
    if not event_id:
        return {"status": "error", "message": "Missing event_id"}
    now_str = datetime.datetime.now(BANGKOK_TZ).isoformat()
    existing = get_meeting_notes(event_id)
    if existing.get("updated_at"):
        query = "UPDATE meeting_notes SET notes = %s, user_id = %s, updated_at = %s WHERE event_id = %s" if _USE_POSTGRES else "UPDATE meeting_notes SET notes = ?, user_id = ?, updated_at = ? WHERE event_id = ?"
        execute_query(query, (notes, user_id, now_str, event_id), commit=True, fetch="none")
    else:
        query = "INSERT INTO meeting_notes (event_id, user_id, notes, updated_at) VALUES (%s, %s, %s, %s)" if _USE_POSTGRES else "INSERT INTO meeting_notes (event_id, user_id, notes, updated_at) VALUES (?, ?, ?, ?)"
        execute_query(query, (event_id, user_id, notes, now_str), commit=True, fetch="none")
    return {"status": "ok", "notes": notes, "updated_at": now_str}

# Initialize on module import
try:
    init_db()
except Exception as _e:
    logger.error(f"Error initializing DB schema on startup: {_e}")
