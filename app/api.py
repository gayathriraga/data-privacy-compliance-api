import csv
import io

from flask import Blueprint, abort, current_app, g, jsonify, request, send_file, url_for
from sqlalchemy.exc import IntegrityError

from app.auth import principal_id, require_member, roles
from app.jobs import request_purge, submit
from app.models import (
    Artifact,
    Attempt,
    Finding,
    Job,
    Membership,
    Outbox,
    RuleSet,
    Workspace,
    audit,
    db,
)
from app.rules import SEVERITIES, validate_definition
from app.storage import store

bp = Blueprint("api", __name__, url_prefix="/api/v2")
bp.before_request(require_member)


def job_access(job_id, *, owner_only=False):
    job = db.session.get(Job, job_id)
    if (
        not job
        or job.workspace_id != g.membership.workspace_id
        or (
            job.owner != g.principal
            and (owner_only or g.membership.role not in {"reviewer", "admin"})
        )
    ):
        abort(404, "Job not found")
    return job


def serialize(job):
    artifacts = []
    if job.state == "succeeded" and job.owner == g.principal:
        artifacts = [
            {
                "id": a.id,
                "kind": a.kind,
                "url": url_for("api.download", job_id=job.id, artifact_id=a.id),
            }
            for a in db.session.scalars(db.select(Artifact).where(Artifact.job_id == job.id))
        ]
    return {
        "id": job.id,
        "industry": job.rule_set.industry,
        "state": job.state,
        "rule_set_id": job.rule_set_id,
        "rule_version": job.rule_set.version,
        "rule_digest": job.rule_set.digest,
        "application_version": job.application_version,
        "evaluation_at": job.evaluation_at.isoformat() + "Z",
        "created_at": job.created_at.isoformat() + "Z",
        "total_rows": job.total_rows,
        "processed_rows": job.processed_rows,
        "attempt_count": job.attempt_count,
        "failure_code": job.failure_code,
        "summary": job.summary if job.state == "succeeded" else None,
        "artifacts": artifacts,
    }


def pagination():
    try:
        page = int(request.args.get("page", "1"))
        limit = int(request.args.get("limit", "30"))
    except ValueError:
        abort(400, "Invalid pagination")
    if page < 1 or not 1 <= limit <= 100:
        abort(400, "Page must be positive; limit must be from 1 to 100")
    return page, limit


@bp.get("/me")
def me():
    return jsonify(
        workspace_id=g.membership.workspace_id, role=g.membership.role, principal=g.principal
    )


@bp.get("/rule-sets")
def rule_sets():
    rows = db.session.scalars(
        db.select(RuleSet)
        .where(
            (RuleSet.workspace_id.is_(None)) | (RuleSet.workspace_id == g.membership.workspace_id)
        )
        .order_by(RuleSet.industry, RuleSet.created_at)
    )
    return jsonify(
        items=[
            {
                "id": r.id,
                "industry": r.industry,
                "version": r.version,
                "digest": r.digest,
                "retired": r.retired,
                "scope": "bundled" if r.workspace_id is None else "workspace",
                "definition": r.definition,
            }
            for r in rows
        ]
    )


@bp.post("/rule-sets")
@roles("admin")
def publish_rules():
    definition = request.get_json()
    try:
        digest = validate_definition(definition)
    except (ValueError, TypeError, KeyError):
        abort(400, "Invalid rule definition; see the rule schema documentation")
    version = RuleSet(
        workspace_id=g.membership.workspace_id,
        industry=definition["industry"],
        version=definition["version"],
        definition=definition,
        digest=digest,
    )
    db.session.add(version)
    try:
        db.session.flush()
        audit(g.membership.workspace_id, g.principal, "rules.published", version.id)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        abort(409, "That industry and version already exists")
    return jsonify(id=version.id, digest=digest), 201


@bp.patch("/rule-sets/<version_id>")
@roles("admin")
def retire_rules(version_id):
    body = request.get_json()
    if body != {"retired": True}:
        abort(400, "Definitions are immutable; only retirement is allowed")
    version = db.get_or_404(RuleSet, version_id)
    if version.workspace_id != g.membership.workspace_id:
        abort(403, "Only workspace-owned rules can be retired")
    version.retired = True
    audit(g.membership.workspace_id, g.principal, "rules.retired", version.id)
    db.session.commit()
    return jsonify(id=version.id, retired=True)


@bp.post("/jobs")
@roles("analyst", "admin")
def create_job():
    upload = request.files.get("file")
    rule = db.session.get(RuleSet, request.form.get("rule_set_id", ""))
    if (
        not upload
        or not rule
        or rule.retired
        or rule.workspace_id not in {None, g.membership.workspace_id}
    ):
        abort(400, "A CSV file and an active rule_set_id are required")
    industry = request.form.get("industry")
    if industry and industry != rule.industry:
        abort(400, "Industry does not match rule set")
    content = upload.stream.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
    if len(content) > current_app.config["MAX_CONTENT_LENGTH"]:
        abort(413, "Upload too large")
    try:
        job = submit(
            content, rule, g.membership, g.principal, request.headers.get("Idempotency-Key")
        )
    except (ValueError, csv.Error):
        abort(400, "Invalid CSV: check UTF-8 encoding, column names, row lengths and limits")
    response = jsonify(serialize(job))
    response.status_code = 202
    response.headers["Location"] = url_for("api.get_job", job_id=job.id)
    return response


