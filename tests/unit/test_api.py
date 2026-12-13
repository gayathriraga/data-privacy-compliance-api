import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func

from app.auth import principal_id
from app.jobs import process, purge_pending
from app.models import Artifact, AuditEvent, Finding, Job, RuleSet, db
from tests.conftest import ISSUER, ROOT


def upload(client, headers, industry="general", content=None, key=None):
    auth = dict(headers)
    if key:
        auth["Idempotency-Key"] = key
    content = content if content is not None else (ROOT / f"examples/{industry}.csv").read_bytes()
    return client.post(
        "/api/v2/jobs",
        headers=auth,
        data={
            "rule_set_id": industry,
            "industry": industry,
            "file": (io.BytesIO(content), "not-a-path.csv"),
        },
    )


@pytest.mark.parametrize(
    "industry,rules", [("general", 5), ("finance", 6), ("healthcare", 3), ("retail", 3)]
)
def test_complete_flow(application, client, headers, industry, rules):
    response = upload(client, headers(), industry)
    assert response.status_code == 202, response.json
    job_id = response.json["id"]
    assert client.get(response.headers["Location"], headers=headers()).status_code == 200
    assert client.get(f"/api/v2/jobs/{job_id}/findings", headers=headers()).status_code == 409
    with application.app_context():
        process(job_id)
    job = client.get(f"/api/v2/jobs/{job_id}", headers=headers()).json
    assert job["state"] == "succeeded", job
    assert job["summary"]["rows"] == 2
    assert sum(job["summary"]["outcomes"].values()) == 2 * rules
    assert sum(job["summary"]["risk_buckets"].values()) == 2
    assert len(job["artifacts"]) == 3
    findings = client.get(
        f"/api/v2/jobs/{job_id}/findings?outcome=fail&limit=1", headers=headers()
    ).json
    assert findings["total"] > 0 and len(findings["items"]) == 1
    for artifact in job["artifacts"]:
        response = client.get(artifact["url"], headers=headers())
        assert response.status_code == 200
        assert response.headers["Content-Disposition"].startswith("attachment")
        if artifact["kind"] != "input":
            assert b"example.invalid" not in response.data
            assert b"re.Match" not in response.data
    with application.app_context():
        assert db.session.scalar(db.select(func.count()).select_from(AuditEvent)) >= 5


def test_idempotency_and_isolation(application, client, headers):
    first = upload(client, headers(), key="same").json
    again = upload(client, headers(), key="same").json
    second = upload(client, headers()).json
    assert first["id"] == again["id"] != second["id"]
    modified = (ROOT / "examples/general.csv").read_bytes().replace(b"analyst@", b"changed@")
    assert upload(client, headers(), content=modified, key="same").status_code == 409
    with application.app_context():
        process(first["id"])
        process(first["id"])
        process(second["id"])
        assert db.session.get(Job, first["id"]).attempt_count == 1
        keys = db.session.scalars(db.select(Artifact.key)).all()
        assert len(set(keys)) == 6


def test_authorization_matrix(application, client, headers):
    assert client.get("/api/v2/jobs").status_code == 401
    job = upload(client, headers()).json
    job_id = job["id"]
    with application.app_context():
        process(job_id)
        artifact = db.session.scalar(db.select(Artifact).filter_by(job_id=job_id))
        path = f"/api/v2/jobs/{job_id}/artifacts/{artifact.id}"
    for subject in ["outsider", "other-analyst"]:
        assert client.get(f"/api/v2/jobs/{job_id}", headers=headers(subject)).status_code == 404
        assert client.get(path, headers=headers(subject)).status_code == 404
        assert client.get("/api/v2/jobs", headers=headers(subject)).json["total"] == 0
    for subject in ["reviewer", "admin"]:
        assert client.get(f"/api/v2/jobs/{job_id}", headers=headers(subject)).status_code == 200
        assert client.get(path, headers=headers(subject)).status_code == 404
    assert upload(client, headers("reviewer")).status_code == 403
    assert client.delete(f"/api/v2/jobs/{job_id}", headers=headers("reviewer")).status_code == 403
    assert (
        client.post(f"/api/v2/jobs/{job_id}/retry", headers=headers("outsider")).status_code == 404
    )
    assert client.delete(f"/api/v2/jobs/{job_id}", headers=headers("outsider")).status_code == 404


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "wrong"},
        {"iss": "https://wrong.invalid"},
        {"exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
    ],
)
def test_token_validation(client, headers, changes):
    assert client.get("/api/v2/jobs", headers=headers(**changes)).status_code == 401


