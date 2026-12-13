"""OIDC identifies users; database memberships authorize each resource access."""

import hashlib
from functools import wraps
from urllib.parse import urlencode

import jwt
from authlib.integrations.flask_client import OAuth
from flask import Blueprint, abort, current_app, g, redirect, request, session
from flask_wtf.csrf import CSRFProtect

from app.models import Membership, db

csrf = CSRFProtect()
bp = Blueprint("auth", __name__, url_prefix="/auth")


def principal_id(issuer, subject):
    return hashlib.sha256(f"{issuer}\0{subject}".encode()).hexdigest()


def initialize(app):
    oauth = OAuth(app)
    oauth.register(
        "identity",
        client_id=app.config["OIDC_CLIENT_ID"],
        client_secret=app.config["OIDC_CLIENT_SECRET"],
        server_metadata_url=app.config["OIDC_ISSUER"] + "/.well-known/openid-configuration",
        client_kwargs={"scope": "openid profile", "code_challenge_method": "S256"},
    )
    app.extensions["oauth_client"] = oauth.identity
    app.extensions["jwk_client"] = jwt.PyJWKClient(
        app.config.get("OIDC_JWKS_URL")
        or app.config["OIDC_ISSUER"] + "/protocol/openid-connect/certs",
        timeout=5,
    )


def load_identity():
    g.principal = None
    g.membership = None
    g.bearer = False
    authorization = request.headers.get("Authorization", "")
    if authorization:
        if not authorization.startswith("Bearer "):
            abort(401, "Bearer token required")
        token = authorization[7:]
        try:
            key = current_app.extensions["jwk_client"].get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=current_app.config["OIDC_AUDIENCE"],
                issuer=current_app.config["OIDC_ISSUER"],
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
            if not isinstance(claims["sub"], str) or len(claims["sub"]) > 200:
                abort(401, "Invalid subject")
            g.principal = principal_id(claims["iss"], claims["sub"])
            g.bearer = True
        except (jwt.PyJWTError, jwt.PyJWKClientError, ValueError):
            abort(401, "Invalid or expired access token")
    else:
        g.principal = session.get("principal")
    if g.principal:
        memberships = db.session.scalars(
            db.select(Membership).filter_by(principal=g.principal).order_by(Membership.workspace_id)
        ).all()
        requested = request.headers.get("X-Workspace-ID") or session.get("workspace")
        g.memberships = memberships
        g.membership = next((m for m in memberships if m.workspace_id == requested), None)
        if not requested and memberships:
            g.membership = memberships[0]
    if g.principal and not g.bearer and request.method not in {"GET", "HEAD", "OPTIONS"}:
        csrf.protect()


def require_member():
    if not g.principal:
        abort(401, "Sign in to continue")
    if not g.membership:
        abort(403, "Workspace membership required")


def roles(*allowed):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            require_member()
            if g.membership.role not in allowed:
                abort(403, "This role cannot perform that action")
            return fn(*args, **kwargs)

        return wrapped

    return decorate


@bp.get("/login")
def login():
    return current_app.extensions["oauth_client"].authorize_redirect(
        current_app.config["PUBLIC_URL"].rstrip("/") + "/auth/callback"
    )


@bp.get("/callback")
def callback():
    try:
        token = current_app.extensions["oauth_client"].authorize_access_token()
        claims = token["userinfo"]
        if claims["iss"] != current_app.config["OIDC_ISSUER"]:
            abort(401)
        subject = claims["sub"]
        if not isinstance(subject, str) or len(subject) > 200:
            abort(401)
    except (KeyError, ValueError):
        abort(401, "Login failed")
    # The Redis session ID is regenerated to prevent session fixation.
    session.clear()
    session["principal"] = principal_id(claims["iss"], subject)
    session["id_token"] = token["id_token"]
    current_app.session_interface.regenerate(session)
    session.permanent = True
    return redirect("/")


@bp.post("/logout")
def logout():
    id_token = session.get("id_token")
    session.clear()
    params = {
        "client_id": current_app.config["OIDC_CLIENT_ID"],
        "post_logout_redirect_uri": current_app.config["PUBLIC_URL"].rstrip("/") + "/",
    }
    if id_token:
        params["id_token_hint"] = id_token
    return redirect(
        current_app.config["OIDC_ISSUER"] + "/protocol/openid-connect/logout?" + urlencode(params)
    )
