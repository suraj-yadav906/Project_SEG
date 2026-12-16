"""Local application entry point using multi-threaded Waitress WSGI for fast responses."""

import os
from waitress import serve
from app import create_app

app = create_app(os.environ.get("FLASK_ENV", "development"))

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    if os.environ.get("USE_FLASK_RELOADER") == "1":
        app.run(host="127.0.0.1", port=port, debug=app.config["DEBUG"], threaded=True)
    else:
        print(f"SEG Portal running fast on http://127.0.0.1:{port} (Waitress, 8 threads)")
        serve(app, host="127.0.0.1", port=port, threads=8)
