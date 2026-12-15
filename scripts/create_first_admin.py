"""Create the very first real Admin account (SEG-0001) on a fresh production database."""

import argparse
from datetime import date
import getpass
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from werkzeug.security import generate_password_hash
from app import create_app
from app.db import execute, query_one, transaction
from app.services.auth_service import generate_temp_password, validate_password_strength
from app.services.audit_service import log_audit


def main():
    parser = argparse.ArgumentParser(description="Create the first SEG Admin (SEG-0001).")
    parser.add_argument("--name", help="Admin full name")
    parser.add_argument("--father", help="Father's name")
    parser.add_argument("--phone", default="", help="Optional 10-digit phone")
    parser.add_argument("--ward", default="Ward 1", help="Optional ward or tola")
    parser.add_argument("--reg-date", default=date.today().isoformat(), help="YYYY-MM-DD")
    args = parser.parse_args()

    app = create_app(os.environ.get("FLASK_ENV", "development"))
    with app.app_context():
        existing = query_one("SELECT member_id FROM members WHERE member_code = 'SEG-0001'")
        if existing:
            print("SEG-0001 already exists in this database. Exiting safely.")
            return

        full_name = (args.name or input("Admin Full Name: ")).strip()
        fathers_name = (args.father or input("Father's Name: ")).strip()
        phone = (args.phone if args.name else input("Phone (optional, 10 digits): ")).strip() or None
        ward = (args.ward if args.name else input("Ward / Tola (optional): ")).strip() or None
        reg_date = (args.reg_date if args.name else (input(f"Registration Date [{date.today().isoformat()}]: ").strip() or date.today().isoformat()))

        if len(full_name) < 2 or len(fathers_name) < 2:
            print("Error: Full name and Father's name are required.")
            sys.exit(1)

        if args.name:
            temp_pw = generate_temp_password()
        else:
            pw_in = getpass.getpass("Temporary Password (leave blank to auto-generate): ").strip()
            temp_pw = pw_in or generate_temp_password()

        err = validate_password_strength(temp_pw)
        if err:
            print(f"Error: {err}")
            sys.exit(1)

        pw_hash = generate_password_hash(temp_pw)
        with transaction():
            res = execute(
                """
                INSERT INTO members
                    (member_code, full_name, fathers_name, phone, area_or_ward, registration_date, status)
                VALUES ('SEG-0001', %s, %s, %s, %s, %s, 'ACTIVE')
                """,
                (full_name, fathers_name, phone, ward, reg_date),
            )
            member_id = res["lastrowid"]
            u_res = execute(
                """
                INSERT INTO users (member_id, password_hash, role, is_active, must_change_password)
                VALUES (%s, %s, 'ADMIN', TRUE, TRUE)
                """,
                (member_id, pw_hash),
            )
            admin_user_id = u_res["lastrowid"]
            log_audit(
                user_id=admin_user_id,
                action="BOOTSTRAP_ADMIN",
                table_name="members",
                record_id=member_id,
                new_value={"member_code": "SEG-0001", "full_name": full_name},
            )

        print("\nFirst Admin created successfully!")
        print("  Member ID         : SEG-0001")
        print(f"  Temporary Password: {temp_pw}")
        print("  Note: You will be forced to change this password on first login.")


if __name__ == "__main__":
    main()
