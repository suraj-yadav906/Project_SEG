"""Reset all SEG financial amounts, collections, donations, and expenses for a fresh start.

Preserves: members, users, settings, site_content, leadership, society_activities,
           activity_photos, expense_categories, announcements, contact_inquiries.
Clears:    contributions, fines, payment_transactions, contribution_allocations,
           payment_claims, payment_claim_items, expenses, reversals,
           external_donations, external_donors, income_records.

Usage:
    Local DB : python scripts/reset_financial_data.py --yes
    Cloud DB : python scripts/reset_financial_data.py --host ... --port ... --user avnadmin --password ... --db defaultdb --ssl --yes
"""

import argparse
import os
import sys

import pymysql
from dotenv import dotenv_values

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from app.db import build_ssl_options  # noqa: E402
from app.services.reset_service import reset_financial_tables  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Reset SEG financial ledger to Rs 0.00 (fresh start).")
    parser.add_argument("--host", help="MySQL host")
    parser.add_argument("--port", type=int, help="MySQL port")
    parser.add_argument("--user", help="MySQL admin user (needs DELETE & TRIGGER privileges)")
    parser.add_argument("--password", help="MySQL password")
    parser.add_argument("--db", help="Database name")
    parser.add_argument("--ssl-ca", help="Path to CA PEM file")
    parser.add_argument("--ssl", action="store_true", help="Enable TLS/SSL")
    parser.add_argument("--yes", action="store_true", help="Confirm clearing all financial transaction rows")
    args = parser.parse_args()

    if not args.yes:
        print("Refusing to run without --yes confirmation flag.")
        sys.exit(1)

    env_dev = dotenv_values(os.path.join(BASE_DIR, ".env"))
    env_test = dotenv_values(os.path.join(BASE_DIR, ".env.test"))

    host = args.host or os.environ.get("MYSQL_HOST") or env_dev.get("MYSQL_HOST") or "127.0.0.1"
    port = int(args.port or os.environ.get("MYSQL_PORT") or env_dev.get("MYSQL_PORT") or "3306")
    # Default to privileged local admin user when resetting local DB unless --user specified
    if args.user:
        user = args.user
        password = args.password or os.environ.get("MYSQL_PASSWORD") or ""
    else:
        user = os.environ.get("MIGRATION_MYSQL_USER") or env_test.get("TEST_MYSQL_ADMIN_USER") or "root"
        password = (
            args.password
            or os.environ.get("MIGRATION_MYSQL_PASSWORD")
            or env_test.get("TEST_MYSQL_ADMIN_PASSWORD")
            or env_dev.get("MYSQL_PASSWORD")
            or ""
        )

    db_name = args.db or os.environ.get("MYSQL_DB") or env_dev.get("MYSQL_DB") or "society_empowerment"
    ca_path = args.ssl_ca or os.environ.get("MYSQL_SSL_CA") or env_dev.get("MYSQL_SSL_CA") or ""
    ca_pem = os.environ.get("MYSQL_SSL_CA_PEM") or env_dev.get("MYSQL_SSL_CA_PEM") or ""
    ssl_flag = (
        args.ssl
        or (os.environ.get("MYSQL_SSL_ENABLED") or env_dev.get("MYSQL_SSL_ENABLED") or "").lower() == "true"
        or bool(ca_path or ca_pem)
    )

    kwargs = {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "database": db_name,
        "charset": "utf8mb4",
        "autocommit": False,
    }
    ssl_opts = build_ssl_options(
        {"MYSQL_SSL_CA": ca_path, "MYSQL_SSL_CA_PEM": ca_pem, "MYSQL_SSL_ENABLED": ssl_flag}
    )
    if ssl_opts is not None:
        kwargs["ssl"] = ssl_opts

    conn = pymysql.connect(**kwargs)
    try:
        counts = reset_financial_tables(conn)
        print(f"Fresh financial reset completed on {db_name} ({host}:{port}):")
        for tbl, cnt in counts.items():
            print(f"  cleared {tbl}: {cnt} row(s)")
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM v_financial_summary")
            print("Current v_financial_summary:", cur.fetchone())
    finally:
        conn.close()


if __name__ == "__main__":
    main()