@bp.get("/jobs")
def list_jobs():
    page, limit = pagination()
    query = db.select(Job).where(Job.workspace_id == g.membership.workspace_id)
    if g.membership.role == "analyst":
        query = query.where(Job.owner == g.principal)
    result = db.paginate(
        query.order_by(Job.created_at.desc(), Job.id), page=page, per_page=limit, error_out=False
    )
    return jsonify(
        items=[serialize(job) for job in result.items],
        page=page,
        total=result.total,
        pages=result.pages,
    )


@bp.get("/jobs/<job_id>")
def get_job(job_id):
    job = job_access(job_id)
    result = serialize(job)
    result["attempts"] = [
        {"number": a.number, "state": a.state}
        for a in db.session.scalars(
            db.select(Attempt).filter_by(job_id=job.id).order_by(Attempt.number)
        )
    ]
    return jsonify(result)


@bp.get("/jobs/<job_id>/findings")
def findings(job_id):
    job = job_access(job_id)
    if job.state != "succeeded":
        abort(409, "Findings are available only after successful processing")
    query = db.select(Finding).filter_by(job_id=job.id, attempt_id=job.active_attempt)
    for field, allowed in [
        ("outcome", {"pass", "fail", "not_applicable", "error"}),
        ("severity", SEVERITIES),
        ("rule_id", {r["id"] for r in job.rule_set.definition["rules"]}),
    ]:
        value = request.args.get(field)
        if value:
            if value not in allowed:
                abort(400, "Invalid finding filter")
            query = query.where(getattr(Finding, field) == value)
    page, limit = pagination()
    result = db.paginate(
        query.order_by(Finding.row_number, Finding.rule_id),
        page=page,
        per_page=limit,
        error_out=False,
    )
    fields = ["row_number", "rule_id", "outcome", "severity", "weight", "message"]
    return jsonify(
        items=[{f: getattr(row, f) for f in fields} for row in result.items],
        page=page,
        pages=result.pages,
        total=result.total,
    )


@bp.get("/jobs/<job_id>/artifacts/<artifact_id>")
def download(job_id, artifact_id):
    job = job_access(job_id, owner_only=True)
    if job.state != "succeeded":
        abort(409, "Artifacts are not available")
    artifact = db.session.get(Artifact, artifact_id)
    if not artifact or artifact.job_id != job.id:
        abort(404)
    # Proxy bytes instead of issuing a reusable public link. Authorization happens on every read.
    content = store().get(artifact.key)
    audit(job.workspace_id, g.principal, "artifact.downloaded", artifact.id)
    db.session.commit()
    return send_file(
        io.BytesIO(content),
        mimetype="text/csv",
        as_attachment=True,
        download_name=f"{job.id}-{artifact.kind}.csv",
    )


@bp.post("/jobs/<job_id>/retry")
@roles("analyst", "admin")
def retry_job(job_id):
    job = job_access(job_id, owner_only=g.membership.role != "admin")
    # Scope check plus a row lock serialize two simultaneous retries.
    job = db.session.scalar(
        db.select(Job)
        .where(Job.id == job.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job.state != "failed" or job.attempt_count >= current_app.config["MAX_ATTEMPTS"]:
        abort(409, "Job is not eligible for retry")
    job.state = "queued"
    job.failure_code = None
    job.completed_at = None
    db.session.add(Outbox(job_id=job.id))
    audit(job.workspace_id, g.principal, "job.retry_requested", job.id)
    db.session.commit()
    return jsonify(serialize(job)), 202


@bp.delete("/jobs/<job_id>")
@roles("analyst", "admin")
def purge_job(job_id):
    job = job_access(job_id, owner_only=g.membership.role != "admin")
    job = db.session.scalar(
        db.select(Job)
        .where(Job.id == job.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    request_purge(job, g.principal)
    return jsonify(id=job.id, state=job.state), 202


@bp.put("/memberships")
@roles("admin")
def set_membership():
    body = request.get_json()
    if (
        not isinstance(body, dict)
        or set(body) != {"subject", "role"}
        or not isinstance(body["subject"], str)
        or not 1 <= len(body["subject"]) <= 200
        or not isinstance(body["role"], str)
        or body["role"] not in {"analyst", "reviewer", "admin", "removed"}
    ):
        abort(400, "Expected identity-provider subject and supported role")
    db.session.scalar(
        db.select(Workspace).where(Workspace.id == g.membership.workspace_id).with_for_update()
    )
    principal = principal_id(current_app.config["OIDC_ISSUER"], body["subject"])
    member = db.session.scalar(
        db.select(Membership).filter_by(workspace_id=g.membership.workspace_id, principal=principal)
    )
    if member and member.role == "admin" and body["role"] != "admin":
        admins = db.session.scalars(
            db.select(Membership).filter_by(workspace_id=g.membership.workspace_id, role="admin")
        ).all()
        if len(admins) == 1:
            abort(409, "Workspace must retain an administrator")
    if member is None:
        member = Membership(
            workspace_id=g.membership.workspace_id, principal=principal, role=body["role"]
        )
        db.session.add(member)
    if body["role"] == "removed":
        db.session.delete(member)
    else:
        member.role = body["role"]
    audit(g.membership.workspace_id, g.principal, "membership.changed", principal)
    db.session.commit()
    return jsonify(updated=True)
