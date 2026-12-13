"""Durable state; CSV values belong in private storage, not findings or logs."""

import uuid
from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import UniqueConstraint, event, inspect

db = SQLAlchemy()


def uid():
    return str(uuid.uuid4())


def now():
    # Store UTC consistently across PostgreSQL and the SQLite unit-test adapter.
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Workspace(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=uid)
    name = db.Column(db.String(80), nullable=False, unique=True)


class Membership(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=uid)
    workspace_id = db.Column(db.ForeignKey("workspace.id"), nullable=False, index=True)
    workspace = db.relationship(Workspace)
    principal = db.Column(db.String(600), nullable=False)
    role = db.Column(db.String(12), nullable=False)
    __table_args__ = (UniqueConstraint("workspace_id", "principal"),)


class RuleSet(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=uid)
    workspace_id = db.Column(db.ForeignKey("workspace.id"), nullable=True)
    industry = db.Column(db.String(24), nullable=False)
    version = db.Column(db.String(40), nullable=False)
    digest = db.Column(db.String(64), nullable=False)
    definition = db.Column(db.JSON, nullable=False)
    retired = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    __table_args__ = (UniqueConstraint("workspace_id", "industry", "version"),)


@event.listens_for(RuleSet, "before_update")
def immutable_rules(mapper, connection, target):
    if any(
        inspect(target).attrs[k].history.has_changes()
        for k in ("workspace_id", "industry", "version", "definition", "digest")
    ):
        raise ValueError("Publish a new version instead of editing a rule definition")


class Job(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=uid)
    workspace_id = db.Column(db.ForeignKey("workspace.id"), nullable=False, index=True)
    owner = db.Column(db.String(600), nullable=False)
    rule_set_id = db.Column(db.ForeignKey("rule_set.id"), nullable=False)
    rule_set = db.relationship(RuleSet)
    evaluation_at = db.Column(db.DateTime, nullable=False, default=now)
    application_version = db.Column(db.String(64), nullable=False)
    checksum = db.Column(db.String(64), nullable=False)
    input_bytes = db.Column(db.Integer, nullable=False)
    input_key = db.Column(db.String(400), nullable=False)
    idempotency_key = db.Column(db.String(128))
    state = db.Column(db.String(16), nullable=False, default="queued", index=True)
    total_rows = db.Column(db.Integer, nullable=False)
    processed_rows = db.Column(db.Integer, nullable=False, default=0)
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    active_attempt = db.Column(db.String(36))
    lease_until = db.Column(db.DateTime)
    summary = db.Column(db.JSON)
    failure_code = db.Column(db.String(48))
    created_at = db.Column(db.DateTime, nullable=False, default=now, index=True)
    completed_at = db.Column(db.DateTime)
    __table_args__ = (UniqueConstraint("workspace_id", "owner", "idempotency_key"),)


class Attempt(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=uid)
    job_id = db.Column(db.ForeignKey("job.id"), nullable=False, index=True)
    number = db.Column(db.Integer, nullable=False)
    state = db.Column(db.String(16), nullable=False, default="running")
    started_at = db.Column(db.DateTime, nullable=False, default=now)
    finished_at = db.Column(db.DateTime)
    __table_args__ = (UniqueConstraint("job_id", "number"),)


class Finding(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.ForeignKey("job.id"), nullable=False, index=True)
    attempt_id = db.Column(db.ForeignKey("attempt.id"), nullable=False, index=True)
    row_number = db.Column(db.Integer, nullable=False)
    rule_id = db.Column(db.String(80), nullable=False)
    outcome = db.Column(db.String(20), nullable=False)
    severity = db.Column(db.String(12), nullable=False)
    weight = db.Column(db.Integer, nullable=False)
    message = db.Column(db.String(200), nullable=False)
    __table_args__ = (UniqueConstraint("attempt_id", "row_number", "rule_id"),)


class Artifact(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=uid)
    job_id = db.Column(db.ForeignKey("job.id"), nullable=False, index=True)
    attempt_id = db.Column(db.ForeignKey("attempt.id"))
    kind = db.Column(db.String(24), nullable=False)
    key = db.Column(db.String(400), nullable=False, unique=True)


class AuditEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    workspace_id = db.Column(db.String(36), nullable=False, index=True)
    actor = db.Column(db.String(600), nullable=False)
    action = db.Column(db.String(40), nullable=False)
    resource = db.Column(db.String(80), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now)


class Outbox(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=uid)
    job_id = db.Column(db.ForeignKey("job.id"), nullable=False, index=True)
    available_at = db.Column(db.DateTime, nullable=False, default=now)
    sent_at = db.Column(db.DateTime)
    dispatch_attempts = db.Column(db.Integer, nullable=False, default=0)


def audit(workspace_id, actor, action, resource):
    db.session.add(
        AuditEvent(workspace_id=workspace_id, actor=actor, action=action, resource=resource)
    )
