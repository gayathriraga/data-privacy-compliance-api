from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import func

from app.jobs import claim, csv_bytes, dispatch_once, heartbeat, process, recover_stale
from app.models import Attempt, Finding, Job, Outbox, db, now
from tests.unit.test_api import upload


def test_expired_worker_is_fenced(application, client, headers):
    job_id = upload(client, headers()).json["id"]
    with application.app_context():
        original = claim(job_id)
        assert claim(job_id) is None
        job = db.session.get(Job, job_id)
        job.lease_until = now() - timedelta(seconds=1)
        db.session.commit()
        assert recover_stale() == 1
        process(job_id)
        assert db.session.get(Job, job_id).state == "succeeded"
        assert db.session.get(Attempt, original).state == "abandoned"
        assert db.session.get(Job, job_id).attempt_count == 2
        assert db.session.scalar(db.select(func.count()).select_from(Finding)) == 10
        try:
            heartbeat(job_id, original, 100)
        except Exception as error:
            assert type(error).__name__ == "LeaseLost"
        else:
            raise AssertionError("Stale worker was not fenced")


def test_broker_outage_does_not_lose_outbox(application, client, headers):
    job_id = upload(client, headers()).json["id"]

    def unavailable(*args, **kwargs):
        raise ConnectionError("broker unavailable")

    with application.app_context():
        dispatch_once(SimpleNamespace(send_task=unavailable))
        item = db.session.scalar(db.select(Outbox).where(Outbox.job_id == job_id))
        assert item.sent_at is None and item.dispatch_attempts == 1
        item.available_at = now() - timedelta(seconds=1)
        db.session.commit()
        delivered = []
        dispatch_once(SimpleNamespace(send_task=lambda *a, **kw: delivered.append(kw["args"])))
        assert delivered == [[job_id]]
        assert db.session.get(Outbox, item.id).sent_at is not None


def test_csv_export_formula_protection():
    exported = csv_bytes(["value"], [["=IMPORTXML('url')"], [" @SUM(A1)"], ["safe"]])
    assert b"'=IMPORTXML" in exported and b"' @SUM" in exported


def test_failed_attempt_limit_is_enforced(application, client, headers):
    from app.jobs import fail_attempt

    job_id = upload(client, headers()).json["id"]
    with application.app_context():
        for _ in range(application.config["MAX_ATTEMPTS"]):
            attempt = claim(job_id)
            assert attempt
            fail_attempt(job_id, attempt, retryable=True)
        assert db.session.get(Job, job_id).state == "failed"
        assert claim(job_id) is None
    assert client.post(f"/api/v2/jobs/{job_id}/retry", headers=headers()).status_code == 409
