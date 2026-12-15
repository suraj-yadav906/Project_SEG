"""Automated tests for DB trigger protection, duplicate prevention, fines, reversals, and balance."""

from decimal import Decimal
import re
import pymysql
import pytest

from app.db import query_one
from app.services.finance_service import get_financial_summary, get_member_pending_dues
from app.services.member_service import get_member_by_id
from tests.conftest import extract_csrf, login_admin


def test_balance_calculation_matches_seed_data(app):
    # Seed data: 3 PAID contributions (50 + 50 + 50 = 150) + 1 ACTIVE fine (25) - 0 active expenses = 175.00
    with app.app_context():
        summary = get_financial_summary()
        assert summary["total_contributions"] == Decimal("150.00")
        assert summary["total_fines"] == Decimal("25.00")
        assert summary["total_expenses"] == Decimal("0.00")
        assert summary["available_balance"] == Decimal("175.00")


def test_database_blocks_deletes_and_silent_financial_edits(db_cfg, app):
    # Connect directly with admin credentials to prove DB triggers enforce immutability
    conn = pymysql.connect(
        host=db_cfg["host"],
        port=db_cfg["port"],
        user=db_cfg["admin_user"],
        password=db_cfg["admin_pw"],
        database=db_cfg["test_db"],
        charset="utf8mb4",
    )
    try:
        with conn.cursor() as cur:
            for sql in (
                "DELETE FROM members WHERE member_id = 3",
                "DELETE FROM contributions WHERE contribution_id = 1",
                "DELETE FROM fines WHERE fine_id = 1",
                "DELETE FROM expenses WHERE expense_id = 1",
                "DELETE FROM reversals WHERE reversal_id = 1",
                "DELETE FROM audit_log WHERE audit_id = 1",
                "UPDATE contributions SET amount = 999.00 WHERE contribution_id = 1",
                "UPDATE expenses SET amount = 999.00 WHERE expense_id = 1",
                "UPDATE audit_log SET action = 'TAMPERED' WHERE audit_id = 1",
                "UPDATE reversals SET reason = 'Tampered' WHERE reversal_id = 1",
                "UPDATE contributions SET status = 'REVERSED' WHERE contribution_id = 1",
            ):
                with pytest.raises(pymysql.err.OperationalError):
                    cur.execute(sql)
                conn.rollback()
    finally:
        conn.close()


def test_duplicate_payment_and_reference_id_blocked(client, app):
    login_admin(client)
    r = client.get("/contributions/record")
    csrf = extract_csrf(r.data)

    # SEG-0001 already paid for 2026-01
    r_dup = client.post(
        "/contributions/record",
        data={
            "csrf_token": csrf,
            "member_id": "1",
            "for_month": "2026-01",
            "payment_date": "2026-01-08",
            "payment_method": "CASH",
        },
        follow_redirects=True,
    )
    assert r_dup.status_code == 200
    assert b"already paid" in r_dup.data

    # Duplicate active UPI reference ID must be blocked
    r_ref = client.post(
        "/contributions/record",
        data={
            "csrf_token": extract_csrf(r_dup.data),
            "member_id": "1",
            "for_month": "2026-02",
            "payment_date": "2026-02-05",
            "payment_method": "UPI",
            "reference_id": "UPI-DEMO-001",
        },
        follow_redirects=True,
    )
    assert r_ref.status_code == 200
    assert b"already used" in r_ref.data


def test_advance_payment_late_fine_reversal_and_reentry_update_balance(client, app):
    login_admin(client)

    # 1. Advance payment (2027-02 paid on 2026-12-10 -> Rs 0 fine)
    r = client.get("/contributions/record")
    r = client.post(
        "/contributions/record",
        data={
            "csrf_token": extract_csrf(r.data),
            "member_id": "1",
            "for_month": "2027-02",
            "payment_date": "2026-12-10",
            "payment_method": "CASH",
        },
        follow_redirects=True,
    )
    assert r.status_code == 200
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("225.00")

    # 2. Late payment (2026-02 paid on 2026-02-15 -> Rs 50 + Rs 25 fine = Rs 75)
    r = client.get("/contributions/record")
    r = client.post(
        "/contributions/record",
        data={
            "csrf_token": extract_csrf(r.data),
            "member_id": "1",
            "for_month": "2026-02",
            "payment_date": "2026-02-15",
            "payment_method": "UPI",
            "reference_id": "UPI-LATE-002",
        },
        follow_redirects=True,
    )
    m = re.search(rb"SEG-RCPT-0*(\d+)", r.data)
    late_cid = int(m.group(1))
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("300.00")

    # 3. Reverse the late payment -> both contribution & fine reverse, balance returns to 225.00
    r = client.get("/contributions/")
    r = client.post(
        f"/contributions/{late_cid}/reverse",
        data={
            "csrf_token": extract_csrf(r.data),
            "reason": "Correcting wrong payment date entry",
        },
        follow_redirects=True,
    )
    assert r.status_code == 200
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("225.00")
        fine_row = query_one("SELECT status FROM fines WHERE contribution_id = %s", (late_cid,))
        assert fine_row["status"] == "REVERSED"

    # 4. Re-enter 2026-02 on time (2026-02-09) reusing same real UPI ref ID -> Rs 50 added, Rs 0 fine
    r = client.get("/contributions/record")
    r = client.post(
        "/contributions/record",
        data={
            "csrf_token": extract_csrf(r.data),
            "member_id": "1",
            "for_month": "2026-02",
            "payment_date": "2026-02-09",
            "payment_method": "UPI",
            "reference_id": "UPI-LATE-002",
        },
        follow_redirects=True,
    )
    assert r.status_code == 200
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("275.00")


def test_pending_dues_calculation_and_inactive_member(app):
    from datetime import date

    with app.app_context():
        ravi = get_member_by_id(1)
        dues = get_member_pending_dues(ravi, as_of_date=date(2026, 3, 15))
        # Registered Jan 2026, Jan paid, Feb & Mar pending -> 2 months = Rs 100
        assert dues["pending_count"] == 2
        assert dues["pending_amount"] == Decimal("100.00")