def test_session_csrf_and_workspace_selection(application, client):
    with client.session_transaction() as session:
        session["principal"] = principal_id(ISSUER, "analyst")
    assert client.get("/").status_code == 200
    assert client.post("/api/v2/jobs").status_code == 400
    assert client.post("/workspace", data={"workspace": "two"}).status_code == 400


def test_membership_changes_revoke_existing_tokens(client, headers):
    analyst_token = headers()
    assert client.get("/api/v2/jobs", headers=analyst_token).status_code == 200
    assert (
        client.put(
            "/api/v2/memberships", json={"subject": "analyst", "role": []}, headers=headers("admin")
        ).status_code
        == 400
    )
    assert (
        client.put(
            "/api/v2/memberships",
            json={"subject": "admin", "role": "removed"},
            headers=headers("admin"),
        ).status_code
        == 409
    )
    assert (
        client.put(
            "/api/v2/memberships",
            json={"subject": "analyst", "role": "removed"},
            headers=headers("admin"),
        ).status_code
        == 200
    )
    assert client.get("/api/v2/jobs", headers=analyst_token).status_code == 403


def test_invalid_bearer_does_not_fall_back_to_browser_session(client):
    with client.session_transaction() as session:
        session["principal"] = principal_id(ISSUER, "analyst")
    assert (
        client.get("/api/v2/jobs", headers={"Authorization": "Bearer not-a-token"}).status_code
        == 401
    )


def test_safe_csv_validation(client, headers):
    for content in [b"", b"email,email\na,b", b"email\nuser", b"\xff\xfe\x00"]:
        assert upload(client, headers(), content=content).status_code == 400
    assert client.get("/api/v2/jobs?page=bad", headers=headers()).status_code == 400
    assert client.get("/api/v2/jobs?limit=1000", headers=headers()).status_code == 400


def test_upload_limits(application, client, headers):
    application.config["MAX_ROWS"] = 1
    assert upload(client, headers()).status_code == 400
    application.config["MAX_ROWS"] = 100000
    application.config["MAX_CONTENT_LENGTH"] = 100
    assert upload(client, headers()).status_code == 413


def test_workspace_rule_visibility(client, headers):
    definition = json.loads((ROOT / "rule_sets/general.json").read_text())
    definition["version"] = "private-version"
    response = client.post("/api/v2/rule-sets", json=definition, headers=headers("admin"))
    version = response.json["id"]
    other = client.get("/api/v2/rule-sets", headers=headers("outsider")).json
    assert version not in {item["id"] for item in other["items"]}
    response = client.post(
        "/api/v2/jobs",
        headers=headers("outsider"),
        data={
            "rule_set_id": version,
            "file": (io.BytesIO((ROOT / "examples/general.csv").read_bytes()), "general.csv"),
        },
    )
    assert response.status_code == 400


def test_rule_publication_immutability_and_retirement(application, client, headers):
    definition = json.loads((ROOT / "rule_sets/general.json").read_text())
    definition["version"] = "2.1"
    assert client.post("/api/v2/rule-sets", json=definition, headers=headers()).status_code == 403
    response = client.post("/api/v2/rule-sets", json=definition, headers=headers("admin"))
    assert response.status_code == 201
    version_id = response.json["id"]
    assert (
        client.post("/api/v2/rule-sets", json=definition, headers=headers("admin")).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v2/rule-sets/{version_id}", json={"definition": {}}, headers=headers("admin")
        ).status_code
        == 400
    )
    assert (
        client.patch(
            f"/api/v2/rule-sets/{version_id}", json={"retired": True}, headers=headers("admin")
        ).status_code
        == 200
    )
    with application.app_context():
        version = db.session.get(RuleSet, version_id)
        version.version = "rewritten"
        with pytest.raises(ValueError):
            db.session.commit()
        db.session.rollback()


def test_purge_removes_data_and_hides_results(application, client, headers):
    job_id = upload(client, headers()).json["id"]
    with application.app_context():
        process(job_id)
    response = client.delete(f"/api/v2/jobs/{job_id}", headers=headers())
    assert response.status_code == 202
    assert client.get(f"/api/v2/jobs/{job_id}/findings", headers=headers()).status_code == 409
    with application.app_context():
        purge_pending()
        assert db.session.get(Job, job_id).state == "purged"
        assert db.session.scalar(db.select(func.count()).select_from(Finding)) == 0
        assert db.session.scalar(db.select(func.count()).select_from(Artifact)) == 0
        objects = application.extensions["objects"].client.list_objects_v2(
            Bucket="test-compliance", Prefix=f"jobs/{job_id}/"
        )
        assert not objects.get("Contents")
