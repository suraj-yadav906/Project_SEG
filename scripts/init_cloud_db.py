"""Initialize or check a cloud MySQL 8.0 database (e.g. Aiven Free MySQL) using SSL.

Usage:
    python scripts/init_cloud_db.py --check
    python scripts/init_cloud_db.py
    python scripts/init_cloud_db.py --seed-demo
"""

import argparse
import getpass
import os
import sys

import pymysql
from dotenv import dotenv_values

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from app.db import build_ssl_options  # noqa: E402


def _run_sql_file(conn, filepath):
    """Execute a MySQL .sql script with DELIMITER $$ support, skipping CREATE/USE DB."""
    with open(filepath, "r", encoding="utf-8") as fh:
        lines = fh.readlines()

    delimiter = ";"
    buf = []
    executed = 0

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
                executed += 1
    conn.commit()
    return executed


def _build_cfg(args):
    env_vals = dotenv_values(os.path.join(BASE_DIR, ".env"))
    host = args.host or os.environ.get("MYSQL_HOST") or env_vals.get("MYSQL_HOST") or "127.0.0.1"
    port = int(args.port or os.environ.get("MYSQL_PORT") or env_vals.get("MYSQL_PORT") or "3306")
    user = args.user or os.environ.get("MYSQL_USER") or env_vals.get("MYSQL_USER") or "root"
    if args.password:
        password = args.password
    elif args.host:
        password = getpass.getpass("Paste your Cloud MySQL Password (hidden while typing): ").strip()
        if "\x16" in password:
            print("Note: Ctrl+V does not paste cleanly into hidden prompts on Windows; use --password 'YOUR_PASSWORD' instead.")
            sys.exit(1)
    else:
        password = os.environ.get("MYSQL_PASSWORD") or env_vals.get("MYSQL_PASSWORD") or ""
    db_name = args.db or os.environ.get("MYSQL_DB") or env_vals.get("MYSQL_DB") or "society_empowerment"
    ca_path = args.ssl_ca or os.environ.get("MYSQL_SSL_CA") or env_vals.get("MYSQL_SSL_CA") or ""
    ca_pem = os.environ.get("MYSQL_SSL_CA_PEM") or env_vals.get("MYSQL_SSL_CA_PEM") or ""
    ssl_flag = (
        args.ssl
        or (os.environ.get("MYSQL_SSL_ENABLED") or env_vals.get("MYSQL_SSL_ENABLED") or "").lower() == "true"
        or bool(ca_path or ca_pem)
    )
    return {
        "MYSQL_HOST": host,
        "MYSQL_PORT": port,
        "MYSQL_USER": user,
        "MYSQL_PASSWORD": password,
        "MYSQL_DB": db_name,
        "MYSQL_SSL_CA": ca_path,
        "MYSQL_SSL_CA_PEM": ca_pem,
        "MYSQL_SSL_ENABLED": ssl_flag,
    }


def _connect(cfg):
    kwargs = {
        "host": cfg["MYSQL_HOST"],
        "port": cfg["MYSQL_PORT"],
        "user": cfg["MYSQL_USER"],
        "password": cfg["MYSQL_PASSWORD"],
        "database": cfg["MYSQL_DB"],
        "charset": "utf8mb4",
        "autocommit": False,
    }
    ssl_opts = build_ssl_options(cfg)
    if ssl_opts is not None:
        kwargs["ssl"] = ssl_opts
    return pymysql.connect(**kwargs)


def main():
    parser = argparse.ArgumentParser(description="Initialize Aiven / cloud MySQL 8.0 schema for SEG.")
    parser.add_argument("--host", help="MySQL hostname")
    parser.add_argument("--port", type=int, help="MySQL port")
    parser.add_argument("--user", help="MySQL username")
    parser.add_argument("--password", help="MySQL password")
    parser.add_argument("--db", help="Target database name (e.g. defaultdb)")
    parser.add_argument("--ssl-ca", help="Path to Aiven ca.pem certificate")
    parser.add_argument("--ssl", action="store_true", help="Enable TLS/SSL")
    parser.add_argument("--check", action="store_true", help="Only verify connection and existing tables")
    parser.add_argument("--seed-demo", action="store_true", help="Also load seed_demo.sql (demo data only)")
    args = parser.parse_args()

    cfg = _build_cfg(args)
    print(f"Connecting to MySQL {cfg['MYSQL_HOST']}:{cfg['MYSQL_PORT']} db={cfg['MYSQL_DB']} (SSL={cfg['MYSQL_SSL_ENABLED']})...")
    conn = _connect(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION()")
            version = cur.fetchone()[0]
            cur.execute("SHOW TABLES")
            tables = [row[0] for row in cur.fetchall()]
        print(f"Connected! Server version: {version} | Existing tables: {len(tables)}")

        if args.check:
            return

        if "settings" in tables:
            print("Schema already initialized (settings table found). Skipping schema.sql.")
        else:
            count = _run_sql_file(conn, os.path.join(BASE_DIR, "schema.sql"))
            print(f"Loaded schema.sql cleanly ({count} SQL statements executed).")

        if args.seed_demo:
            seed_count = _run_sql_file(conn, os.path.join(BASE_DIR, "seed_demo.sql"))
            print(f"Loaded seed_demo.sql cleanly ({seed_count} SQL statements executed).")

        print("\nNext step: create your real Admin (SEG-0001) if not created yet:")
        print("  python scripts/create_first_admin.py")
    except pymysql.err.OperationalError as exc:
        print(f"\nMySQL error: {exc}", file=sys.stderr)
        if "1419" in str(exc) or "log_bin_trust_function_creators" in str(exc):
            print(
                "Tip (Aiven): In Aiven Console -> MySQL -> Service settings / Advanced configuration, "
                "enable `log_bin_trust_function_creators = true`, save, and re-run this script.",
                file=sys.stderr,
            )
        sys.exit(1)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
