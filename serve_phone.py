"""Safe Waitress WSGI server for testing SEG on phones over local Wi-Fi (LAN)."""

import os
from waitress import serve
from app import create_app
from app.services.network import detect_lan_ip


def main():
    port = int(os.environ.get("PORT", "5000"))
    app = create_app("development")

    # Security hardening for LAN exposure: NEVER expose Flask debug console on Wi-Fi
    app.config["DEBUG"] = False
    app.debug = False
    app.config["SESSION_COOKIE_SECURE"] = False  # local Wi-Fi uses HTTP

    if not app.config.get("SECRET_KEY") or app.config["SECRET_KEY"].startswith("dev-only"):
        print("WARNING: Set a strong SECRET_KEY in .env before sharing over Wi-Fi.")

    lan_ip = detect_lan_ip()
    print("=" * 64)
    print("  Society Empowerment Group (SEG) — Safe Phone Access Server")
    print("=" * 64)
    print(f"  PC Browser    : http://127.0.0.1:{port}")
    print(f"  Phone Browser : http://{lan_ip}:{port}")
    print("  Mode          : Waitress WSGI (Debug OFF, CSRF ON)")
    print("-" * 64)
    print("  Tip: Open Admin -> Phone Access on your PC to show a")
    print("       scannable QR code for village members' phones.")
    print("  Press Ctrl+C to stop the server.")
    print("=" * 64)

    serve(app, host="0.0.0.0", port=port, threads=6)


if __name__ == "__main__":
    main()
