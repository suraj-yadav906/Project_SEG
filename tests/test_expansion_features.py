"""Automated tests for all SEG expansion features: public pages, branding, multi-member pay, external donations, CMS, Excel/PDF, bulk 60 accounts, and OneDrive backup."""

from decimal import Decimal
import io
import os
import re
import pymysql
import pytest

from app.db import query_one
from app.services.backup_service import create_mysql_backup, find_mysqldump
from app.services.finance_service import get_financial_summary
from tests.conftest import extract_csrf, login_admin, login_member

VALID_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


def test_public_pages_navigation_and_separate_admin_login(client):
    for path in ("/", "/about", "/team", "/activities", "/donations", "/contact", "/auth/first-login-guide"):
        r = client.get(path)
        assert r.status_code == 200, f"Failed GET {path}"

    home = client.get("/")
    assert b"ms-auto" in home.data
    assert b"/auth/admin-login" in home.data
    # Funds must NOT be shown publicly
    assert b"Available Fund Balance" not in home.data
    assert b"175.00" not in home.data

    # /transparency must require member login
    r_tr_anon = client.get("/transparency", follow_redirects=False)
    assert r_tr_anon.status_code == 302
    assert "/auth/login" in r_tr_anon.headers["Location"]

    # Non-admin member cannot sign in through separate Admin Login
    r_adm = client.get("/auth/admin-login")
    r_fail = client.post(
        "/auth/admin-login",
        data={
            "csrf_token": extract_csrf(r_adm.data),
            "member_code": "SEG-0002",
            "password": "Member@123",
        },
        follow_redirects=True,
    )
    assert b"restricted to authorized SEG Administrators" in r_fail.data

    # Once a registered member logs in, /transparency shows funds
    login_member(client)
    r_tr_mem = client.get("/transparency")
    assert r_tr_mem.status_code == 200
    assert b"Available Balance" in r_tr_mem.data


