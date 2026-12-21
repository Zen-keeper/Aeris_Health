# Task C — Xero Integration Review

## Assumptions and scope

- **API version**: Xero Accounting API **2.0** (`https://api.xero.com/api.xro/2.0`); identity service `https://identity.xero.com/connect/token`; connections API `https://api.xero.com/connections`.
- **OAuth model**: OAuth 2.0 Authorization Code for a multi-tenant web application, with `offline_access` so background workers can refresh tokens. The token belongs to a Xero user and can cover several organisations; each organisation must be selected explicitly with its `tenantId`.
- **Scopes**: current granular scopes are assumed (`accounting.invoices.read` for read-only sync, `accounting.invoices` when creating invoices, plus `offline_access`). Existing broad scopes remain legacy until September 2027. New apps created from 2 March 2026 use granular scopes.
- **SDK**: the answer is SDK-neutral and assumes a thin HTTP client (or an SDK that exposes raw status, headers and custom headers). It must not hide `Retry-After`, `WWW-Authenticate`, `Xero-tenant-id` or `Idempotency-Key`. No specific SDK version is assumed; verify these capabilities against the chosen SDK before implementation.
- **API representation**: JSON is requested with `Accept: application/json`; all timestamps and cursors are stored in UTC. Xero responses and limits below were checked against official documentation on **2026-12-20**; re-check before production rollout.

---

## C1 — Connection verification

Use the smallest sequence that separates **token validity**, **tenant authorisation**, and **tenant-scoped API access**:

| Step | Call | Observable checks | What it proves |
|---|---|---|---|
| 1 | `POST https://identity.xero.com/connect/token` with `grant_type=refresh_token` (or `authorization_code` during onboarding), client authentication and the required scopes | HTTP 200; `token_type` is `Bearer`; `access_token` present; `expires_in` reasonable (access tokens last about 30 minutes); when offline access is required, a new `refresh_token` is returned and persisted atomically | Client credentials and grant are valid; a usable access token was issued. A refresh response proves the refresh token is still accepted and rotates it |
| 2 | `GET https://api.xero.com/connections` with only `Authorization: Bearer <access_token>` and `Accept: application/json` (no `Xero-tenant-id`) | HTTP 200 JSON array; find the entry whose `tenantId` equals the configured tenant and `tenantType` is `ORGANISATION`; capture `tenantId`, connection `id`, `tenantName`, `authEventId`; if just returning from OAuth, optionally filter with `?authEventId=<authentication_event_id>` from the access token | The access token is accepted by Xero APIs and the tenant is connected to this app/user. This call is not tenant-scoped and does **not** validate the tenant header |
| 3 | Tenant-scoped probe: `GET https://api.xero.com/api.xro/2.0/Invoices?page=1&pageSize=1` with `Authorization`, `Xero-tenant-id: <tenantId>`, `Accept: application/json` (or `GET /Organisation` when settings scopes are granted) | HTTP 200; JSON belongs to the expected organisation; 401/403/404 is routed to C2 and sync stops | The selected `Xero-tenant-id` routes to the intended organisation, the invoice read scope is effective, and the authorising user has permission for that tenant |

Notes:

- Decode the access token JWT locally only to check `exp`, `iss`, `client_id` and refresh timing; local decoding is **not** proof of authorisation.
- Never choose a tenant by `tenantName` alone because names are not unique. Persist the mapping by `tenantId`.
- Do not advance a sync cursor during the probe. Access tokens expire after about 30 minutes; refresh tokens normally last 60 days and are rotated on use. If a refresh response is lost, the previous refresh token has a roughly 30-minute grace period before re-authorisation is required.

---

## C2 — Failure diagnosis

If `GET /connections` succeeds but `GET /Invoices` returns 401, 403 or 404, remember that `/connections` only proves the access token reaches the non-tenant endpoint. It does not prove the `Xero-tenant-id` header, invoice scope or user permissions.

