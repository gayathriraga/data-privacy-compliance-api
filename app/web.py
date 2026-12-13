from flask import (
    Blueprint,
    abort,
    current_app,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
)
from sqlalchemy import text

from app.auth import require_member
from app.models import db
from app.storage import store

bp = Blueprint("web", __name__)


@bp.get("/")
def index():
    if not g.principal:
        return render_template("login.html")
    require_member()
    return render_template(
        "dashboard.html",
        role=g.membership.role,
        workspace=g.membership.workspace_id,
        memberships=g.memberships,
    )


@bp.post("/workspace")
def workspace():
    if not g.principal:
        abort(401)
    target = request.form.get("workspace")
    if not any(m.workspace_id == target for m in g.memberships):
        abort(403)
    session["workspace"] = target
    return redirect("/")


@bp.get("/health/live")
def live():
    return jsonify(status="alive")


@bp.get("/health/ready")
def ready():
    try:
        db.session.execute(text("SELECT 1"))
        current_app.config["SESSION_REDIS"].ping()
        store().client.head_bucket(Bucket=store().bucket)
    except Exception:
        return jsonify(status="unavailable"), 503
    return jsonify(status="ready")
