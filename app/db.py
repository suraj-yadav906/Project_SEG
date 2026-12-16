"""PyMySQL database connection pool, parameterized query, and transaction helpers."""

from contextlib import contextmanager
import os
import queue
import tempfile
import threading
import time
from flask import current_app, g, has_request_context, request, session
import pymysql
import pymysql.cursors

_POOL_LOCK = threading.Lock()
_POOLS = {}


def build_ssl_options(cfg):
    """Build PyMySQL SSL options for cloud MySQL hosts such as Aiven."""
    ca_path = (cfg.get("MYSQL_SSL_CA") or "").strip()
    ca_pem = (cfg.get("MYSQL_SSL_CA_PEM") or "").strip()
    ssl_enabled = bool(cfg.get("MYSQL_SSL_ENABLED")) or bool(ca_path) or bool(ca_pem)
    if not ssl_enabled:
        return None

    if ca_path:
        if not os.path.isabs(ca_path):
            ca_path = os.path.abspath(ca_path)
        if os.path.isfile(ca_path):
            return {"ca": ca_path}

    if ca_pem:
        normalized_pem = ca_pem.replace("\\n", "\n")
        pem_file = os.path.join(tempfile.gettempdir(), "seg_mysql_ca.pem")
        existing = None
        if os.path.isfile(pem_file):
            with open(pem_file, "r", encoding="utf-8") as fh:
                existing = fh.read()
        if existing != normalized_pem:
            with open(pem_file, "w", encoding="utf-8") as fh:
                fh.write(normalized_pem)
        return {"ca": pem_file}

    return {}


def create_connection(app_config=None):
    """Open a new PyMySQL connection configured for utf8mb4, DictCursor, and autocommit=True."""
    cfg = app_config or current_app.config
    kwargs = {
        "host": cfg["MYSQL_HOST"],
        "port": int(cfg["MYSQL_PORT"]),
        "user": cfg["MYSQL_USER"],
        "password": cfg["MYSQL_PASSWORD"],
        "database": cfg["MYSQL_DB"],
        "charset": "utf8mb4",
        "cursorclass": pymysql.cursors.DictCursor,
        "autocommit": True,
        "connect_timeout": 10,
    }
    ssl_opts = build_ssl_options(cfg)
    if ssl_opts is not None:
        kwargs["ssl"] = ssl_opts
    return pymysql.connect(**kwargs)


def _get_pool():
    """Return a thread-safe LifoQueue connection pool for the current non-testing app."""
    cfg = current_app.config
    if cfg.get("TESTING"):
        return None
    key = (
        id(current_app._get_current_object()),
        cfg.get("MYSQL_HOST"),
        int(cfg.get("MYSQL_PORT", 3306)),
        cfg.get("MYSQL_USER"),
        cfg.get("MYSQL_DB"),
    )
    pool = _POOLS.get(key)
    if pool is None:
        with _POOL_LOCK:
            pool = _POOLS.get(key)
            if pool is None:
                pool = queue.LifoQueue(maxsize=16)
                _POOLS[key] = pool
    return pool


def get_client_ip():
    """Return the client IP address safely."""
    if not has_request_context():
        return None
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45]
    return (request.remote_addr or "")[:45] or None


def sync_audit_session_vars(conn, force=False):
    """Pass current user ID and IP to MySQL session vars when writes occur."""
    user_id = session.get("user_id") if has_request_context() else None
    ip_addr = get_client_ip()
    marker = (user_id, ip_addr)
    if not force and has_request_context() and getattr(g, "_audit_synced_marker", None) == marker:
        return
    with conn.cursor() as cur:
        cur.execute(
            "SET @app_user_id = %s, @app_ip_address = %s",
            (user_id, ip_addr),
        )
    if has_request_context():
        g._audit_synced_marker = marker


def get_db():
    """Return the request-scoped MySQL connection, reusing from pool without redundant pings."""
    if "db_conn" not in g:
        pool = _get_pool()
        conn = None
        now = time.monotonic()
        if pool is not None:
            while True:
                try:
                    candidate, last_used = pool.get_nowait()
                except queue.Empty:
                    break
                try:
                    if candidate.open:
                        # Skip network COM_PING round-trip if connection was used recently
                        if (now - last_used) > 25.0:
                            candidate.ping(reconnect=True)
                        conn = candidate
                        break
                except Exception:
                    try:
                        candidate.close()
                    except Exception:
                        pass
        if conn is None:
            conn = create_connection()
        g.db_conn = conn
        g.in_transaction = False
        g._audit_synced_marker = None
    conn = g.db_conn
    if not conn.open:
        conn.ping(reconnect=True)
        g._audit_synced_marker = None
    return conn


def close_db(_exception=None):
    """Return healthy connection to the pool or close on teardown."""
    conn = g.pop("db_conn", None)
    was_in_tx = g.pop("in_transaction", False)
    g.pop("_audit_synced_marker", None)
    if conn is None:
        return
    try:
        if conn.open and was_in_tx:
            conn.rollback()
    except Exception:
        pass

    pool = _get_pool()
    if pool is not None and conn.open:
        try:
            conn.autocommit(True)
            pool.put_nowait((conn, time.monotonic()))
            return
        except Exception:
            pass
    if conn.open:
        conn.close()


@contextmanager
def transaction():
    """Run multiple SQL statements in a single atomic database transaction."""
    conn = get_db()
    if getattr(g, "in_transaction", False):
        yield conn
        return

    g.in_transaction = True
    try:
        conn.begin()
        sync_audit_session_vars(conn)
        yield conn
        conn.commit()
    except Exception:
        if conn.open:
            conn.rollback()
        raise
    finally:
        g.in_transaction = False
        if conn.open:
            conn.autocommit(True)


def _run_select(sql, params, fetch_one):
    """Run a SELECT query with automatic single reconnect if an idle pooled socket dropped."""
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return cur.fetchone() if fetch_one else cur.fetchall()
    except pymysql.err.OperationalError as exc:
        if getattr(g, "in_transaction", False) or exc.args[0] not in (2006, 2013):
            raise
        try:
            conn.close()
        except Exception:
            pass
        g.pop("db_conn", None)
        g._audit_synced_marker = None
        conn = get_db()
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return cur.fetchone() if fetch_one else cur.fetchall()


def query_all(sql, params=None):
    """Execute a parameterized SELECT query and return all rows as dicts."""
    return _run_select(sql, params, fetch_one=False)


def query_one(sql, params=None):
    """Execute a parameterized SELECT query and return one row or None."""
    return _run_select(sql, params, fetch_one=True)


def execute(sql, params=None):
    """Execute a parameterized INSERT/UPDATE statement and return lastrowid & rowcount."""
    conn = get_db()
    sync_audit_session_vars(conn)
    with conn.cursor() as cur:
        rowcount = cur.execute(sql, params or ())
        lastrowid = cur.lastrowid
    return {"rowcount": rowcount, "lastrowid": lastrowid}