Collect the observable evidence first: status code, `WWW-Authenticate`, response body error type/message, the actual request URL, the tenant ID used, token expiry and granted scopes, and environment configuration (base URL, API version, tenant mapping).

```text
401 ──> token missing/expired? ──yes──> refresh once ──ok──> retry once
  │                                  └─fail / invalid_grant ──> mark reauth required, stop
  └──> WWW-Authenticate has insufficient_scope? ──yes──> re-consent with required granular scope
  └──> wrong app/environment or revoked token ──> fix configuration / force re-consent

403 ──> Xero-tenant-id missing or wrong (e.g. connection id used)? ──yes──> fix tenant mapping
  └──> tenantId not in /connections for this token? ──yes──> reconnect tenant / fix token store
  └──> header valid but user lacks role or organisation permission ──> no retry; ask org admin

404 ──> URL/base path/API version or proxy rewrite wrong? ──yes──> fix environment configuration
  └──> tenant/org absent or stale mapping? ──yes──> reconcile /connections and reconnect
  └──> specific InvoiceID/InvoiceNumber does not exist? ──yes──> treat as not found, no retry
```

| Status | Checks | Failure handling |
|---|---|---|
| **401** | Is the Bearer token absent, malformed, or past `exp`? Does `WWW-Authenticate` indicate `insufficient_scope` (Xero's granular-scope FAQ uses a misspelling, `insufficent_scope`, so match defensively/case-insensitively)? Was the token issued for another client/environment or revoked? | Expired token: refresh **once** and retry once. Refresh fails with `invalid_grant`/401: mark the connection as requiring re-authorisation and stop. Scope failure: update the OAuth request to include `accounting.invoices.read` or `accounting.invoices` and have the user re-consent; retrying the old token cannot add scopes |
| **403** | Is `Xero-tenant-id` present and equal to a `tenantId` from `/connections` (not the connection `id`)? Did a proxy strip the header? Is the tenant still connected to this user? Does the user have the required Xero role/permission? | Tenant header or mapping error: fix mapping, never retry blindly. Tenant disconnected: reconcile `/connections` and re-authorise. Valid header but role/permission denied: do not retry; alert the tenant admin |
| **404** | Compare the URL with `https://api.xero.com/api.xro/2.0/Invoices`; check for duplicated/missing `/api.xro/2.0`, reverse-proxy path rewriting, wrong host/environment, and stale tenant IDs. Is the response a JSON Xero error or an HTML gateway page? | URL/environment/proxy problem: fix configuration. Tenant/resource absent: reconcile connections; for a single missing invoice treat it as not found and do not retry. Do not classify 404 as a transient failure |

401/403/404 must not enter an automatic retry loop. The only automatic recovery allowed is a single token refresh after an expired-token 401.

---

## C3 — Incremental synchronisation

### State and persistence

Persist per connected tenant (and connection):

- `tenant_id`, `connection_id`, `cursor_utc`, `overlap_seconds`, `page_size`;
- a run checkpoint: `run_id`, `window_start`, `window_end`, `next_page`, `status`, `lease_owner`, `lease_expires_at`;
- local invoices with unique key `(tenant_id, invoice_id)` and a stored `updated_date_utc`.

Take a per-tenant lease before syncing so two workers cannot process the same tenant concurrently.

### Resumable algorithm

```text
acquire per-tenant lease
window_end = run_started_at_utc
window_start = cursor_utc - overlap   # first run uses a configured backfill start
page = checkpoint.next_page or 1

for each page while page <= page_count:
    GET /Invoices?page={page}&pageSize={page_size}&order=UpdatedDateUTC
        If-Modified-Since: window_start
        Authorization: Bearer <access_token>
        Xero-tenant-id: <tenant_id>
    validate response and pagination metadata
    upsert invoices into local DB keyed by (tenant_id, invoice_id)
    update checkpoint(next_page = page + 1) in the same DB transaction
    page += 1

after all pages commit:
    cursor_utc = window_end
    clear checkpoint
release lease
```

### Behaviour and failure handling

- **Pagination**: use `page` with `pageSize` (current default 100, allowed 1–1000; 100–500 is a practical range). Read `Pagination.pageCount`/`itemCount` when present and stop after the last page; keep an empty-page fallback for older or changed responses. Paged invoice responses are required to retrieve line items; high-volume unpaged/filtered calls can return 400.
- **Change window**: `If-Modified-Since` accepts a UTC timestamp `yyyy-mm-ddThh:mm:ss` (second precision). Use an overlap (for example 5–15 minutes, and at least the maximum expected run duration plus clock skew) so updates made during a long paged run are seen again on the next run.
- **Cursor**: save the cursor per tenant only after the complete window commits. On crash or a failed page, keep the previous cursor and resume from the committed `next_page`; reclaim the lease after expiry. Because page-number pagination can shift when data changes mid-run, overlap intentionally re-fetches a window and upserts must be idempotent.
- **Duplicates**: overlapping windows, page retries and concurrent updates can return the same invoice. Upsert by `(tenant_id, invoice_id)`, deduplicate within a page/run, and record skipped duplicates. Duplicate reads are harmless; duplicate side effects are not.
- **Partial failure**: commit each page's invoice upserts and checkpoint in one transaction. Retry retryable page failures per C4 without advancing the final cursor. Quarantine a single invoice that fails mapping/validation into a dead-letter table with its identifiers, continue the page, and replay it separately. Authentication/permission failures stop the tenant run and mark it for action.
- **Safe replay**: the sync is at-least-once and idempotent. Replaying any page or whole window converges to the same local state; if the sync later pushes data to Xero, use the C5 idempotency rules.
- **Known `If-Modified-Since` gaps**: Xero documents that some changes do not update `UpdatedDateUTC` (for example certain partially-paid invoice fields and contact fields originating elsewhere). Run a periodic full/window reconciliation, not only incremental reads. Webhooks can wake a targeted fetch, but they are not a complete replacement for polling and must be signature-verified and deduplicated.

---

## C4 — Rate limits

Current documented limits per tenant: **5 concurrent requests**, **60 calls/minute**, **1,000 calls/day** (free/Starter) or **5,000 calls/day** (paid); app-wide **10,000 calls/minute**. Rate-limit responses include `X-DayLimit-Remaining`, `X-MinLimit-Remaining`, `X-AppMinLimit-Remaining`; a 429 includes `X-Rate-Limit-Problem`, and minute/day limits generally include `Retry-After`. Idempotent duplicate requests are checked after rate limiting and still consume quota.

### Worker policy

1. **Parse the 429**: read `Retry-After`, `X-Rate-Limit-Problem` and the remaining-limit headers; log them without sensitive data.
2. **Backoff and jitter**: if `Retry-After` is present, pause that tenant until then plus a small random jitter (do not retry early). If it is absent (for example a concurrency rejection), use exponential backoff with capped full/random jitter:

   ```text
   delay = retry_after_seconds
           if Retry-After present
           else min(max_delay, base_delay * 2 ** attempt)
   delay += random.uniform(0, jitter)
   ```

   A daily-limit 429 should be rescheduled to the next allowed window/day rather than busy-retried.
3. **Concurrency and pacing**: per-tenant semaphore of at most 5 (use 4 to leave headroom); a per-tenant 60/minute scheduler; a global 10,000/minute token bucket for all tenants. When remaining headers are low, throttle before receiving a 429.
4. **Retry budget**: cap retries per request (for example 3–5) and per sync run/tenant (absolute count or percentage of calls). Exceeding the budget fails or defers the job and raises an alert. Retried POST/PUT/PATCH requests reuse the same `Idempotency-Key`; page GETs are naturally repeatable.
5. **Job scheduling**: one queue per tenant, delayed jobs stored in the queue rather than sleeping a worker; pause only the affected tenant for tenant limits, pause all tenants for app limits; round-robin across tenants. Batch up to Xero's supported limits where appropriate (invoice create/update batches are capped at 50 per call) to reduce request count.

### Do not retry

- **400** validation errors, malformed payloads, idempotency-key conflicts or keys over 128 characters.
- **401** after one refresh attempt, `insufficient_scope`, revoked/disconnected tokens: require re-consent rather than retrying.
- **403** permission, tenant-header or tenant-authorisation errors; **404** missing resource/URL/tenant; **412** precondition/TLS configuration errors.
- **429**: retry only after server-directed delay/backoff. **500/502/503/504**, timeouts and network errors: bounded retry with backoff (for a 503 "Organisation is offline", the docs suggest retrying after roughly 5 minutes). If an idempotent request returns a cached internal error, inspect the resource with GET before choosing a new key.

---

## C5 — Data integrity

Use an **outbox + Xero `Idempotency-Key` + reconciliation** design.

1. In the same DB transaction that accepts an internal order, create a unique outbox row `(tenant_id, order_id, operation)` with state `PENDING`, persisted idempotency key, request hash and attempt count.
2. Generate and persist the idempotency key before sending. Xero processes `Idempotency-Key` on POST/PUT/PATCH; the same key with the same request returns the cached response. Keys are cached for **6 minutes**, must be at most **128 characters** (Xero recommends concatenating four UUIDs), and reusing a key with a different method, URL or body returns 400.
3. Send `POST /api.xro/2.0/Invoices` with `Xero-tenant-id` and `Idempotency-Key`. On success, atomically store the returned `InvoiceID`/`InvoiceNumber` and mark the outbox row `SYNCED`.
4. **Timeout / lost response**: mark the row `UNKNOWN`; do not mark it failed or generate a new key immediately. Within the 6-minute cache window, retry the identical request with the **same key**. Xero returns the original cached response if the invoice was created. If the key has expired (or errors repeat, because Xero caches internal errors too), first inspect Xero with `GET` before using a new key.
5. **Reconciliation**: query invoices using the documented `InvoiceNumbers` filter, `SearchTerm`, or a recent invoice page; match on an internal identifier stored in a stable field such as `Reference`, plus contact, amount and date. If found, store the Xero `InvoiceID` and finish without creating another invoice. Only if it is confirmed absent after a safe interval should a new key be generated.
6. **Concurrency and replay**: protect an outbox row with a DB lease/lock so only one worker sends it; process crashes are picked up from `PENDING`/`UNKNOWN`; the unique constraint prevents two local order records for the same operation. Use one invoice per create request where possible, or track each invoice independently when batching.
7. Idempotency key reuse is per app and must only be repeated for the exact same request; never log full keys or invoice payloads.

```text
order commit ──> outbox(PENDING, key K) ──> POST /Invoices (key K)
                                      ├─ 2xx ──> save InvoiceID, SYNCED
                                      ├─ timeout ──> UNKNOWN ──> retry same key K within 6 min
                                      └─ key expired/error ──> GET reconcile
                                                                 ├─ found ──> save InvoiceID, SYNCED
                                                                 └─ absent ──> new key K2, retry
```

---

## C6 — Observability and security

### Logs and correlation

Emit structured JSON logs with: UTC timestamp, event, `correlation_id`, `sync_run_id`, `tenant_id` (masked/hashed where appropriate), `connection_id`, `invoice_id`, `page`, HTTP status, latency, retry count, `Retry-After`, rate-limit remaining values, and a sanitised error category/message. Store any Xero response request/correlation ID returned by the API. Generate one correlation ID per sync job and propagate it through queue messages, HTTP requests, DB writes and error logs.

**Never log**: access/refresh tokens, client secret, Authorization/Cookie headers, OAuth codes or PKCE verifiers, webhook secrets, full raw request/response bodies, invoice customer PII (names, emails, addresses, tax IDs, bank details, line-item descriptions), encryption keys, or debug dumps containing any of the above. Prefer allow-listed fields over logging an object and redacting it afterwards.

### Metrics and alerts

- **Metrics**: sync runs/successes/failures and duration per tenant; invoices fetched/upserted/duplicate-skipped; API requests by endpoint and status; 401/403/404/429/5xx counts; rate-limit remaining gauges; retries and retry-budget exhaustion; cursor lag/last successful sync; DLQ size; token refresh success/failure and concurrent refresh conflicts; idempotency conflicts and lost-response reconciliations.
- **Alerts**: rising 401/refresh failures or re-consent required; 403 permission/tenant errors; sustained 429 or daily limit nearly exhausted; 5xx spike; no successful sync or cursor stalled beyond SLA; retry-budget exhaustion; DLQ growth; duplicate-invoice/reconciliation discrepancies.

### Secrets and token storage

- Store client secret and tokens in a secret manager or envelope-encrypted DB (KMS, key version recorded), never in source, logs, traces or backups in plaintext. Audit access and use least privilege.
- Keep one global token row per Xero user keyed by `xero-user-id` and a separate tenant/connection mapping, as recommended for multi-tenant apps, so multiple tenants share the same token without conflicting refreshes.
- Access tokens last about 30 minutes; refresh tokens last 60 days and rotate on every refresh. Serialize refresh per user (lock/CAS), persist the new refresh token atomically, and use the documented grace period for a lost refresh response; otherwise mark the connection for re-consent.
- Store only the latest tokens, revoke/delete on disconnect, clean up stale connections, rotate client secrets and encryption keys on a schedule, and request minimum scopes (`accounting.invoices.read` for read-only sync).

---

## Test design

Use equivalence partitioning, decision-table tests for C2, state-transition tests for C3/C5 and fault injection against a local Fake Xero server. Never use real credentials or tenant data.

| ID | Scenario | Expected behaviour | Method |
|---|---|---|---|
| C1-1 | Valid token, matching tenant, probe returns 200 | Proceed to sync; tenant mapped by `tenantId` | Positive |
| C1-2 | Token response missing token or wrong type; refresh fails | Fail closed; mark re-auth required | Exception |
| C1-3 | `/connections` empty or contains only same-name different-ID tenant | Reject tenant; do not start sync | Boundary |
| C1-4 | Probe returns 401/403/404 | Stop and follow C2 branch | Exception |
| C2-1 | 401 with expired token | Refresh once, retry once, succeed | Decision table |
| C2-2 | 401 with `insufficient_scope` | No retry loop; require scope re-consent | Decision table |
| C2-3 | 403 with missing/wrong tenant header or proxy stripping | Fix mapping/configuration; no retry | Exception |
| C2-4 | 403 with valid header but insufficient user role | No retry; alert admin | Exception |
| C2-5 | 404 wrong path/config vs missing invoice | Fix config vs treat as not found | Decision table |
| C3-1 | Multi-page response with `Pagination.pageCount` | All pages fetched, no gaps | Positive |
| C3-2 | Worker crashes after page 2 commits | Resume from page 3; no duplicate side effects | Fault injection |
| C3-3 | Page returns 500/429 | Cursor not advanced; retry/defer then resume | Fault injection |
| C3-4 | Overlapping windows return same invoice twice | One local row after idempotent upsert | Boundary/idempotency |
| C3-5 | One invoice fails validation in a page | Quarantined to DLQ; other invoices and checkpoint commit | Partial failure |
| C3-6 | Two workers start for the same tenant | Lease allows only one active run | Concurrency |
| C4-1 | 429 with `Retry-After` | Tenant paused for at least that delay plus jitter | Positive |
| C4-2 | 429 without `Retry-After` (concurrency) | Exponential backoff with jitter; concurrency cap respected | Boundary |
| C4-3 | Daily limit exhausted | Deferred to reset window; alert; no busy loop | Exception |
| C4-4 | Retry budget exhausted | Job failed/deferred; alert; no further retries | Exception |
| C4-5 | 400/403/404 vs 500/503 | Non-retryable statuses not retried; transient statuses bounded retry | Decision table |
| C5-1 | POST times out after server created invoice | Same `Idempotency-Key` retry returns same InvoiceID; one local order | Fault injection |
| C5-2 | Two workers send same order concurrently | DB lock/unique constraint ensures one create | Concurrency |
| C5-3 | Key over 128 chars or same key with different body | 400 handled; no blind retry; correct key generated | Boundary |
| C5-4 | Retry occurs after 6-minute key expiry | GET reconciliation finds existing invoice, otherwise new key | State transition |
| C5-5 | Idempotent request returns cached 500 | GET inspect before new key; no repeated create | Exception |
| C6-1 | Capture logs from success and failure paths | No tokens, secrets, Authorization headers or PII | Security test |
| C6-2 | Concurrent token refresh | Lock/CAS persists only latest rotated token; no lost refresh | Concurrency |
| C6-3 | Inject 401/429 and sync lag | Metrics, alert and correlation ID are emitted and traceable | Observability |

### Runnable contract and executable tests

This module is a review deliverable **plus** a small, SDK-neutral reference implementation in
`C/src/xero_sync/` and a deterministic local Fake Xero transport in `C/tests/support.py`. No real
credentials, tenant or network are used.

| Test file | What it verifies |
|---|---|
| `tests/test_answer.py` | Contract checks for this document: required sections in order, C1–C6 topics, official references, assumptions, and absence of placeholders/secret markers |
| `tests/test_connection.py` | C1/C2 — token response validation, OAuth callback/state, connection + tenant probe, single refresh, 401/403/404 decision tables |
| `tests/test_sync.py` | C3 — multi-page fetch, cursor/overlap, crash resume, 429/500 page failure, duplicate upsert, DLQ isolation, lease/concurrency |
| `tests/test_retry.py` | C4 — `Retry-After` (delta and HTTP-date), jitter/backoff, minute/day/app limits, retry budget, concurrency gate, HTTP header contracts |
| `tests/test_outbox.py` | C5 — outbox uniqueness, lost responses, same-key replay, reconciliation, ambiguous candidates, key rotation, lease recovery |
| `tests/test_security.py` | C6 — log allowlist/redaction, correlation IDs, metrics/alerts, CAS token rotation, no token material in metadata |

Run from the repository root:

```bash
python3 -m unittest discover -s C/tests -t . -v
```

The implementation deliberately fails closed: most invalid inputs raise `ValidationError`,
re-authorisation needs raise `AuthenticationRequired`/`ScopeUpdateRequired`, and only 429/5xx
reach the retry scheduler. The tests assert on observable request headers, DB state, cursors,
outbox states and emitted logs — not on internal implementation details.

---

## References (official Xero documentation)

- OAuth 2.0 authorization code flow, token lifetimes, connections API and tenant header: <https://developer.xero.com/documentation/guides/oauth2/auth-flow/>
- OAuth FAQ (token refresh, 60-day refresh tokens, 30-minute grace period): <https://developer.xero.com/faq/oauth2>
- Scopes and granular scopes: <https://developer.xero.com/documentation/guides/oauth2/scopes/> and <https://developer.xero.com/faq/granular-scopes>
- Multi-tenancy and token storage: <https://developer.xero.com/documentation/best-practices/managing-connections/multi-tenancy>
- Connection cleanup and token rotation: <https://developer.xero.com/documentation/best-practices/managing-connections/designing-and-implementing-connection-cleanup-routine>
- Invoices API, pagination and `If-Modified-Since`: <https://developer.xero.com/documentation/api/accounting/invoices>, <https://developer.xero.com/documentation/api/accounting/requests-and-responses> and <https://developer.xero.com/documentation/best-practices/api-call-efficiencies/paging>
- Rate limits: <https://developer.xero.com/documentation/guides/oauth2/limits/> and <https://developer.xero.com/faq/limits>
- HTTP response codes and 503 Organisation offline: <https://developer.xero.com/documentation/api/accounting/responsecodes>
- Idempotent requests: <https://developer.xero.com/documentation/best-practices/data-integrity/idempotency>
- Creating invoices and batch limits: <https://developer.xero.com/documentation/best-practices/data-integrity/creating-invoices/>