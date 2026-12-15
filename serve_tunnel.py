"""One-command safe Waitress + Cloudflare Quick Tunnel launcher for SEG Gorhand."""

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from waitress import serve

from wsgi_local import app


def find_cloudflared():
    """Locate cloudflared binary on PATH or standard Windows install locations."""
    found = shutil.which("cloudflared")
    if found:
        return found
    for candidate in (
        r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
        r"C:\Program Files\cloudflared\cloudflared.exe",
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


def main():
    port = int(os.environ.get("PORT", "5000"))

    if not app.config.get("SECRET_KEY") or app.config["SECRET_KEY"].startswith("dev-only"):
        print("WARNING: Set a strong SECRET_KEY in .env before sharing a public tunnel link.")

    cloudflared_bin = find_cloudflared()
    if not cloudflared_bin:
        print("=" * 68)
        print("  cloudflared is not installed on this PC yet.")
        print("  Install it once in PowerShell:")
        print("    winget install Cloudflare.cloudflared")
        print("  Then close & reopen PowerShell and run: python serve_tunnel.py")
        print("-" * 68)
        print(f"  Running Waitress safely on http://127.0.0.1:{port} (Debug OFF)...")
        print("=" * 68)
        serve(app, host="127.0.0.1", port=port, threads=6)
        return

    server_error = []

    def run_waitress():
        try:
            serve(app, host="127.0.0.1", port=port, threads=6)
        except Exception as exc:  # pragma: no cover - runtime port/bind error
            server_error.append(exc)

    server_thread = threading.Thread(target=run_waitress, daemon=True)
    server_thread.start()
    time.sleep(1.0)
    if server_error:
        print(f"ERROR: Could not start Waitress on 127.0.0.1:{port}: {server_error[0]}")
        sys.exit(1)

    print("=" * 68)
    print("  SEG Gorhand — Starting Safe Waitress + Cloudflare Quick Tunnel...")
    print(f"  Local PC URL : http://127.0.0.1:{port} (Debug OFF, ProxyFix ON)")
    print("  Waiting for your free https://...trycloudflare.com link...")
    print("=" * 68)

    proc = subprocess.Popen(
        [cloudflared_bin, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    url_pattern = re.compile(r"https://([a-zA-Z0-9\-]+)\.trycloudflare\.com")
    reserved_subdomains = {"api", "www", "update", "developers", "dash"}
    tunnel_announced = False
    captured_lines = []
    exit_code = 0

    try:
        for line in proc.stdout:
            clean_line = line.rstrip()
            if not tunnel_announced and clean_line:
                captured_lines.append(clean_line)
            match = url_pattern.search(line)
            if (
                match
                and not tunnel_announced
                and match.group(1).lower() not in reserved_subdomains
                and "ERR" not in line
                and "failed" not in line.lower()
            ):
                tunnel_url = match.group(0)
                app.config["PUBLIC_TUNNEL_URL"] = tunnel_url
                tunnel_announced = True
                print("\n" + "*" * 68)
                print(f"  LIVE MOBILE DATA LINK : {tunnel_url}")
                print("  Share this link in your SEG WhatsApp group!")
                print(f"  Or open {tunnel_url}/admin/phone-access for a scannable QR.")
                print("  Keep this window open; press Ctrl+C to shut down.")
                print("*" * 68 + "\n")
        rc = proc.wait()
        if not tunnel_announced:
            exit_code = rc or 1
            print(f"\nERROR: cloudflared stopped before creating a tunnel (exit code {rc}).")
            if captured_lines:
                print("--- cloudflared output ---")
                for err_line in captured_lines[-20:]:
                    print(err_line)
                print("--------------------------")
            print("Tip: Check your internet connection, or use Option 2 (same Wi-Fi/hotspot):")
            print("  python serve_phone.py")
    except KeyboardInterrupt:
        print("\nShutting down Cloudflare Quick Tunnel...")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        sys.exit(exit_code)


if __name__ == "__main__":
    main()
