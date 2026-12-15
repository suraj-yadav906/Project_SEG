"""Automated tests for members, Hindi UTF-8 support, expenses, receipts, reports, and settings."""

from decimal import Decimal
import io

from app.services.finance_service import get_financial_summary
from tests.conftest import extract_csrf, login_admin


def test_member_registration_hindi_csv_import_and_inactive_toggle(client):
    login_admin(client)

    # Register member SEG-0004 with Hindi name
    r = client.get("/members/new")
    r = client.post(
        "/members/new",
        data={
            "csrf_token": extract_csrf(r.data),
            "full_name": "सूरज महतो",
            "fathers_name": "बीरु महतो",
            "phone": "9876543299",
            "area_or_ward": "Ward 3",
            "registration_date": "2026-02-01",
            "role": "MEMBER",
        },
        follow_redirects=True,
    )
    assert r.status_code == 200
    assert b"SEG-0004" in r.data
    assert "सूरज महतो".encode("utf-8") in r.data

    # Invalid CSV rolls back completely
    r_imp = client.get("/members/import")
    bad_csv = "full_name,fathers_name,phone,area_or_ward,registration_date,role\nGood Row,Father,9876543201,Ward 1,2026-02-01,MEMBER\nBad Row,Father,123,Ward 1,2026-02-01,MEMBER\n".encode("utf-8")
    r_bad = client.post(
        "/members/import",
        data={
            "csrf_token": extract_csrf(r_imp.data),
            "csv_file": (io.BytesIO(bad_csv), "members.csv"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Good Row" not in r_bad.data

    # Mark SEG-0004 INACTIVE
    r_list = client.get("/members/")
    r_tog = client.post(
        "/members/4/toggle-status",
        data={"csrf_token": extract_csrf(r_list.data)},
        follow_redirects=True,
    )
    assert b"INACTIVE" in r_tog.data


def test_expense_warning_receipt_upload_and_reversal_balance(client, app):
    login_admin(client)

    # Self-approved large expense warns first
    r = client.get("/expenses/record")
    r = client.post(
        "/expenses/record",
        data={
            "csrf_token": extract_csrf(r.data),
            "description": "Emergency Medical Help",
            "amount": "2000",
            "expense_date": "2026-02-10",
            "category_id": "1",
            "approved_by": "1",
        },
        follow_redirects=True,
    )
    assert b"Large Expense Self-Approval Warning" in r.data

    # Reject disguised non-PNG file
    r = client.post(
        "/expenses/record",
        data={
            "csrf_token": extract_csrf(r.data),
            "description": "Emergency Medical Help",
            "amount": "2000",
            "expense_date": "2026-02-10",
            "category_id": "1",
            "approved_by": "1",
            "acknowledge_self_approval": "1",
            "receipt_file": (io.BytesIO(b"<html>bad</html>"), "fake.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"do not match a valid PNG" in r.data

    # Valid PNG upload succeeds
    valid_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    r = client.post(
        "/expenses/record",
        data={
            "csrf_token": extract_csrf(r.data),
            "description": "Medical Help",
            "amount": "100",
            "expense_date": "2026-02-10",
            "category_id": "1",
            "approved_by": "1",
            "receipt_file": (io.BytesIO(valid_png), "bill.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"EXP-2026-0002" in r.data
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("75.00")

    # Download receipt file from outside web root
    assert client.get("/expenses/2/receipt-file").status_code == 200

    # Reverse expense -> balance returns to 175.00
    r = client.post(
        "/expenses/2/reverse",
        data={"csrf_token": extract_csrf(r.data), "reason": "Duplicate bill"},
        follow_redirects=True,
    )
    assert r.status_code == 200
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("175.00")


def test_reports_csv_settings_audit_and_hindi_switch(client):
    login_admin(client)

    for rep in ("monthly", "yearly", "member", "expenses", "dues"):
        resp = client.get(f"/reports/export/{rep}.csv")
        assert resp.status_code == 200
        assert "text/csv" in resp.content_type

    r_set = client.get("/admin/settings")
    r_set = client.post(
        "/admin/settings",
        data={
            "csrf_token": extract_csrf(r_set.data),
            "monthly_contribution": "50",
            "late_fine_amount": "35",
            "late_fine_after_day": "10",
            "dues_start_month": "2026-01",
            "large_expense_threshold": "2000",
            "max_failed_login_attempts": "5",
            "lockout_minutes": "15",
            "default_language": "en",
            "group_name": "Society Empowerment Group",
            "group_location": "Gorhand, Jharkhand",
            "founded_info": "Durga Puja 2022",
        },
        follow_redirects=True,
    )
    assert r_set.status_code == 200
    r_aud = client.get("/admin/audit-log?table_name=settings")
    assert b"late_fine_amount" in r_aud.data

    # Switch to Hindi from audit trail page
    r_hi = client.post(
        "/set-language/hi",
        data={"csrf_token": extract_csrf(r_aud.data)},
        headers={"Referer": "http://localhost/admin/audit-log?table_name=settings"},
        follow_redirects=True,
    )
    assert "अपरिवर्तनीय ऑडिट ट्रेल".encode("utf-8") in r_hi.data
