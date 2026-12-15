"""Pytest fixtures: isolated MySQL test database, Flask test client, and auth helpers."""

import os
import re
import tempfile
from dotenv import dotenv_values
import pymysql
import pytest

from app import create_app

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _load_test_db_config():
    env_test = dotenv_values(os.path.join(BASE_DIR, ".env.test"))
    env_dev = dotenv_values(os.path.join(BASE_DIR, ".env"))

    host = os.environ.get("TEST_MYSQL_HOST") or env_test.get("TEST_MYSQL_HOST") or env_dev.get("MYSQL_HOST") or "127.0.0.1"
    port = int(os.environ.get("TEST_MYSQL_PORT") or env_test.get("TEST_MYSQL_PORT") or env_dev.get("MYSQL_PORT") or "3306")
    admin_user = os.environ.get("TEST_MYSQL_ADMIN_USER") or env_test.get("TEST_MYSQL_ADMIN_USER") or "root"
    admin_pw = os.environ.get("TEST_MYSQL_ADMIN_PASSWORD") or env_test.get("TEST_MYSQL_ADMIN_PASSWORD") or ""
    test_db = os.environ.get("TEST_MYSQL_DB") or env_test.get("TEST_MYSQL_DB") or "society_empowerment_test"

    if test_db == "society_empowerment":
        raise RuntimeError("Refusing to run pytest against the main society_empowerment database.")

    app_user = env_dev.get("MYSQL_USER") or admin_user
    app_pw = env_dev.get("MYSQL_PASSWORD") or admin_pw

    return {
        "host": host,
        "port": port,
        "admin_user": admin_user,
        "admin_pw": admin_pw,
        "test_db": test_db,
        "app_user": app_user,
        "app_pw": app_pw,
    }


def _run_sql_script(conn, filepath):
    """Execute a MySQL .sql file with DELIMITER $$ support using PyMySQL."""
    with open(filepath, "r", encoding="utf-8") as fh:
        lines = fh.readlines()

    delimiter = ";"
    buf = []

    with conn.cursor() as cur:
        for raw_line in lines:
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("--"):
                continue
            if stripped.upper().startswith("DELIMITER "):
                delimiter = stripped.split(None, 1)[1]
                continue

            buf.append(raw_line)
            joined = "".join(buf).rstrip()
            if joined.endswith(delimiter):
                stmt = joined[: -len(delimiter)].strip()
                buf = []
                if not stmt:
                    continue
                upper_stmt = stmt.upper()
                if (
                    upper_stmt.startswith("CREATE DATABASE")
                    or upper_stmt.startswith("DROP DATABASE")
                    or upper_stmt.startswith("USE ")
                ):
                    continue
                cur.execute(stmt)
    conn.commit()


def reset_test_database(cfg):
    """Recreate and seed the isolated test database from schema.sql + seed_demo.sql."""
    admin_conn = pymysql.connect(
        host=cfg["host"],
        port=cfg["port"],
        user=cfg["admin_user"],
        password=cfg["admin_pw"],
        charset="utf8mb4",
    )
    try:
        with admin_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{cfg['test_db']}`")
            cur.execute(
                f"CREATE DATABASE `{cfg['test_db']}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
            if cfg["app_user"] != cfg["admin_user"]:
                for host_scope in ("localhost", "127.0.0.1"):
                    cur.execute(
                        f"GRANT SELECT, INSERT, UPDATE ON `{cfg['test_db']}`.* TO %s@%s",
                        (cfg["app_user"], host_scope),
                    )
                cur.execute("FLUSH PRIVILEGES")
            cur.execute(f"USE `{cfg['test_db']}`")
        admin_conn.commit()
        _run_sql_script(admin_conn, os.path.join(BASE_DIR, "schema.sql"))
        _run_sql_script(admin_conn, os.path.join(BASE_DIR, "seed_demo.sql"))
    finally:
        admin_conn.close()


@pytest.fixture
def db_cfg():
    """Provide test DB config and skip cleanly if no MySQL test credentials exist."""
    cfg = _load_test_db_config()
    if not cfg["admin_pw"]:
        pytest.skip("Set TEST_MYSQL_ADMIN_PASSWORD in .env.test to run MySQL tests.")
    return cfg


@pytest.fixture
def app(db_cfg, tmp_path):
    """Create a fresh Flask testing app backed by a freshly seeded test database."""
    reset_test_database(db_cfg)
    flask_app = create_app("testing")
    flask_app.config["MYSQL_HOST"] = db_cfg["host"]
    flask_app.config["MYSQL_PORT"] = db_cfg["port"]
    flask_app.config["MYSQL_USER"] = db_cfg["app_user"]
    flask_app.config["MYSQL_PASSWORD"] = db_cfg["app_pw"]
    flask_app.config["MYSQL_DB"] = db_cfg["test_db"]
    flask_app.config["UPLOAD_FOLDER"] = str(tmp_path / "uploads")
    os.makedirs(flask_app.config["UPLOAD_FOLDER"], exist_ok=True)
    yield flask_app

    # Tear down isolated test database after test completes
    admin_conn = pymysql.connect(
        host=db_cfg["host"],
        port=db_cfg["port"],
        user=db_cfg["admin_user"],
        password=db_cfg["admin_pw"],
        charset="utf8mb4",
    )
    try:
        with admin_conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{db_cfg['test_db']}`")
        admin_conn.commit()
    finally:
        admin_conn.close()


@pytest.fixture
def client(app):
    """Flask test client."""
    return app.test_client()


def extract_csrf(html_bytes):
    """Extract CSRF token from rendered HTML form."""
    match = re.search(rb'name="csrf_token" value="([^"]+)"', html_bytes)
    assert match, "CSRF token not found in HTML response"
    return match.group(1).decode("utf-8")


def login_admin(client, new_password="TestAdmin@2026"):
    """Log in as demo Admin SEG-0001 and complete forced initial password change."""
    r = client.get("/auth/login")
    r = client.post(
        "/auth/login",
        data={
            "csrf_token": extract_csrf(r.data),
            "member_code": "seg-0001",  # also verifies case-insensitive normalization
            "password": "Admin@123",
        },
        follow_redirects=False,
    )
    assert r.status_code == 302 and "/auth/change-password" in r.headers["Location"]

    r = client.get("/auth/change-password")
    r = client.post(
        "/auth/change-password",
        data={
            "csrf_token": extract_csrf(r.data),
            "current_password": "Admin@123",
            "new_password": new_password,
            "confirm_password": new_password,
        },
        follow_redirects=True,
    )
    assert r.status_code == 200
    return r


def login_member(client, member_code="SEG-0002", password="Member@123"):
    """Log in as demo Member."""
    r = client.get("/auth/login")
    r = client.post(
        "/auth/login",
        data={
            "csrf_token": extract_csrf(r.data),
            "member_code": member_code,
            "password": password,
        },
        follow_redirects=True,
    )
    assert r.status_code == 200
    return r
