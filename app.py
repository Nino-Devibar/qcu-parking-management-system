"""QCU Parking Management System - central backend (Flask + PostgreSQL).

Setup once:  python manage.py init-db   then   python manage.py migrate
Run:         python app.py   then open http://127.0.0.1:5000
First launch creates the account Admin / password, which must be changed at first login.
"""
from datetime import date, datetime

from flask import Flask, jsonify, request, send_from_directory
from flask.json.provider import DefaultJSONProvider

import admin
import auth
import config
import gate
import people
import records


class JSONProvider(DefaultJSONProvider):
    @staticmethod
    def default(o):
        if isinstance(o, (datetime, date)):
            return o.isoformat()  # with time zone offset, read by the browser as-is
        return DefaultJSONProvider.default(o)


def create_app():
    if not config.SECRET_KEY:
        raise RuntimeError("SECRET_KEY is not set; run python manage.py init-db to create .env")
    app = Flask(__name__, static_folder="static", static_url_path="")
    app.json = JSONProvider(app)
    app.secret_key = config.SECRET_KEY
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=8 * 1024 * 1024,  # captured plate images
    )
    app.register_blueprint(auth.bp)
    app.register_blueprint(people.bp)
    app.register_blueprint(gate.bp)
    app.register_blueprint(records.bp)
    app.register_blueprint(admin.bp)

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith("/api/"):
            return jsonify(error="Not found."), 404
        return e

    @app.errorhandler(405)
    def not_allowed(e):
        return jsonify(error="Method not allowed."), 405

    auth.ensure_initial_admin()
    return app


app = create_app()



def _purge_images_hourly():
    import threading
    import traceback

    try:
        n = gate.purge_old_images()
        if n:
            print(f"Deleted {n} captured plate images past the retention period")
    except Exception:
        traceback.print_exc()
    t = threading.Timer(3600, _purge_images_hourly)
    t.daemon = True
    t.start()


if __name__ == "__main__":
    from waitress import serve

    _purge_images_hourly()

    print(f"QCU Parking backend on http://{config.HOST}:{config.PORT}")
    serve(app, host=config.HOST, port=config.PORT, threads=16)
