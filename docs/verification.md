# Verification evidence

## Preserved baseline

The annotated `v1.0` tag points to `34584595ba6a4c2d36a76504e8570148b3573474`, the uploaded original MBA prototype. The V2 feature branch does not modify that snapshot or the academic source folder.

## Checks performed

The [V2 verification workflow](https://github.com/gayathriraga/data-privacy-compliance-api/actions/workflows/ci.yml) runs both unit checks and a disposable Linux Compose stack. A successful full-stack run at commit `998769c` is recorded in [run 49088917331](https://github.com/gayathriraga/data-privacy-compliance-api/actions/runs/49088917331).

That run verified:

- Simultaneous same-industry submissions with independent job IDs and six distinct artifact URLs.
- Concurrent idempotent submissions returning one job, and duplicate Celery delivery not creating another attempt.
- Redis stopped during submission, followed by delivery and completion after Redis restarted.
- A worker container killed during a 40,000-row job, followed by recovery into a new attempt and exactly 200,000 visible findings.
- Reviewer access to sanitized summaries without file downloads; cross-workspace read, download, retry and purge requests denied.
- Asynchronous purge and inaccessible old exports.
- PostgreSQL dump/restore into a separate database.
- Browser OIDC login, upload, status polling, findings filtering, export download and logout; reviewer flow on a mobile viewport.

The dashboard images in the repository were captured in that real browser test on synthetic inputs, not drawn mockups. The current branch adds regression coverage and refinements; consult its current checks rather than treating an older run as proof for every later commit.

## What the tests do not claim

This evidence is not a load-test capacity guarantee, a legal certification, or a live production deployment. The local object service is an AWS emulator. Production identity, HTTPS, storage encryption, provider backups and resource budgets depend on the selected host; see [operations](operations.md).

Unit tests use SQLite, fake Redis and mocked S3 only for fast deterministic regression checks. They are separate from the integration and browser tests, which use real service processes. CI publishes XML test reports, screenshots and small scenario measurements as downloadable artifacts. Measurements include polling and CI-host scheduling; do not interpret them as a throughput benchmark.
