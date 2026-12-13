import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import boto3
import fakeredis
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from moto import mock_aws
from sqlalchemy import event

from app import create_app
from app.auth import principal_id
from app.models import Membership, RuleSet, Workspace, db
from app.rules import validate_definition

ROOT = Path(__file__).resolve().parents[1]
ISSUER = "https://identity.example.invalid/realms/compliance"


@pytest.fixture
def application(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with mock_aws():
        boto3.client(
            "s3", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test"
        ).create_bucket(Bucket="test-compliance")
        app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "unit-test-secret-" * 4,
                "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
                "SQLALCHEMY_ENGINE_OPTIONS": {},
                "SESSION_REDIS": fakeredis.FakeRedis(),
                "SESSION_COOKIE_SECURE": False,
                "S3_ENDPOINT": "https://s3.amazonaws.com",
                "S3_BUCKET": "test-compliance",
                "S3_ACCESS_KEY": "test",
                "S3_SECRET_KEY": "test",
                "S3_REGION": "us-east-1",
                "OIDC_ISSUER": ISSUER,
            }
        )
        app.extensions["test_key"] = key
        app.extensions["jwk_client"] = SimpleNamespace(
            get_signing_key_from_jwt=lambda token: SimpleNamespace(key=key.public_key())
        )
        with app.app_context():

            @event.listens_for(db.engine, "connect")
            def foreign_keys(connection, record):
                connection.execute("PRAGMA foreign_keys=ON")

            db.create_all()
            for name in ["one", "two"]:
                db.session.add(Workspace(id=name, name=name))
            db.session.commit()
            for subject, role, ws in [
                ("analyst", "analyst", "one"),
                ("other-analyst", "analyst", "one"),
                ("reviewer", "reviewer", "one"),
                ("admin", "admin", "one"),
                ("outsider", "analyst", "two"),
            ]:
                db.session.add(
                    Membership(workspace_id=ws, principal=principal_id(ISSUER, subject), role=role)
                )
            for file in sorted((ROOT / "rule_sets").glob("*.json")):
                definition = json.loads(file.read_text())
                db.session.add(
                    RuleSet(
                        id=definition["industry"],
                        industry=definition["industry"],
                        version=definition["version"],
                        definition=definition,
                        digest=validate_definition(definition),
                    )
                )
            db.session.commit()
        yield app
        with app.app_context():
            db.session.remove()
            db.engine.dispose()


@pytest.fixture
def client(application):
    return application.test_client()


@pytest.fixture
def headers(application):
    def make(subject="analyst", **changes):
        claims = {
            "iss": ISSUER,
            "sub": subject,
            "aud": "compliance-api",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }
        claims.update(changes)
        token = jwt.encode(claims, application.extensions["test_key"], algorithm="RS256")
        return {"Authorization": "Bearer " + token}

    return make
