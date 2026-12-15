"""Automated tests for Smart UPI QR, Member Payment Claims, and 1-Click Admin Approval."""

from decimal import Decimal
import pymysql
import pytest

from app.services.finance_service import get_financial_summary
from tests.conftest import extract_csrf, login_admin, login_member


def test_upi_qr_settings_claim_submit_reject_resubmit_and_approve(client, app, db_cfg):
    # 1. Admin configures official SEG UPI ID in Settings
    login_admin(client)
    r_set = client.get("/admin/settings")
    r_set = client.post(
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
            "upi_vpa": "seggorhand@sbi",
            "upi_payee_name": "SEG Gorhand",
        },
        follow_redirects=True,
    )
    assert r_set.status_code == 200
    client.post("/auth/logout", data={"csrf_token": extract_csrf(r_set.data)})

    # 2. Member SEG-0002 visits /contributions/pay and sees UPI QR & deep link
    login_member(client, "SEG-0002", "Member@123")
    r_pay = client.get("/contributions/pay")
    assert r_pay.status_code == 200
    assert b"seggorhand@sbi" in r_pay.data
    assert b"upi://pay?" in r_pay.data

    # 3. Member submits late payment claim for Feb 2026 (paid 2026-02-15 -> Rs 50 + Rs 25)
    r_sub = client.post(
        "/contributions/pay",
        data={
            "csrf_token": extract_csrf(r_pay.data),
            "for_month": "2026-02",
            "payment_date": "2026-02-15",
            "payment_method": "UPI",
            "reference_id": "412345678901",
            "notes": "Paid via PhonePe",
        },
        follow_redirects=True,
    )
    assert r_sub.status_code == 200
    assert b"412345678901" in r_sub.data
    assert b"PENDING APPROVAL" in r_sub.data

    # Duplicate pending claim for same month blocked
    r_dup_m = client.post(
        "/contributions/pay",
        data={
            "csrf_token": extract_csrf(r_sub.data),
            "for_month": "2026-02",
            "payment_date": "2026-02-15",
            "payment_method": "UPI",
            "reference_id": "412345678999",
        },
        follow_redirects=True,
    )
    assert b"already have a pending claim" in r_dup_m.data

    # Member cannot access Admin claims queue or approve/reject
    assert client.get("/contributions/claims").status_code == 403
    assert client.post("/contributions/claims/1/approve", data={"csrf_token": extract_csrf(r_sub.data)}).status_code == 403
    client.post("/auth/logout", data={"csrf_token": extract_csrf(r_sub.data)})

    # 4. Another member SEG-0003 cannot reuse the same UTR 412345678901
    login_member(client, "SEG-0003", "Member@123")
    r_p3 = client.get("/contributions/pay")
    r_dup_ref = client.post(
        "/contributions/pay",
        data={
            "csrf_token": extract_csrf(r_p3.data),
            "for_month": "2026-03",
            "payment_date": "2026-03-05",
            "payment_method": "UPI",
            "reference_id": "412345678901",
        },
        follow_redirects=True,
    )
    assert b"already been submitted" in r_dup_ref.data
    client.post("/auth/logout", data={"csrf_token": extract_csrf(r_dup_ref.data)})

    # 5. Admin rejects claim 1 (typo in UTR)
    login_member(client, "SEG-0001", "TestAdmin@2026")
    r_q = client.get("/contributions/claims")
    assert b"412345678901" in r_q.data
    r_rej = client.post(
        "/contributions/claims/1/reject",
        data={
            "csrf_token": extract_csrf(r_q.data),
            "reason": "UTR typo, please verify last 4 digits",
        },
        follow_redirects=True,
    )
    assert b"rejected" in r_rej.data.lower()
    client.post("/auth/logout", data={"csrf_token": extract_csrf(r_rej.data)})

    # 6. Member SEG-0002 resubmits corrected UTR 499999999999
    login_member(client, "SEG-0002", "Member@123")
    r_p2 = client.get("/contributions/pay")
    r_resub = client.post(
        "/contributions/pay",
        data={
            "csrf_token": extract_csrf(r_p2.data),
            "for_month": "2026-02",
            "payment_date": "2026-02-15",
            "payment_method": "UPI",
            "reference_id": "499999999999",
        },
        follow_redirects=True,
    )
    assert b"499999999999" in r_resub.data
    client.post("/auth/logout", data={"csrf_token": extract_csrf(r_resub.data)})

    # 7. Admin 1-Click Approves claim 2 -> balance increases 175 -> 250 (50 + 25 fine)
    r_adm2 = client.get("/auth/login")
    r_adm2 = client.post(
        "/auth/login",
        data={
            "csrf_token": extract_csrf(r_adm2.data),
            "member_code": "SEG-0001",
            "password": "TestAdmin@2026",
        },
        follow_redirects=True,
    )
    r_q2 = client.get("/contributions/claims")
    r_app = client.post(
        "/contributions/claims/2/approve",
        data={"csrf_token": extract_csrf(r_q2.data)},
        follow_redirects=True,
    )
    assert r_app.status_code == 200
    assert b"Approved claim" in r_app.data

    with app.app_context():
        assert get_financial_summary()["available_balance"] == Decimal("250.00")

    # 8. DB trigger blocks DELETE on payment_claims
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
            with pytest.raises(pymysql.err.OperationalError):
                cur.execute("DELETE FROM payment_claims WHERE claim_id = 1")
            conn.rollback()
    finally:
        conn.close()


def test_admin_phone_access_page_and_waitress_runners(client, app):
    import serve_phone
    import serve_tunnel
    import wsgi_local
    from werkzeug.middleware.proxy_fix import ProxyFix
    from app.services.network import detect_lan_ip

    ip = detect_lan_ip()
    assert ip and isinstance(ip, str)
    assert hasattr(serve_phone, "main")
    assert hasattr(serve_tunnel, "main")
    assert wsgi_local.app.debug is False
    assert isinstance(wsgi_local.app.wsgi_app, ProxyFix)

    login_member(client, "SEG-0002", "Member@123")
    assert client.get("/admin/phone-access").status_code == 403
    client.post("/auth/logout", data={"csrf_token": extract_csrf(client.get("/dashboard/").data)})

    login_admin(client)
    app.config["PUBLIC_TUNNEL_URL"] = "https://demo-village.trycloudflare.com"
    r = client.get("/admin/phone-access")
    assert r.status_code == 200
    assert b"phoneAccessQrHolder" in r.data
    assert b"tunnelAccessQrHolder" in r.data
    assert b"https://demo-village.trycloudflare.com" in r.data
    assert b"https://wa.me/?text=" in r.data