def test_logo_upload_theme_colors_and_media_isolation(client):
    login_admin(client)
    r_set = client.get("/admin/settings")
    r_post = client.post(
        "/admin/settings",
        data={
            "csrf_token": extract_csrf(r_set.data),
            "monthly_contribution": "50",
            "late_fine_amount": "25",
            "late_fine_after_day": "10",
            "dues_start_month": "2026-01",
            "large_expense_threshold": "2000",
            "max_failed_login_attempts": "5",
            "lockout_minutes": "15",
            "default_language": "en",
            "group_name": "Society Empowerment Group",
            "group_location": "Gorhand, Jharkhand",
            "founded_info": "Durga Puja 2022",
            "upi_vpa": "",
            "upi_payee_name": "Society Empowerment Group",
            "theme_primary": "#1e3a8a",
            "theme_primary_dark": "#172554",
            "theme_accent": "#f59e0b",
            "theme_bg": "#eff6ff",
            "logo_file": (io.BytesIO(VALID_PNG), "seg_logo.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert r_post.status_code == 200
    assert b"--seg-primary: #1e3a8a;" in r_post.data
    m = re.search(rb"/media/logo/(logo_[a-f0-9]+\.png)", r_post.data)
    assert m, "Uploaded logo media URL not rendered"
    logo_name = m.group(1).decode("utf-8")
    assert client.get(f"/media/logo/{logo_name}").status_code == 200

    # Private receipt files must never be served through public /media/
    assert client.get(f"/media/activity/{logo_name}").status_code == 404


def test_self_registration_bulk_60_accounts_and_first_login_profile_flow(client, app):
    # 1. Public member self-registration
    r_reg = client.get("/auth/register")
    r_sub = client.post(
        "/auth/register",
        data={
            "csrf_token": extract_csrf(r_reg.data),
            "full_name": "Vikram Das",
            "fathers_name": "Mohan Das",
            "phone": "9988776655",
            "area_or_ward": "Ward 4",
            "address": "Gorhand Main Road",
            "requested_date": "2026-03-01",
        },
        follow_redirects=True,
    )
    assert b"Registration request submitted" in r_sub.data

    # 2. Admin approves registration -> SEG-0004
    login_admin(client)
    r_q = client.get("/members/registrations")
    assert b"Vikram Das" in r_q.data
    r_app = client.post(
        "/members/registrations/1/approve",
        data={"csrf_token": extract_csrf(r_q.data)},
        follow_redirects=True,
    )
    assert b"SEG-0004" in r_app.data

    # 3. Admin bulk-generates 60 pre-created member accounts
    r_bulk = client.get("/members/bulk-generate")
    r_gen = client.post(
        "/members/bulk-generate",
        data={
            "csrf_token": extract_csrf(r_bulk.data),
            "count": "60",
            "default_ward": "Gorhand",
            "assigned_note": "Initial 60 Batch",
        },
        follow_redirects=True,
    )
    assert r_gen.status_code == 200
    assert b"Generated 60 Member IDs" in r_gen.data
    assert b"SEG-0005" in r_gen.data
    assert b"SEG-0064" in r_gen.data

    # Extract temporary password for SEG-0005 and verify CSV download works
    m_pw = re.search(rb"SEG-0005</td>\s*<td><code[^>]*>([^<]+)</code>", r_gen.data)
    assert m_pw
    temp_pw = m_pw.group(1).decode("utf-8")

    r_csv = client.get("/members/bulk-generate/download.csv")
    assert r_csv.status_code == 200
    assert b"SEG-0064" in r_csv.data

    client.post("/auth/logout", data={"csrf_token": extract_csrf(r_gen.data)})

    # 4. Pre-generated member SEG-0005 logs in -> forced password change -> forced profile verification -> dashboard
    r_l = client.get("/auth/login")
    r_l_post = client.post(
        "/auth/login",
        data={"csrf_token": extract_csrf(r_l.data), "member_code": "SEG-0005", "password": temp_pw},
        follow_redirects=False,
    )
    assert r_l_post.status_code == 302
    assert "/auth/change-password" in r_l_post.headers["Location"]

    r_cp = client.get("/auth/change-password")
    r_cp_post = client.post(
        "/auth/change-password",
        data={
            "csrf_token": extract_csrf(r_cp.data),
            "current_password": temp_pw,
            "new_password": "NewMember@99",
            "confirm_password": "NewMember@99",
        },
        follow_redirects=False,
    )
    assert r_cp_post.status_code == 302
    assert "/auth/complete-profile" in r_cp_post.headers["Location"]

    # Blocked from dashboard until profile verified
    assert "/auth/complete-profile" in client.get("/dashboard/", follow_redirects=False).headers["Location"]

    r_prof = client.get("/auth/complete-profile")
    r_prof_post = client.post(
        "/auth/complete-profile",
        data={
            "csrf_token": extract_csrf(r_prof.data),
            "full_name": "Deepak Verma",
            "fathers_name": "Ramesh Verma",
            "phone": "9123456789",
            "area_or_ward": "Ward 2",
            "address": "Near Temple, Gorhand",
        },
        follow_redirects=True,
    )
    assert r_prof_post.status_code == 200
    assert b"Member Dashboard" in r_prof_post.data


def test_multi_member_payment_allocation_historical_records_and_batch_upi(client, app):
    login_admin(client)

    # 1. Admin records Rs 150 multi-member payment for 3 members (SEG-0001, SEG-0002, SEG-0003) for 2026-04
    r_m = client.get("/contributions/multi-record")
    r_post = client.post(
        "/contributions/multi-record",
        data={
            "csrf_token": extract_csrf(r_m.data),
            "payer_member_id": "1",
            "payer_name": "Ravi Kumar",
            "payer_phone": "9876543210",
            "common_month": "2026-04",
            "payment_date": "2026-04-05",
            "payment_method": "UPI",
            "reference_id": "UPI-BATCH-301",
            "alloc_member_id": ["1", "2", "3"],
            "alloc_for_month": ["2026-04", "2026-04", "2026-04"],
        },
        follow_redirects=True,
    )
    assert r_post.status_code == 200
    assert b"TXN-2026-0001" in r_post.data
    assert b"SEG-0001" in r_post.data and b"SEG-0002" in r_post.data and b"SEG-0003" in r_post.data

    # Seed balance 175 + 150 = 325.00
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("325.00")

    # 2. Historical 2023 backlog contribution (no late fine applied to historical register entry)
    r_hist = client.get("/contributions/record")
    r_hist_post = client.post(
        "/contributions/record",
        data={
            "csrf_token": extract_csrf(r_hist.data),
            "member_id": "1",
            "for_month": "2023-05",
            "payment_date": "2023-05-20",
            "payment_method": "CASH",
            "is_historical": "1",
            "historical_source": "2023 Physical Register Page 4",
        },
        follow_redirects=True,
    )
    assert r_hist_post.status_code == 200
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("375.00")

    client.post("/auth/logout", data={"csrf_token": extract_csrf(r_hist_post.data)})

    # 3. Member submits multi-member UPI claim for 2 members for 2026-05 -> Admin approves
    login_member(client, "SEG-0002", "Member@123")
    r_pay = client.get("/contributions/pay")
    r_claim = client.post(
        "/contributions/pay",
        data={
            "csrf_token": extract_csrf(r_pay.data),
            "pay_mode": "multi",
            "batch_member_ids": ["2", "3"],
            "for_month": "2026-05",
            "payment_date": "2026-05-05",
            "payment_method": "UPI",
            "reference_id": "UPI-MEM-BATCH-999",
            "notes": "Paid for Anita and Karthik",
        },
        follow_redirects=True,
    )
    assert b"Multi-member payment proof submitted for 2 member(s)" in r_claim.data
    client.post("/auth/logout", data={"csrf_token": extract_csrf(r_claim.data)})

    login_member(client, "SEG-0001", "TestAdmin@2026")
    r_q = client.get("/contributions/claims")
    assert b"Batch: 2 members" in r_q.data
    r_app = client.post(
        "/contributions/claims/1/approve",
        data={"csrf_token": extract_csrf(r_q.data)},
        follow_redirects=True,
    )
    assert b"Approved claim" in r_app.data
    with app.app_context():
        # 375 + 100 = 475.00
        assert get_financial_summary()["available_balance"] == Decimal("475.00")


def test_external_donations_income_cms_excel_pdf_and_backup(client, app, db_cfg, tmp_path):
    # 1. Public external donor submits donation (does NOT create a member)
    r_don = client.get("/donations")
    r_dpost = client.post(
        "/donations",
        data={
            "csrf_token": extract_csrf(r_don.data),
            "donor_name": "Jan Kalyan Samiti",
            "donor_type": "ORGANIZATION",
            "organization_name": "Jan Kalyan Samiti",
            "phone": "9800001111",
            "amount": "1000",
            "donation_date": "2026-04-10",
            "purpose": "Medical Relief Fund",
            "payment_method": "UPI",
            "reference_id": "EXT-UPI-5551",
        },
        follow_redirects=True,
    )
    assert b"submitted for Admin verification" in r_dpost.data

    # Member count stays 3 (external donor not added as society member)
    with app.app_context():
        assert query_one("SELECT COUNT(*) AS cnt FROM members")["cnt"] == 3
        assert get_financial_summary()["available_balance"] == Decimal("175.00")

    # 2. Admin verifies external donation -> balance becomes 1175.00
    login_admin(client)
    r_ext = client.get("/finance/external-donations")
    assert b"Jan Kalyan Samiti" in r_ext.data
    r_ver = client.post(
        "/finance/external-donations/1/verify",
        data={"csrf_token": extract_csrf(r_ext.data)},
        follow_redirects=True,
    )
    assert b"verified" in r_ver.data.lower()
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("1175.00")

    # 3. Admin records Special Contribution income (+500 -> 1675.00)
    r_inc = client.get("/finance/income")
    r_ipost = client.post(
        "/finance/income",
        data={
            "csrf_token": extract_csrf(r_inc.data),
            "category": "SPECIAL_CONTRIBUTION",
            "contributor_name": "Suresh Mahto",
            "amount": "500",
            "payment_date": "2026-04-12",
            "payment_method": "CASH",
            "remarks": "Annual festival special contribution",
        },
        follow_redirects=True,
    )
    assert b"INC-2026-0001" in r_ipost.data
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("1675.00")

    # 4. Admin adds Leadership Team profile + Social Activity with photo + updates About Us
    r_team = client.get("/admin/team")
    client.post(
        "/admin/team",
        data={
            "csrf_token": extract_csrf(r_team.data),
            "full_name": "Mahesh Prasad",
            "designation": "Founder",
            "short_intro": "Co-founder since Durga Puja 2022",
            "photo_file": (io.BytesIO(VALID_PNG), "founder.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Mahesh Prasad" in client.get("/team").data

    r_act = client.get("/admin/activities")
    client.post(
        "/admin/activities",
        data={
            "csrf_token": extract_csrf(r_act.data),
            "title": "Marriage Support for Village Daughter",
            "activity_date": "2026-03-15",
            "assistance_type": "Girl's Marriage Support",
            "beneficiary_category": "Girl's Marriage",
            "amount_spent": "2500",
            "description": "Community marriage support delivered with full family dignity.",
            "privacy_confirmed": "1",
            "is_published": "1",
            "photos": (io.BytesIO(VALID_PNG), "marriage_help.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Marriage Support for Village Daughter" in client.get("/activities").data

    # 5. Excel (.xlsx) and PDF (.pdf) exports work for reports
    for rep in ("monthly", "yearly", "donations", "income", "expenses", "dues"):
        rx = client.get(f"/reports/export/{rep}.xlsx")
        assert rx.status_code == 200
        assert "spreadsheetml" in rx.content_type
        assert rx.data[:2] == b"PK"

        rp = client.get(f"/reports/export/{rep}.pdf")
        assert rp.status_code == 200
        assert "application/pdf" in rp.content_type
        assert rp.data[:4] == b"%PDF"

    # 6. Automated MySQL backup + OneDrive folder sync works if mysqldump is installed
    if find_mysqldump():
        local_bk = str(tmp_path / "local_bk")
        onedrive_bk = str(tmp_path / "onedrive_bk")
        res, err = create_mysql_backup(
            host=db_cfg["host"],
            port=db_cfg["port"],
            user=db_cfg["admin_user"],
            password=db_cfg["admin_pw"],
            db_name=db_cfg["test_db"],
            local_dir=local_bk,
            onedrive_dir=onedrive_bk,
            uploads_dir=app.config["UPLOAD_FOLDER"],
            retention_days=30,
        )
        assert err is None
        assert res["onedrive_synced"] is True
        assert os.path.isfile(os.path.join(onedrive_bk, res["sql_file"]))


def test_oct_2022_historical_funds_and_fresh_financial_reset(client, app, db_cfg):
    login_admin(client)

    # 1. Add direct lump-sum historical funds from Oct 2022 onwards (+15,000 -> 15,175.00)
    r_hf = client.get("/finance/historical-funds")
    assert r_hf.status_code == 200
    r_lump = client.post(
        "/finance/historical-funds",
        data={
            "csrf_token": extract_csrf(r_hf.data),
            "action": "lump_sum",
            "fund_type": "SPECIAL_CONTRIBUTION",
            "contributor_name": "Oct 2022-2025 Register Collection",
            "amount": "15000",
            "payment_date": "2022-10-15",
            "payment_method": "CASH",
            "historical_source": "Village Physical Register Vol 1",
            "remarks": "Verified collection from Oct 2022",
        },
        follow_redirects=True,
    )
    assert b"Added historical fund" in r_lump.data
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("15175.00")

    # 2. Add Oct 2022 - Dec 2022 (3 months = Rs 150, 0 fine) for SEG-0002
    r_rng = client.post(
        "/finance/historical-funds",
        data={
            "csrf_token": extract_csrf(r_lump.data),
            "action": "member_range",
            "member_id": "2",
            "from_month": "2022-10",
            "to_month": "2022-12",
            "payment_date": "2022-12-31",
            "payment_method": "CASH",
            "historical_source": "2022 Member Register",
        },
        follow_redirects=True,
    )
    assert b"Recorded 3 historical month(s)" in r_rng.data
    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("15325.00")

    # 3. Fresh reset via reset_financial_tables clears all funds to 0.00 while keeping members & triggers
    conn = pymysql.connect(
        host=db_cfg["host"],
        port=db_cfg["port"],
        user=db_cfg["admin_user"],
        password=db_cfg["admin_pw"],
        database=db_cfg["test_db"],
        charset="utf8mb4",
    )
    try:
        from app.services.reset_service import reset_financial_tables
        reset_financial_tables(conn)
        with conn.cursor() as cur:
            with pytest.raises(pymysql.err.OperationalError):
                cur.execute("DELETE FROM members WHERE member_id = 3")
            conn.rollback()
    finally:
        conn.close()

    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("0.00")
        assert query_one("SELECT COUNT(*) AS cnt FROM members")["cnt"] == 3
