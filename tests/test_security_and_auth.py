"""Automated tests for authentication, forced password change, lockout, CSRF, and roles."""

from tests.conftest import extract_csrf, login_admin, login_member


def test_public_home_hides_private_member_data(client):
    r = client.get("/")
    assert r.status_code == 200
    assert b"Gorhand" in r.data
    assert b"9876543210" not in r.data
    assert b"Anita Devi" not in r.data


def test_security_headers_and_authenticated_no_cache(client):
    r_pub = client.get("/")
    assert r_pub.headers.get("X-Content-Type-Options") == "nosniff"
    assert r_pub.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert "default-src 'self'" in r_pub.headers.get("Content-Security-Policy", "")

    login_member(client)
    r_dash = client.get("/dashboard/")
    assert r_dash.status_code == 200
    assert "no-store" in r_dash.headers.get("Cache-Control", "")


def test_csrf_blocks_unprotected_post(client):
    r = client.post(
        "/auth/login",
        data={"member_code": "SEG-0002", "password": "Member@123"},
    )
    assert r.status_code == 400


def test_forced_password_change_blocks_portal_until_completed(client):
    r = client.get("/auth/login")
    client.post(
        "/auth/login",
        data={
            "csrf_token": extract_csrf(r.data),
            "member_code": "SEG-0001",
            "password": "Admin@123",
        },
    )
    # Trying to open /dashboard/ or /members/ before changing temp password redirects back
    r_dash = client.get("/dashboard/", follow_redirects=False)
    assert r_dash.status_code == 302
    assert "/auth/change-password" in r_dash.headers["Location"]


def test_account_lockout_and_admin_unlock(client):
    # Fail 5 times on SEG-0002
    for idx in range(5):
        r = client.get("/auth/login")
        r = client.post(
            "/auth/login",
            data={
                "csrf_token": extract_csrf(r.data),
                "member_code": "SEG-0002",
                "password": f"WrongPass{idx}",
            },
            follow_redirects=True,
        )
    assert b"locked" in r.data.lower()

    # Even right password is blocked while locked
    r = client.get("/auth/login")
    r = client.post(
        "/auth/login",
        data={
            "csrf_token": extract_csrf(r.data),
            "member_code": "SEG-0002",
            "password": "Member@123",
        },
        follow_redirects=True,
    )
    assert b"locked" in r.data.lower()

    # Admin unlocks SEG-0002
    login_admin(client)
    r_users = client.get("/admin/users")
    r_unlock = client.post(
        "/admin/users/2/unlock",
        data={"csrf_token": extract_csrf(r_users.data)},
        follow_redirects=True,
    )
    assert r_unlock.status_code == 200
    assert b"unlocked" in r_unlock.data.lower()

    # Logout admin and verify SEG-0002 can now log in
    client.post("/auth/logout", data={"csrf_token": extract_csrf(r_unlock.data)})
    r_ok = login_member(client)
    assert b"Member Dashboard" in r_ok.data


def test_member_role_cannot_access_admin_or_other_member_data(client):
    login_member(client)

    for admin_path in (
        "/members/",
        "/members/new",
        "/contributions/record",
        "/contributions/member/1",
        "/contributions/1/receipt",
        "/expenses/record",
        "/expenses/categories",
        "/admin/users",
        "/admin/settings",
        "/admin/audit-log",
        "/reports/?tab=member&member_id=1",
        "/reports/export/member.csv?member_id=1",
    ):
        assert client.get(admin_path).status_code == 403, f"Expected 403 on {admin_path}"

    # Can view own data
    assert client.get("/contributions/").status_code == 200
    assert client.get("/contributions/2/receipt").status_code == 200
    assert client.get("/reports/?tab=member").status_code == 200


def test_open_redirect_blocked_on_language_switch(client):
    r = client.get("/")
    resp = client.post(
        "/set-language/hi",
        data={"csrf_token": extract_csrf(r.data)},
        headers={"Referer": "https://evil.example.com/phish"},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert "evil.example.com" not in resp.headers["Location"]


def test_cloud_mysql_ssl_and_vercel_config(monkeypatch, tmp_path):
    import json
    import os
    from app.db import build_ssl_options
    from config import _resolve_writable_dir

    # 1. Default local MySQL disables SSL
    assert build_ssl_options({"MYSQL_SSL_ENABLED": False}) is None

    # 2. Cloud MySQL with MYSQL_SSL_ENABLED=True returns empty dict (TLS required)
    assert build_ssl_options({"MYSQL_SSL_ENABLED": True}) == {}

    # 3. Inline PEM certificate (Vercel env var) writes a readable CA file
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    opts = build_ssl_options({"MYSQL_SSL_CA_PEM": "line1\\nline2"})
    assert "ca" in opts and os.path.isfile(opts["ca"])
    with open(opts["ca"], "r", encoding="utf-8") as fh:
        assert fh.read() == "line1\nline2"

    # 4. Vercel writable dirs resolve under /tmp and vercel.json routes to /api/index
    import config
    monkeypatch.setattr(config, "IS_VERCEL", True)
    resolved = config._resolve_writable_dir("UPLOAD_FOLDER", "uploads", "seg_uploads")
    assert "seg_uploads" in resolved and resolved.replace("\\", "/").endswith("/tmp/seg_uploads")

    with open(os.path.join(config.BASE_DIR, "vercel.json"), "r", encoding="utf-8") as fh:
        vcfg = json.load(fh)
    assert "wsgi.py" in vcfg["functions"]
