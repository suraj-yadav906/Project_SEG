"""PyMySQL database connection, parameterized query, and transaction helpers."""

from contextlib import contextmanager
from flask import current_app, g, has_request_context, request, session
import pymysql
import pymysql.cursors


def create_connection(app_config=None):
    """Open a new PyMySQL connection configured for utf8mb4 and DictCursor."""
    cfg = app_config or current_app.config
    return pymysql.connect(
        host=cfg["MYSQL_HOST"],
        port=int(cfg["MYSQL_PORT"]),
        user=cfg["MYSQL_USER"],
        password=cfg["MYSQL_PASSWORD"],
        database=cfg["MYSQL_DB"],
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
    )


def get_client_ip():
    """Return the client IP address safely."""
    if not has_request_context():
        return None
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45]
    return (request.remote_addr or "")[:45] or None


def sync_audit_session_vars(conn):
    """Pass current user ID and IP to MySQL session vars for DB audit triggers."""
    user_id = session.get("user_id") if has_request_context() else None
    ip_addr = get_client_ip()
    with conn.cursor() as cur:
        cur.execute(
            "SET @app_user_id = %s, @app_ip_address = %s",
            (user_id, ip_addr),
        )


def get_db():
    """Return the request-scoped MySQL connection, creating it if needed."""
    if "db_conn" not in g:
        conn = create_connection()
        g.db_conn = conn
        g.in_transaction = False
    conn = g.db_conn
    if not conn.open:
        conn.ping(reconnect=True)
    sync_audit_session_vars(conn)
    return conn


def close_db(_exception=None):
    """Close the request-scoped MySQL connection on teardown."""
    conn = g.pop("db_conn", None)
    g.pop("in_transaction", None)
    if conn is not None and conn.open:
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


def query_all(sql, params=None):
    """Execute a parameterized SELECT query and return all rows as dicts."""
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        rows = cur.fetchall()
    if not getattr(g, "in_transaction", False):
        conn.commit()
    return rows


def query_one(sql, params=None):
    """Execute a parameterized SELECT query and return one row or None."""
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        row = cur.fetchone()
    if not getattr(g, "in_transaction", False):
        conn.commit()
    return row


def execute(sql, params=None):
    """Execute a parameterized INSERT/UPDATE statement and return lastrowid & rowcount."""
    conn = get_db()
    with conn.cursor() as cur:
        rowcount = cur.execute(sql, params or ())
        lastrowid = cur.lastrowid
    if not getattr(g, "in_transaction", False):
        conn.commit()
    return {"lastrowid": lastrowid, "rowcount": rowcount}
