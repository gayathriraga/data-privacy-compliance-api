# Privacy Compliance ? V2

An original innovation by **Gayathri S**, evolving from an MBA rule-checking prototype into an authenticated, auditable dataset-evaluation application.

> V2 is under development on the feature branch / pull request. The original MBA submission is preserved at [v1.0](https://github.com/gayathriraga/data-privacy-compliance-api/tree/v1.0). No production certification or public hosted service is claimed.

## Evaluate. Investigate. Explain.

An analyst uploads a CSV and chooses a published policy version. A background worker evaluates each row in an isolated job. The live dashboard shows progress, risk distribution and paginated findings; authorized users can export results without copying personal data into finding messages.

![V2 analyst dashboard using synthetic fixtures](assets/v2-dashboard.png)

[Mobile reviewer view](assets/v2-reviewer-mobile.png) · [Verification evidence](docs/verification.md)

### What changed

| MBA prototype | V2 |
|---|---|
| Hardcoded Windows directory | Environment-based configuration and private object storage |
| Shared output files | Unique jobs and fenced, attempt-specific exports |
| No authentication | OIDC login and workspace-scoped analyst/reviewer/admin roles |
| CSV-only state | PostgreSQL jobs, findings, rule versions and audit events |
| Synchronous request processing | Celery, Redis, durable outbox and worker-crash recovery |
| Inline rule lambdas | Validated JSON policies and registered evaluators |
| Flask development server | Non-root containers and Gunicorn |
| Manual verification | Regression tests, real-service integration tests and OIDC browser tests |
| Power BI only | Live web dashboard; original Power BI artifact retained |

## Start locally

Prerequisites: Python 3.12+ and Docker with Compose v2 / Linux containers.

1. Add `127.0.0.1 identity` to your local hosts file so your browser and containers use the same OIDC issuer.
2. From the repository root:

```sh
python scripts/configure.py
docker compose up -d --build
```

3. Open **http://localhost:8000**. Sign in as `analyst`, `reviewer` or `admin` with the generated `DEMO_PASSWORD` in your local `.env`.
4. Upload [examples/general.csv](examples/general.csv), select the general policy and run the evaluation.

Configuration is generated locally and ignored by Git. The demo stack seeds an identity realm, database memberships, four rule sets and a private bucket. The local AWS emulator is for development only; use a real private S3-compatible service for hosting. See the [runbook](docs/operations.md) for Windows prerequisites, tests, backups and hosting settings.

## Verification

- Unit tests cover deterministic rule behavior, malformed inputs, workspace/owner isolation, idempotency, expired leases, purge, CSV exports and migration drift.
- Integration tests use actual PostgreSQL, Redis, S3-compatible storage, Keycloak and Celery. They exercise concurrent jobs, duplicate delivery, broker outage, worker kill/recovery, authorization and backup restore.
- Browser tests sign in through OIDC, upload a CSV, wait for results, filter findings, download an export and sign out.
- CI results and screenshots are published as workflow artifacts. Do not infer a successful deployment from the presence of tests; inspect the branch's current checks.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest tests/unit -q
```

The full-stack test command and its destructive, disposable-environment assumptions are documented in the [runbook](docs/operations.md).

## API and design

- [API contract](docs/api.md): asynchronous submissions, role boundaries, filters, downloads and rule publication.
- [Architecture and V1/V2 decisions](docs/architecture.md): consistency, privacy and changed rule semantics.
- [Operations](docs/operations.md): startup, identity setup, retention, recovery and backup/restore.
- [Policy definitions](rule_sets/): the four versioned illustrative rule sets.
- [Synthetic fixtures](examples/): reproducible examples without real customer data.

## Original submission

The academic [report](reports/project-report.pdf), [architecture illustration](assets/architecture.png) and [Power BI dashboard](dashboard/compliance-dashboard.pbix) preserve the project's origins and team attribution. Their behavior is not the V2 runtime contract. Original source and original example data remain accessible at the `v1.0` tag.

## Scope and limitations

This application evaluates configured policies; it does not certify legal compliance. The initial thresholds are illustrative and need separate policy review for real use. Raw input downloads are submitter-only; reviewers can inspect sanitized findings. A job with evaluator errors is visibly incomplete, not silently compliant.

Purge is asynchronous and recoverable across the database and object store. Versioned policy changes do not rewrite past results. The default Compose stack is a local demo, not an internet-ready hosting configuration; HTTPS, production identity/storage, backup policies and infrastructure monitoring must be configured for the chosen host.
