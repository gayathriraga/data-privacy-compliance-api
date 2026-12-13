"""Isolated uploads, fenced processing attempts, transactional outbox and cleanup."""

import csv
import hashlib
import io
import json
import logging
import re
import tempfile
from collections import Counter
from datetime import timedelta

from botocore.exceptions import BotoCoreError, ClientError
from flask import abort, current_app
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models import Artifact, Attempt, Finding, Job, Outbox, audit, db, now, uid
from app.rules import FIELDS, evaluate, validate_definition
from app.storage import store


def csv_rows(content, definition):
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV must be UTF-8 encoded") from exc
    if "\x00" in text:
        raise ValueError("CSV contains invalid characters")
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    headers = reader.fieldnames
    if (
        not headers
        or len(headers) > 100
        or len(set(headers)) != len(headers)
        or any(not FIELDS.fullmatch(h or "") for h in headers)
    ):
        raise ValueError("Use unique lowercase column names (maximum 100 columns)")
    required = {f for rule in definition["rules"] for f in rule["fields"]}
    if not required <= set(headers):
        raise ValueError("CSV is missing fields required by the selected rule set")
    for number, row in enumerate(reader, start=1):
        if number > current_app.config["MAX_ROWS"]:
            raise ValueError("CSV exceeds the configured row limit")
        if None in row or any(value is None for value in row.values()):
            raise ValueError("CSV row length does not match header")
        yield number, row


def same_submission(job, checksum, rule_id):
    if job.checksum != checksum or job.rule_set_id != rule_id:
        abort(409, "Idempotency key already used for different content or rules")
    return job


def submit(content, rule, membership, principal, idempotency_key):
    digest = validate_definition(rule.definition)
    if digest != rule.digest:
        raise ValueError("Rule definition integrity check failed")
    count = sum(1 for _ in csv_rows(content, rule.definition))
    if not count:
        raise ValueError("CSV must contain at least one data row")
    checksum = hashlib.sha256(content).hexdigest()
    if idempotency_key and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", idempotency_key):
        raise ValueError("Invalid Idempotency-Key")
    existing = None
    if idempotency_key:
        existing = db.session.scalar(
            db.select(Job).filter_by(
                workspace_id=membership.workspace_id,
                owner=principal,
                idempotency_key=idempotency_key,
            )
        )
    if existing:
        return same_submission(existing, checksum, rule.id)
    job_id = uid()
    key = f"jobs/{job_id}/input.csv"
    job = Job(
        id=job_id,
        workspace_id=membership.workspace_id,
        owner=principal,
        rule_set_id=rule.id,
        checksum=checksum,
        input_bytes=len(content),
        input_key=key,
        idempotency_key=idempotency_key,
        total_rows=count,
        application_version=current_app.config["APPLICATION_VERSION"],
    )
    store().put(key, content)
    try:
        db.session.add(job)
        db.session.flush()
        db.session.add(Artifact(job_id=job_id, kind="input", key=key))
        db.session.add(Outbox(job_id=job_id))
        audit(membership.workspace_id, principal, "job.submitted", job_id)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        store().delete_prefix(f"jobs/{job_id}/")
        if not idempotency_key:
            raise
        existing = db.session.scalar(
            db.select(Job).filter_by(
                workspace_id=membership.workspace_id,
                owner=principal,
                idempotency_key=idempotency_key,
            )
        )
        if existing is None:
            raise
        return same_submission(existing, checksum, rule.id)
    except Exception:
        db.session.rollback()
        # A storage cleanup failure is recovered by the orphan sweep.
        store().delete_prefix(f"jobs/{job_id}/")
        raise
    return job


class LeaseLost(Exception):
    pass


def claim(job_id):
    attempt_id = uid()
    result = db.session.execute(
        update(Job)
        .where(
            Job.id == job_id,
            Job.state == "queued",
            Job.attempt_count < current_app.config["MAX_ATTEMPTS"],
        )
        .values(
            state="running",
            active_attempt=attempt_id,
            attempt_count=Job.attempt_count + 1,
            lease_until=now() + timedelta(seconds=current_app.config["LEASE_SECONDS"]),
            processed_rows=0,
            summary=None,
            failure_code=None,
        )
    )
    if not result.rowcount:
        db.session.rollback()
        return None
    job = db.session.get(Job, job_id, populate_existing=True)
    db.session.add(Attempt(id=attempt_id, job_id=job.id, number=job.attempt_count))
    db.session.commit()
    return attempt_id


def heartbeat(job_id, attempt_id, progress):
    result = db.session.execute(
        update(Job)
        .where(Job.id == job_id, Job.state == "running", Job.active_attempt == attempt_id)
        .values(
            processed_rows=progress,
            lease_until=now() + timedelta(seconds=current_app.config["LEASE_SECONDS"]),
        )
    )
    if not result.rowcount:
        db.session.rollback()
        raise LeaseLost()


