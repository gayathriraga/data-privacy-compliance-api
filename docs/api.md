# API V2

All `/api/v2` routes require a valid OIDC bearer token or browser session, plus a database membership. A token's role claims do not grant application access by themselves. Specify `X-Workspace-ID` for a particular membership; without it the active browser workspace or first membership is used. An unrecognized workspace is denied.

The local identity realm has a direct password grant **only for disposable integration tests**. Production uses browser Authorization Code with PKCE, or a separately configured service client; disable direct grants in the deployed realm. Do not create your own bearer tokens.

| Route | Access / behavior |
|---|---|
| `GET /api/v2/me` | Current workspace, principal hash and role |
| `GET /api/v2/rule-sets` | Bundled and current workspace policies, including retirement status |
| `POST /api/v2/rule-sets` | Admin publishes an immutable workspace rule version |
| `PATCH /api/v2/rule-sets/{id}` | Admin may retire own workspace version using `{"retired":true}` |
| `POST /api/v2/jobs` | Analyst/admin multipart upload; returns 202 and a `Location` status URL |
| `GET /api/v2/jobs` | Analyst's own jobs, or workspace history for reviewer/admin |
| `GET /api/v2/jobs/{id}` | Status, attempts, counts, policy digest and evaluation timestamp |
| `GET /api/v2/jobs/{id}/findings` | Successful results, with outcome/severity/rule_id filters |
| `GET /api/v2/jobs/{id}/artifacts/{id}` | Successful job; submitter-only download |
| `POST /api/v2/jobs/{id}/retry` | Owner analyst or workspace admin; failed job below attempt limit |
| `DELETE /api/v2/jobs/{id}` | Owner analyst or workspace admin; asynchronous purge |
| `PUT /api/v2/memberships` | Admin assigns a provider subject's role in the current workspace |

List/findings pagination: `page=1&limit=30`, maximum limit 100. Invalid filters/pagination return 400. Cross-scope jobs and files return 404. No findings or files can be read while a job is queued, running, failed or purging.

## Upload

Multipart fields: `file`, `rule_set_id` and optional matching `industry`. Do not submit owner/workspace identifiers in the form. Use `Idempotency-Key` for safe retry of a submission. The same key, owner and workspace returns the existing job for identical bytes and rule version; conflicting content or policy returns 409. The original evaluation timestamp stays pinned.

```sh
curl -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H "Idempotency-Key: client-generated-key" \
  -F "rule_set_id=$RULE_SET_ID" \
  -F "file=@examples/general.csv" \
  http://localhost:8000/api/v2/jobs
```

Browser writes use the Redis session and a CSRF token. The UI sends `X-CSRFToken`; cross-site session writes without it fail. Bearer-authenticated requests do not rely on cookies and do not require CSRF tokens. Invalid bearer tokens never fall back to a valid browser session.

## Rule definitions

See [bundled examples](../rule_sets/general.json). Required top-level properties: `industry`, `version`, `evaluator_version` (currently `"1"`), `rules`. Rules have a stable `id`, allowlisted `operator`, field dependencies, severity, integer risk weight and optional validated parameters. The evaluator rejects unregistered operators and unknown properties; no executable expressions or uploads of Python code are accepted.

Supported operators: required fields, booleans, email, phone, masked cards, excluded values, numeric ranges/thresholds, retention, contact checks, deleted-account PII checks and research/log checks. Each result has `pass`, `fail`, `not_applicable` or `error`. Missing required headers reject an upload; missing required values are explicit findings.

## Membership changes

An admin submits `{"subject":"provider-user-id","role":"reviewer"}` to the membership endpoint. Supported roles are analyst, reviewer, admin and removed. The last workspace administrator cannot be removed/demoted through the API. Operator bootstrap uses the audited `flask --app app grant` command; it requires direct deployment access. Workspace creation is operator-only.
