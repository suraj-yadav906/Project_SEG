"""Safe Waitress WSGI entry point for Cloudflare Quick Tunnel or local LAN."""

import os
from werkzeug.middleware.proxy_fix import ProxyFix
from app import create_app

os.environ.setdefault("ENABLE_PROXY_FIX", "true")
application = create_app(os.environ.get("FLASK_ENV", "development"))

# Never expose Flask's debug console / PIN over any shared or public link
application.config["DEBUG"] = False
application.debug = False
application.config["SESSION_COOKIE_SECURE"] = False

if not isinstance(application.wsgi_app, ProxyFix):
    application.wsgi_app = ProxyFix(
        application.wsgi_app, x_for=1, x_proto=1, x_host=1
    )

app = application
