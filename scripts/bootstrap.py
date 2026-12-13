import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app
from app.storage import store

app = create_app()
with app.app_context():
    try:
        store().client.head_bucket(Bucket=store().bucket)
    except store().client.exceptions.ClientError as error:
        if error.response["Error"]["Code"] not in {"404", "NoSuchBucket"}:
            raise
        store().client.create_bucket(Bucket=store().bucket)
runner = app.test_cli_runner()
for subject, role, workspace in [
    ("00000000-0000-0000-0000-000000000001", "analyst", "demo"),
    ("00000000-0000-0000-0000-000000000002", "reviewer", "demo"),
    ("00000000-0000-0000-0000-000000000003", "admin", "demo"),
    ("00000000-0000-0000-0000-000000000004", "analyst", "other-workspace"),
]:
    result = runner.invoke(
        args=["grant", "--workspace", workspace, "--subject", subject, "--role", role]
    )
    if result.exit_code:
        raise RuntimeError("Bootstrap failed") from result.exception
print("Private bucket and demo memberships are ready")