def record_chunk(job_id, attempt_id, records, progress):
    # Lock/fence the parent before inserting findings, including against concurrent purge.
    heartbeat(job_id, attempt_id, progress)
    db.session.execute(db.insert(Finding), records)
    db.session.commit()


def write_csv(target, headers, rows):
    writer = csv.writer(target)
    writer.writerow(headers)
    for row in rows:
        # Also protects future text fields added to exports; no raw CSV values are exported.
        writer.writerow(
            [
                "'" + v
                if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@", "\t", "\r"))
                else v
                for v in row
            ]
        )


def csv_bytes(headers, rows):
    buffer = io.StringIO(newline="")
    write_csv(buffer, headers, rows)
    return buffer.getvalue().encode("utf-8")


def export_findings(job_id, attempt_id, processed, key):
    fields = ["row_number", "rule_id", "outcome", "severity", "weight", "message"]

    def records():
        last_id = 0
        while True:
            heartbeat(job_id, attempt_id, processed)
            db.session.commit()
            batch = db.session.execute(
                db.select(Finding.id, *[getattr(Finding, field) for field in fields])
                .where(Finding.attempt_id == attempt_id, Finding.id > last_id)
                .order_by(Finding.id)
                .limit(2000)
            ).all()
            if not batch:
                break
            for row in batch:
                yield list(row)[1:]
            last_id = batch[-1][0]

    # Findings can greatly outnumber uploaded rows. Do not build the export in RAM.
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", newline="") as file:
        write_csv(file, fields, records())
        file.flush()
        file.seek(0)
        store().put(key, file.buffer)


def process(job_id):
    started = now()
    attempt_id = claim(job_id)
    if not attempt_id:
        return
    try:
        job = db.session.get(Job, job_id)
        definition = job.rule_set.definition
        if validate_definition(definition) != job.rule_set.digest:
            raise ValueError("Rule integrity failure")
        content = store().get(job.input_key)
        if hashlib.sha256(content).hexdigest() != job.checksum:
            raise ValueError("Input integrity failure")
        counts, risk_buckets, by_rule = Counter(), Counter(), Counter()
        scores, records = [], []
        processed = 0
        for row_number, row in csv_rows(content, definition):
            risk = errors = applicable = 0
            for finding in evaluate(definition, row, job.evaluation_at):
                counts[finding.outcome] += 1
                by_rule[finding.rule_id + ":" + finding.outcome] += 1
                risk += finding.weight
                errors += finding.outcome == "error"
                applicable += finding.outcome != "not_applicable"
                records.append(
                    {
                        "job_id": job_id,
                        "attempt_id": attempt_id,
                        "row_number": row_number,
                        **finding.as_dict(),
                    }
                )
            scores.append([row_number, risk, errors, applicable])
            risk_buckets["zero" if risk == 0 else "1-9" if risk < 10 else "10+"] += 1
            processed = row_number
            if len(records) >= 2000:
                record_chunk(job_id, attempt_id, records, processed)
                records = []
        if records:
            record_chunk(job_id, attempt_id, records, processed)
        prefix = f"jobs/{job_id}/attempts/{attempt_id}/"
        score_key = prefix + "scores.csv"
        store().put(
            score_key,
            csv_bytes(["row_number", "risk_score", "error_count", "applicable_rules"], scores),
        )
        finding_key = prefix + "findings.csv"
        export_findings(job_id, attempt_id, processed, finding_key)
        heartbeat(job_id, attempt_id, processed)
        db.session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(
                state="succeeded",
                completed_at=now(),
                lease_until=None,
                summary={
                    "outcomes": dict(counts),
                    "risk_buckets": dict(risk_buckets),
                    "by_rule": dict(by_rule),
                    "rows": processed,
                    "evaluation_incomplete": bool(counts["error"]),
                },
            )
        )
        db.session.execute(
            update(Attempt)
            .where(Attempt.id == attempt_id)
            .values(state="succeeded", finished_at=now())
        )
        db.session.add_all(
            [
                Artifact(job_id=job_id, attempt_id=attempt_id, kind="scores", key=score_key),
                Artifact(job_id=job_id, attempt_id=attempt_id, kind="findings", key=finding_key),
            ]
        )
        audit(job.workspace_id, "worker", "job.completed", job_id)
        db.session.commit()
        logging.getLogger(__name__).info(
            json.dumps(
                {
                    "event": "job_completed",
                    "job_id": job_id,
                    "attempt_id": attempt_id,
                    "rows": processed,
                    "duration_seconds": (now() - started).total_seconds(),
                }
            )
        )
    except LeaseLost:
        db.session.rollback()
    except Exception as error:
        db.session.rollback()
        retryable = isinstance(error, (BotoCoreError, ClientError, OperationalError, OSError))
        fail_attempt(job_id, attempt_id, retryable)


