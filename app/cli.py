import json
import time
from pathlib import Path

import click
from flask import current_app

from app.auth import principal_id
from app.models import Membership, RuleSet, Workspace, audit, db
from app.rules import validate_definition


def register(app):
    @app.cli.command("seed-rules")
    def seed_rules():
        """Publish bundled rules once; existing versions must match their digest."""
        for path in sorted(Path("rule_sets").glob("*.json")):
            definition = json.loads(path.read_text())
            digest = validate_definition(definition)
            existing = db.session.scalar(
                db.select(RuleSet).filter_by(
                    workspace_id=None,
                    industry=definition["industry"],
                    version=definition["version"],
                )
            )
            if existing:
                if existing.digest != digest:
                    raise click.ClickException("Existing rule version has different content")
                continue
            db.session.add(
                RuleSet(
                    industry=definition["industry"],
                    version=definition["version"],
                    definition=definition,
                    digest=digest,
                )
            )
        db.session.commit()
        click.echo("Rule versions are ready")

    @app.cli.command("grant")
    @click.option("--workspace", required=True)
    @click.option("--subject", required=True, help="OIDC subject ID, not email")
    @click.option("--role", type=click.Choice(["analyst", "reviewer", "admin"]), required=True)
    def grant(workspace, subject, role):
        """Operator bootstrap; later role changes can use the audited admin API."""
        ws = db.session.scalar(db.select(Workspace).filter_by(name=workspace))
        if not ws:
            ws = Workspace(name=workspace)
            db.session.add(ws)
            db.session.flush()
        principal = principal_id(current_app.config["OIDC_ISSUER"], subject)
        membership = db.session.scalar(
            db.select(Membership).filter_by(workspace_id=ws.id, principal=principal)
        )
        if membership:
            membership.role = role
        else:
            db.session.add(Membership(workspace_id=ws.id, principal=principal, role=role))
        audit(ws.id, "operator", "membership.bootstrap", principal)
        db.session.commit()
        click.echo(ws.id)

    @app.cli.command("dispatch")
    @click.option("--once", is_flag=True)
    def dispatch(once):
        """Deliver durable outbox messages, recover leases and reconcile storage."""
        from app.jobs import cleanup_objects, dispatch_once, purge_pending, recover_stale
        from app.worker import celery

        last_cleanup = 0
        while True:
            try:
                recover_stale()
                dispatch_once(celery)
                purge_pending()
                if time.monotonic() - last_cleanup > 60:
                    cleanup_objects()
                    last_cleanup = time.monotonic()
            except Exception as exc:
                db.session.rollback()
                current_app.logger.error("dispatcher_failure type=%s", type(exc).__name__)
                if once:
                    raise
            finally:
                db.session.remove()
            if once:
                break
            time.sleep(2)
