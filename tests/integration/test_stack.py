"""Run against the actual Compose services, never the unit-test doubles."""

import json
import os
import platform
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://localhost:8000"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_STACK_TESTS") != "1", reason="Compose stack required"),
]


def config():
    return dict(
        line.split("=", 1)
        for line in (ROOT / ".env").read_text().splitlines()
        if line and not line.startswith("#")
    )


def token(username="analyst"):
    env = config()
    result = requests.post(
        env["OIDC_ISSUER"] + "/protocol/openid-connect/token",
        data={
            "client_id": env["OIDC_CLIENT_ID"],
            "client_secret": env["OIDC_CLIENT_SECRET"],
            "grant_type": "password",
            "username": username,
            "password": env["DEMO_PASSWORD"],
        },
        timeout=15,
    )
    assert result.status_code == 200, f"Identity provider returned {result.status_code}"
    return {"Authorization": "Bearer " + result.json()["access_token"]}


def compose(*args):
    result = subprocess.run(
        ["docker", "compose", *args], cwd=ROOT, capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr[-800:]
    return result.stdout


def wait_for(fn, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(0.3)
    raise AssertionError("Timed out waiting for expected state")


def upload(headers, content=None, key=None):
    versions = requests.get(BASE + "/api/v2/rule-sets", headers=headers, timeout=15).json()["items"]
    version = next(v for v in versions if v["industry"] == "general" and not v["retired"])
    headers = dict(headers)
    if key:
        headers["Idempotency-Key"] = key
    response = requests.post(
        BASE + "/api/v2/jobs",
        headers=headers,
        data={"rule_set_id": version["id"]},
        files={"file": ("example.csv", content or (ROOT / "examples/general.csv").read_bytes())},
        timeout=30,
    )
    assert response.status_code == 202, response.text[:200]
    return response.json()


def job(headers, job_id):
    response = requests.get(BASE + f"/api/v2/jobs/{job_id}", headers=headers, timeout=15)
    assert response.status_code == 200
    return response.json()


def completed(headers, job_id):
    result = job(headers, job_id)
    assert result["state"] != "failed", result["failure_code"]
    return result if result["state"] == "succeeded" else None


def test_concurrent_jobs_real_storage_and_permissions():
    started = time.monotonic()
    headers = token()
    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = list(pool.map(lambda _: upload(headers), range(2)))
    assert runs[0]["id"] != runs[1]["id"]
    results = [wait_for(lambda r=r: completed(headers, r["id"])) for r in runs]
    output = ROOT / "test-results"
    output.mkdir(exist_ok=True)
    (output / "measurements.json").write_text(
        json.dumps(
            {
                "scenario": "two simultaneous two-row synthetic uploads",
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "host_cpu_count": os.cpu_count(),
                "platform": platform.platform(),
                "note": "End-to-end wall time including polling, not a throughput benchmark",
            },
            indent=2,
        )
    )
    urls = {a["url"] for run in results for a in run["artifacts"]}
    assert len(urls) == 6
    reviewer, outsider = token("reviewer"), token("outsider")
    for result in results:
        assert result["summary"]["rows"] == 2
        assert sum(result["summary"]["outcomes"].values()) == 10
        for artifact in result["artifacts"]:
            response = requests.get(BASE + artifact["url"], headers=headers, timeout=15)
            assert response.status_code == 200
            assert (
                requests.get(BASE + artifact["url"], headers=reviewer, timeout=15).status_code
                == 404
            )
            assert (
                requests.get(BASE + artifact["url"], headers=outsider, timeout=15).status_code
                == 404
            )
        path = BASE + f"/api/v2/jobs/{result['id']}"
        assert requests.get(path, headers=reviewer, timeout=15).status_code == 200
        assert requests.get(path, headers=outsider, timeout=15).status_code == 404
        assert requests.delete(path, headers=outsider, timeout=15).status_code == 404
        assert requests.post(path + "/retry", headers=outsider, timeout=15).status_code == 404


def test_concurrent_idempotency_and_duplicate_task():
    headers = token()
    key = "integration-" + str(time.time_ns())
    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = list(pool.map(lambda _: upload(headers, key=key), range(2)))
    assert runs[0]["id"] == runs[1]["id"]
    job_id = runs[0]["id"]
    result = wait_for(lambda: completed(headers, job_id))
    compose(
        "exec",
        "-T",
        "worker",
        "python",
        "-c",
        f"from app.worker import celery; celery.send_task('privacy.process',args=['{job_id}'])",
    )
    time.sleep(2)
    assert job(headers, job_id)["attempt_count"] == result["attempt_count"] == 1


def test_queue_outage_is_recoverable():
    headers = token()
    compose("stop", "redis")
    try:
        result = upload(headers)
        time.sleep(4)
        assert job(headers, result["id"])["state"] == "queued"
    finally:
        compose("start", "redis")
    assert wait_for(lambda: completed(headers, result["id"]), timeout=120)


def test_worker_kill_recovers_without_duplicate_findings():
    headers = token()
    lines = (ROOT / "examples/general.csv").read_text().splitlines()
    content = (lines[0] + "\n" + (lines[1] + "\n") * 40000).encode()
    compose("stop", "worker")
    result = upload(headers, content=content)
    job_id = result["id"]
    compose("start", "worker")
    wait_for(lambda: job(headers, job_id)["state"] == "running")
    compose("kill", "-s", "SIGKILL", "worker")
    compose("start", "worker")
    done = wait_for(lambda: completed(headers, job_id), timeout=240)
    assert done["attempt_count"] >= 2
    assert done["summary"]["rows"] == 40000
    assert sum(done["summary"]["outcomes"].values()) == 200000
    findings = requests.get(
        BASE + f"/api/v2/jobs/{job_id}/findings?limit=1", headers=headers, timeout=15
    ).json()
    assert findings["total"] == 200000
    assert any(attempt["state"] == "abandoned" for attempt in done["attempts"])


def test_purge_removes_objects_and_findings():
    headers = token()
    job_id = upload(headers)["id"]
    done = wait_for(lambda: completed(headers, job_id))
    response = requests.delete(BASE + f"/api/v2/jobs/{job_id}", headers=headers, timeout=15)
    assert response.status_code == 202
    wait_for(lambda: job(headers, job_id)["state"] == "purged")
    for artifact in done["artifacts"]:
        assert requests.get(BASE + artifact["url"], headers=headers, timeout=15).status_code == 409


def test_postgres_backup_restore_and_immutable_rule_version():
    # Restore into a separate database, never over the running application.
    result = compose(
        "exec",
        "-T",
        "web",
        "python",
        "-c",
        (
            "from app import create_app; from app.models import db,RuleSet; "
            "a=create_app(); "
            "ctx=a.app_context(); ctx.push(); "
            "r=db.session.scalar(db.select(RuleSet)); print(r.id)"
        ),
    )
    assert result.strip()
    verify_immutability = """
from app import create_app
from app.models import db
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
with create_app().app_context():
    try:
        db.session.execute(text("UPDATE rule_set SET version='forbidden'"))
        db.session.commit()
    except DBAPIError:
        db.session.rollback()
        print("blocked")
    else:
        raise AssertionError("Immutable rule trigger missing")
"""
    assert "blocked" in compose("exec", "-T", "web", "python", "-c", verify_immutability)
    backup = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "postgres",
            "pg_dump",
            "-U",
            "compliance",
            "-Fc",
            "compliance",
        ],
        cwd=ROOT,
        capture_output=True,
        timeout=90,
    )
    assert backup.returncode == 0
    compose("exec", "-T", "postgres", "createdb", "-U", "compliance", "recovery_check")
    try:
        restore = subprocess.run(
            [
                "docker",
                "compose",
                "exec",
                "-T",
                "postgres",
                "pg_restore",
                "-U",
                "compliance",
                "--exit-on-error",
                "-d",
                "recovery_check",
            ],
            cwd=ROOT,
            input=backup.stdout,
            capture_output=True,
            timeout=90,
        )
        assert restore.returncode == 0
        count = compose(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "compliance",
            "-d",
            "recovery_check",
            "-tAc",
            "SELECT count(*) FROM rule_set",
        )
        assert int(count.strip()) >= 4
    finally:
        compose("exec", "-T", "postgres", "dropdb", "-U", "compliance", "recovery_check")
