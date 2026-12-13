import json
import logging
from urllib.parse import urlsplit

import redis
from flask import Flask, jsonify, request
from flask_session import Session
from werkzeug.exceptions import HTTPException

from app import auth
from app.config import settings
from app.models import db
from app.storage import ObjectStore


def create_app(overrides=None):
    app = Flask(__name__)
    app.config.from_mapping(settings())
    app.config.update(overrides or {})
    issuer = urlsplit(app.config["OIDC_ISSUER"])
    if issuer.scheme not in {"http", "https"} or not issuer.netloc:
        raise RuntimeError("OIDC_ISSUER must be a valid HTTP(S) issuer URL")
    identity_origin = f"{issuer.scheme}://{issuer.netloc}"
    for key in ("SECRET_KEY", "SQLALCHEMY_DATABASE_URI", "S3_ACCESS_KEY", "S3_SECRET_KEY"):
        if not app.config.get(key):
            raise RuntimeError(f"Missing required configuration: {key}")
    if len(app.config["SECRET_KEY"]) < 32:
        raise RuntimeError("SECRET_KEY must be at least 32 characters")
    for key in (
        "LEASE_SECONDS",
        "RETENTION_DAYS",
        "MAX_ROWS",
        "MAX_CONTENT_LENGTH",
        "MAX_ATTEMPTS",
    ):
        if app.config[key] < 1:
            raise RuntimeError(f"{key} must be positive")
    app.config["WTF_CSRF_CHECK_DEFAULT"] = False
    app.config.setdefault("SESSION_REDIS", redis.Redis.from_url(app.config["REDIS_URL"]))
    db.init_app(app)
    Session(app)
    auth.csrf.init_app(app)
    auth.initialize(app)
    app.extensions["objects"] = ObjectStore(app.config)
    app.before_request(auth.load_identity)
    app.register_blueprint(auth.bp)

    from app.api import bp as api_bp
    from app.web import bp as web_bp
    from app.cli import register

    app.register_blueprint(api_bp)
    app.register_blueprint(web_bp)
    register(app)

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description, status=error.code), error.code

    @app.errorhandler(Exception)
    def server_error(error):
        db.session.rollback()
        # Exception messages may contain SQL parameters. Log the type, not uploaded values.
        app.logger.error(
            json.dumps(
                {
                    "event": "request_failed",
                    "type": type(error).__name__,
                    "endpoint": request.endpoint,
                }
            )
        )
        if app.testing:
            raise error
        return jsonify(error="Service unavailable; retry later", status=503), 503

    @app.after_request
    def secure_response(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'; "
            f"form-action 'self' {identity_origin}"
        )
        response.headers["Cache-Control"] = "no-store"
        if app.config["SESSION_COOKIE_SECURE"]:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    logging.getLogger("boto3").setLevel(logging.WARNING)
    return app
