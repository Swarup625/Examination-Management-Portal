import os
from flask import Flask, g, jsonify, render_template
from db import connect_db, init_db
from security import api_error
from routes.auth import auth_bp
from routes.catalog import catalog_bp
from routes.admin import admin_bp
from routes.examiner import examiner_bp
from routes.student import student_bp

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("EMP_SECRET_KEY", "change-this-development-secret-before-deployment")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("EMP_HTTPS_ONLY", "0") == "1"
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024

for bp in (auth_bp, catalog_bp, admin_bp, examiner_bp, student_bp):
    app.register_blueprint(bp)


@app.before_request
def open_connection():
    g.db = connect_db()


@app.teardown_request
def close_connection(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "service": "EMP V2", "database": "sqlite"})


@app.get("/api/health/details")
def health_details():
    redis_ok = False
    try:
        import redis
        redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"), socket_connect_timeout=1).ping()
        redis_ok = True
    except Exception:
        pass
    return jsonify({
        "ok": True,
        "database": "sqlite",
        "redis": "connected" if redis_ok else "not connected",
        "celery": "configured" if os.environ.get("REDIS_URL") else "not configured",
    })


@app.errorhandler(413)
def request_too_large(_error):
    return api_error("Request body is too large.", 413)


@app.errorhandler(500)
def server_error(_error):
    return api_error("An unexpected server error occurred.", 500)


if __name__ == "__main__":
    init_db()
    app.run(
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("EMP_DEBUG", "1") == "1",
    )
