# Runbook

## Local prerequisites

Docker Engine with Compose v2, or Docker Desktop using Linux containers on Windows. Python 3.12+ is used only by the credential-generation script and optional host-side tests. No Docker/WSL installation is performed by the repository.

The browser and containers must agree on the identity-provider issuer. Add **`127.0.0.1 identity`** to the local hosts file (Windows: `C:/Windows/System32/drivers/etc/hosts`, Linux/macOS: `/etc/hosts`). The issuer is `http://identity:8080/realms/compliance`. This hostname is also resolvable through Compose's internal network.

From a fresh checkout:

```sh
python scripts/configure.py
docker compose up -d --build
docker compose ps
```

The generator creates ignored `.env` and `.local/realm.json` files with fresh secrets. It refuses to overwrite existing configuration. The init container migrates PostgreSQL, publishes bundled policies, creates a private bucket and provisions memberships. The identity provider may take a minute to initialize. Open **http://localhost:8000**, sign in as `analyst`, `reviewer` or `admin` using the local `DEMO_PASSWORD` in `.env`. `outsider` belongs to a different workspace for isolation tests. Never reuse these accounts for a real deployment.

Load `examples/general.csv` and run an evaluation. The other three synthetic fixtures exercise finance, healthcare and retail. Dates in fixtures are intentionally fixed; retention outcomes depend on the pinned run timestamp.

`docker compose stop` retains data. `docker compose down` removes containers, not volumes. **`docker compose down -v` destroys local database, session, identity and storage volumes**; reserve it for disposable test environments. Keep the local realm/config aligned with an existing identity volume rather than regenerating secrets underneath it.

## Test

```sh
python -m venv .venv
# Activate .venv using your shell's standard command.
python -m pip install -r requirements-dev.txt
python -m pytest tests/unit -q
python -m playwright install chromium
# Set RUN_STACK_TESTS=1 in your shell before the next command.
python -m pytest tests/integration tests/browser -q
```

Integration tests must run on a **disposable Compose environment**. They kill/restart the worker, stop/restart Redis, submit synthetic workloads, purge test jobs and restore a database backup to a separate temporary database. They do not use SQLite/moto in place of the real infrastructure. Browser tests use real OIDC login and downloads. The GitHub workflow creates and tears down its own isolated stack.

For faster crash recovery during local integration tests, set `LEASE_SECONDS=30` in `.env` before recreating the application/worker/dispatcher containers. The normal default is 120 seconds. Do not lower the lease below expected chunk and storage-operation duration without testing.

## Configuration

See [.env.example](../.env.example). The API and worker share database, object-store, issuer and application-version settings. Keep `APPLICATION_VERSION` equal to a released version or Git SHA when building a deployment. Secrets must be injected by the deployment environment, not baked into images. The public URL is used for exact login callbacks and logout redirects.

Upload limits count the full multipart request. Rule sets and run metadata are pinned; retiring a policy stops new jobs without changing existing evaluations. Maximum attempts cap automatic and manual retries; a fresh submission is a distinct job, not another hidden retry.

The dispatcher periodically renews delivery attempts, recovers expired leases, applies configured terminal-job retention, removes obsolete findings and cleans orphan files older than one hour. Purge immediately denies access, but physical deletion spans multiple stores and may require retries. Monitor dispatcher failures, not just the web server.

## Production hosting

The default Compose stack is a local demonstration, not an internet-ready deployment preset. Before hosting:

1. Use a DNS name and HTTPS termination; set `PUBLIC_URL`, `COOKIE_SECURE=true` and an HTTPS OIDC issuer. Match callback/logout URLs exactly in the identity provider.
2. Replace the local AWS emulator with private S3-compatible storage and least-privilege credentials restricted to the application bucket. Enable provider-side encryption and backup/versioning as appropriate.
3. Use a production OIDC realm; disable development mode and password/direct grants. Provision memberships through audited operator/admin actions. Keep sessions and Redis private.
4. Inject fresh database, application/session and provider credentials; restrict all backing-service network access. The container runs non-root, debug is off, and Gunicorn serves the app.
5. Configure provider backups, test a restore, measure workload capacity, and set retention/upload limits to the actual deployment budget. Do not publish real personal datasets as a portfolio demo.

No paid host, domain or managed service is provisioned automatically. Kubernetes is intentionally out of scope. Use the same image for web, worker and dispatcher; run migrations once before starting the upgraded processes.

## Backup and restore

For a consistent backup, pause new submissions and stop worker/dispatcher processes before taking PostgreSQL and object-storage snapshots. Preserve both: restoring database records without their corresponding objects does not restore a usable job. Protect backups as carefully as uploads. Session data does not need backup; users can sign in again. Back up production identity configuration through the identity provider's supported procedures.

PostgreSQL example (run through a shell supporting binary-safe redirection; on Windows prefer PowerShell 7.4+ or a Linux shell):

```sh
docker compose exec -T postgres pg_dump -U compliance -Fc compliance > compliance.dump
```

Restore into a **new, empty database**, never over the running application:

```sh
docker compose exec -T postgres createdb -U compliance restored_compliance
docker compose exec -T postgres pg_restore -U compliance --exit-on-error -d restored_compliance < compliance.dump
```

Use the object provider's snapshot/restore or version-recovery tooling to restore the matching private bucket. Point a separate application instance at the restored database/bucket and verify job counts, rule digests, original-file checksums and authorized export downloads before switching traffic. Migrations are tested on an empty database and backup restore is exercised by CI; a provider-specific production backup job must be configured with the selected host.

## Monitoring and recovery

- `/health/live`: process is responding. `/health/ready`: database, Redis and object store are reachable. These do not assert worker throughput or identity-provider availability.
- `docker compose logs web worker dispatcher` shows structured job IDs, attempt IDs, completed row counts and elapsed seconds. Raw uploads and exception messages are not logged by application error handlers.
- Query job states, outbox backlog and stale leases in PostgreSQL to investigate processing failures. Failure codes are safe categories, not stack traces.
- A killed worker is recovered after its lease expires. Retry publication can deliver duplicates; do not manually rewrite job/attempt state to bypass fencing.
- A storage outage leaves purge pending. Restore storage and let the dispatcher retry; access stays denied while cleanup is pending.
- Rollback application code only with a compatible database schema. The V1 tag is an academic archive, not a drop-in runtime rollback for a V2 database.
