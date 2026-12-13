# V2 design and behavior changes

The original innovation is Gayathri S's privacy-compliance platform. V2 preserves the academic submission at the [`v1.0` tag](https://github.com/gayathriraga/data-privacy-compliance-api/tree/v1.0) and upgrades the execution and access model. Existing reports, architecture illustration and Power BI dashboard remain historical artifacts, not screenshots of the new application.

## Runtime

```mermaid
flowchart LR
    Browser --> Flask[Flask web application and API]
    Flask <--> OIDC[OIDC identity provider]
    Flask --> DB[(PostgreSQL)]
    Flask --> Files[(Private S3 bucket)]
    DB --> Dispatcher[Transactional outbox dispatcher]
    Dispatcher --> Queue[Redis]
    Queue --> Worker[Celery worker]
    Worker --> Rules[Allowlisted evaluator v1]
    Worker --> DB
    Worker --> Files
```

Flask serves the dashboard and API together. There is no separate frontend build, no WebSocket server, and no synchronous compatibility adapter for V1. `/upload/<industry>` remains part of the historical tag; it has not silently changed semantics.

## Data handling

CSV strings are parsed without type inference. Using the standard CSV reader rather than pandas at the upload boundary preserves leading zeros and avoids implicit truthiness/type conversion. Numeric, boolean and date normalization happens inside typed operators. Input size, headers, encoding, row lengths and row counts are checked before submission. The default limit is 10 MiB of the entire HTTP request and 100,000 rows; multipart overhead counts toward that byte limit.

Raw values live only in the private upload object. Findings reference row numbers and stable rule IDs. Exports contain findings and row-level risk totals, not copied source PII. A download of the original CSV is available only to its submitter; reviewers and other admins cannot download someone else's files. Every download is proxied through a fresh authorization check rather than a public or long-lived signed URL.

Workspaces own jobs and memberships. Bundled rules are a read-only global catalog; admins can publish and retire only their workspace's rules. The selected definition digest, evaluator version, application version and UTC evaluation timestamp are fixed for every job. PostgreSQL additionally rejects edits to published rule content through a trigger.

## Correctness changes from V1

| V1 behavior | V2 decision |
|---|---|
| Regex match objects written into flags | Full-field boolean checks; findings use explicit outcomes |
| CSV booleans compared by Python identity | `true/false`, `yes/no` and `1/0` normalized explicitly |
| Future dates can count as recent | Retention dates must be within a closed past interval |
| Age calculated from ambient wall-clock time | A job-pinned UTC evaluation timestamp and calendar-year cutoff |
| Any exception becomes a failed check | Invalid inputs fail; unexpected evaluator errors are reported separately |
| Missing values can be truthy strings | Explicit absent-value handling and required fields |
| Asterisks anywhere imply card masking | Mask pattern plus at most four visible trailing digits |
| Source values copied into output | Finding messages never contain input values |
| Shared output filenames | UUID-scoped input and attempt-scoped result objects |

The original thresholds and region examples are illustrative policy configurations, not assertions of current law. They require independent policy review for operational use. `not_applicable` contributes neither failed-rule risk nor an applicable-rule count; `error` contributes no risk but is counted prominently and marks the evaluation incomplete. Total risk is the sum of failed-rule weights. Cross-version risk totals are not automatically comparable.

## Failure consistency

1. Validate the complete upload, then write its generated object key.
2. Commit the job, input artifact and outbox record in one PostgreSQL transaction. A crash between object upload and commit leaves an orphan, which the reconciliation sweep removes after one hour.
3. The dispatcher publishes the job ID. A crash before recording publication can deliver a duplicate; conditional job claiming makes that harmless.
4. A worker atomically claims a queued job and creates an attempt. Chunk commits renew the lease and fence against replaced workers and purge requests.
5. Results remain invisible until final objects and the successful-attempt metadata have been published together. A stale worker cannot publish success for a replaced attempt.
6. Retryable storage/database failures get bounded backoff. Expired worker leases are recovered by the dispatcher. After the configured maximum attempts, the job fails visibly.
7. Purge first denies access and fences processing, then removes objects/findings asynchronously. Tombstones retain only operational metadata. Orphan reconciliation handles late writes from interrupted workers; data deletion is eventually consistent, not an instantaneous guarantee across stores.

## Deliberate limits

- Single-region, single deployment; there is no billing, self-service organization provisioning, arbitrary custom code or Kubernetes setup.
- Publication and seeding of policies are configuration operations, not legal approvals.
- The bundled Compose object store is a local AWS emulator, not the production file-store recommendation. Deploy against an authenticated private S3-compatible service.
- Browser status updates use polling. The administrator membership and policy operations are API-first; the dashboard focuses on the analyst/reviewer workflow.
- This is a production-oriented portfolio implementation, not a certification that every operational or legal control is covered.