def fail_attempt(job_id, attempt_id, retryable):
    job = db.session.scalar(db.select(Job).where(Job.id == job_id).with_for_update())
    if not job or job.state != "running" or job.active_attempt != attempt_id:
        db.session.rollback()
        return
    can_retry = retryable and job.attempt_count < current_app.config["MAX_ATTEMPTS"]
    job.state = "queued" if can_retry else "failed"
    job.failure_code = "dependency_unavailable" if retryable else "processing_error"
    job.lease_until = None
    job.summary = None
    db.session.execute(
        update(Attempt).where(Attempt.id == attempt_id).values(state="failed", finished_at=now())
    )
    if can_retry:
        db.session.add(
            Outbox(job_id=job_id, available_at=now() + timedelta(seconds=2**job.attempt_count))
        )
    else:
        job.completed_at = now()
    audit(job.workspace_id, "worker", "job.attempt_failed", job_id)
    db.session.commit()


def dispatch_once(celery):
    # Publication can repeat after a dispatcher crash; claiming jobs is idempotent.
    pending = db.session.scalars(
        db.select(Outbox)
        .where(Outbox.sent_at.is_(None), Outbox.available_at <= now())
        .order_by(Outbox.available_at)
        .limit(20)
        .with_for_update(skip_locked=True)
    ).all()
    for item in pending:
        job = db.session.get(Job, item.job_id)
        if job.state != "queued":
            item.sent_at = now()
            continue
        item.dispatch_attempts += 1
        try:
            celery.send_task("privacy.process", args=[job.id], retry=False, ignore_result=True)
            item.sent_at = now()
        except Exception:
            item.available_at = now() + timedelta(
                seconds=min(60, 2 ** min(item.dispatch_attempts, 6))
            )
    db.session.commit()
    return len(pending)


def recover_stale():
    stale = db.session.scalars(
        db.select(Job)
        .where(Job.state == "running", Job.lease_until < now())
        .with_for_update(skip_locked=True)
    ).all()
    for job in stale:
        attempt = db.session.get(Attempt, job.active_attempt)
        if attempt:
            attempt.state = "abandoned"
            attempt.finished_at = now()
        job.state = "queued" if job.attempt_count < current_app.config["MAX_ATTEMPTS"] else "failed"
        job.failure_code = "worker_lease_expired"
        job.lease_until = None
        job.summary = None
        if job.state == "queued":
            db.session.add(Outbox(job_id=job.id))
        else:
            job.completed_at = now()
    db.session.commit()
    return len(stale)


def request_purge(job, actor):
    job.state = "purging"
    job.summary = None
    audit(job.workspace_id, actor, "job.purge_requested", job.id)
    db.session.commit()


def purge_pending():
    jobs = db.session.scalars(db.select(Job).where(Job.state == "purging").limit(200)).all()
    for job in jobs:
        try:
            store().delete_prefix(f"jobs/{job.id}/")
        except (BotoCoreError, ClientError, OSError):
            continue
        db.session.execute(delete(Finding).where(Finding.job_id == job.id))
        db.session.execute(delete(Artifact).where(Artifact.job_id == job.id))
        db.session.execute(update(Outbox).where(Outbox.job_id == job.id).values(sent_at=now()))
        job.state = "purged"
        job.summary = None
        db.session.commit()
    return len(jobs)


def cleanup_objects():
    """Clean crash-orphaned uploads and fenced attempts, with an hour's safety margin."""
    cutoff = now() - timedelta(hours=1)
    client, bucket = store().client, store().bucket
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="jobs/"):
        for item in page.get("Contents", []):
            if item["LastModified"].replace(tzinfo=None) > cutoff:
                continue
            parts = item["Key"].split("/")
            if len(parts) < 3:
                continue
            job = db.session.get(Job, parts[1], populate_existing=True)
            abandoned = (
                len(parts) > 4
                and parts[2] == "attempts"
                and parts[3] != (job.active_attempt if job else None)
            )
            if not job or job.state in {"purged", "purging"} or abandoned:
                client.delete_object(Bucket=bucket, Key=item["Key"])
    expired = db.session.scalars(
        db.select(Job).where(
            Job.state.in_(["succeeded", "failed"]),
            Job.created_at < now() - timedelta(days=current_app.config["RETENTION_DAYS"]),
        )
    ).all()
    for job in expired:
        request_purge(job, "retention")
    obsolete = db.session.scalars(
        db.select(Attempt).where(
            Attempt.state.in_(["failed", "abandoned"]), Attempt.finished_at < cutoff
        )
    ).all()
    for attempt in obsolete:
        db.session.execute(delete(Finding).where(Finding.attempt_id == attempt.id))
    db.session.commit()
