"""Start the website and the background scheduler."""
import os
from urllib.parse import urlsplit

from app import make_app


def serve(app):
    app.scheduler.start()
    port = int(os.environ.get("PORT") or urlsplit(app.cfg.base_url).port or 5000)
    host = os.environ.get("HOST", "127.0.0.1")
    print(f"Open {app.cfg.base_url}   (press Ctrl+C to stop)")
    if app.cfg.missing:
        print("Still missing: " + ", ".join(app.cfg.missing) + ". See SETUP.md.")
    try:
        from waitress import serve as run
        run(app, host=host, port=port, threads=8, max_request_body_size=app.config["MAX_CONTENT_LENGTH"])
    except ImportError:
        app.run(host=host, port=port, threaded=True)


if __name__ == "__main__":
    serve(make_app())
