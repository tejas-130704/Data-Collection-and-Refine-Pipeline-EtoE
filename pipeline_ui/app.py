"""Standalone dev server: python -m pipeline_ui.app --base DATA --root PIPELINE_ROOT [--mock]"""
import argparse
import os

from flask import Flask, redirect

from . import create_blueprint


def make_app(base, root, mock=False):
    app = Flask(__name__)
    app.register_blueprint(create_blueprint(base, root, mock=mock))
    app.add_url_rule("/", "root", lambda: redirect("/pipeline/"))
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("PIPELINE_BASE_DIR", "data"))
    ap.add_argument("--root", default=os.environ.get("PIPELINE_ROOT", "."))
    ap.add_argument("--mock", action="store_true", default=os.environ.get("PIPELINE_UI_MOCK") == "1")
    ap.add_argument("--port", type=int, default=5055)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    # use_reloader=False: the scheduler thread must exist exactly once
    make_app(a.base, a.root, a.mock).run(host=a.host, port=a.port, threaded=True, use_reloader=False)
