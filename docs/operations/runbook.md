# ProcurePilot — Operations Runbook

> Step-by-step procedures for running ProcurePilot in production.

---

## 1. On-Call Basics

- Primary dashboards: Bunny Magic Containers, Supabase Dashboard, Sentry, PostHog.
- Severity levels:
  - **SEV-1** — platform down or data incorrect affecting payments/audit; page founder.
  - **SEV-2** — degraded experience; investigate within 1 hour.
  - **SEV-3** — non-urgent issue; ticket for next business day.

## 2. Health Checks

The hosted app serves the SPA and the API from one host, with the API under `/api/v1`
(today `https://procurepilot.iron-sys.com`; `pilot.iron-sys.com` is the planned production pilot
domain, not live yet).

```bash
# Backend: 200 with {"status":"ok","app_version":"<sha>"}; 503 if the database is unreachable
curl https://<host>/api/v1/health

# Frontend
curl -I https://<host>/index.html
```

## 3. Common Failures

### 3.1 Backend container unhealthy
1. Check Bunny container logs for crash or OOM.
2. If image issue, roll back to previous `ghcr` tag in Bunny dashboard, but never to an image older than
   the schema compatibility floor (3.1.1) for the migrations hosted has applied.
3. Verify `BACKEND_HOST` is not set incorrectly on frontend.
4. If DB connection fails, check Supabase connection pooler / PgBouncer.

#### 3.1.1 Schema compatibility floor

Some migrations make older API images misbehave. Deploys never run migrations, so after one of these
is applied, an image built before the commit that added it is not a safe rollback target. The first
compatible commit is the one that added the migration:
`git log --diff-filter=A --format=%h -- supabase/migrations/<file>`.

| Migration | Older images | Why |
|---|---|---|
| `20261206150000_tenant_claim_needs_active_membership.sql` (PPS-278) | An owner who removes themselves loses the «member.removed» audit event, and the request returns 503 after the removal commits | They audit with the remover's token, which no longer reaches the workspace |
| `20261206190000_audit_events_not_through_the_data_api.sql` (PPS-279) | Any request that records a workspace audit event with the caller's token returns 503, often after its change has committed (e.g. quotation archive) | They record through the Data API, which `record_audit_event` now refuses |

If an older image is unavoidable, first apply a **new forward migration** that restores the earlier
behaviour (for PPS-279: `record_audit_event` as in `20261206100000`). Never edit or revert an applied
migration, and never `supabase migration repair`.

### 3.2 Extraction latency spikes
1. Check Bedrock/Azure status pages.
2. Review Sentry/PostHog for queue depth.
3. Scale extraction-worker container if queue > threshold.
4. Confirm document hash cache hit rate.

### 3.3 Matching precision drops
1. Run AI eval harness on latest benchmark.
2. Check for new supplier description patterns not in training data.
3. Lower auto-accept threshold temporarily if human review capacity exists. This only affects exact-key matches unless `MATCHING_FUZZY_AUTO_ACCEPT_ENABLED=true`; do not enable that until the match score is calibrated.
4. Add new aliases from recent corrections.

### 3.4 Review queue backlog
1. Dashboard: review-band size and items per 100 lines.
2. Prioritise by financial impact.
3. If persistent, widen candidate generation or improve alias learning.

### 3.5 Mobile push failures
*(corrected 2026-11-19)* The mobile app is Flutter, not Expo. Server-side push delivery is still a
stub: `modules/devices/push_job.py` `_send_to_device` has no FCM/APNs credentials, logs
`stub push send — no real provider configured`, and marks the notification `failed` so the retry
sweep keeps it visible. No worker in `docker-compose.yml` or bunny.net consumes the
`push-notifications` RQ queue either. Until both exist, a missing push is expected, not an
incident. Once it is:
1. Check the FCM/APNs provider status.
2. Verify the member's device registration is current (`modules/devices`).
3. Test deep link routing.

### 3.6 Failed inbound email ingestion

1. Find terminal failed email-ingest jobs:

   ```sql
   select id, tenant_id, last_error
   from ingestion_jobs
   where job_type='email_ingest' and status='failed';
   ```

2. Check the job error and worker logs, then fix the underlying cause before retrying. The
   requeue command requires a failed `email_ingest` job with a stored `raw_email_path`.
3. Run the command from an environment with the worker's `DATABASE_URL` and API settings, such
   as the API or worker container. Preview the selected job first, then requeue it:

   ```bash
   python -m procurepilot_api.workers.requeue_email_ingest --job-id <id> --dry-run
   python -m procurepilot_api.workers.requeue_email_ingest --job-id <id>
   ```

   For all eligible failed email-ingest jobs for one tenant, use
   `--all-failed --tenant-id <id>` (and include `--dry-run` to preview). The command resets
   selected jobs to `pending` with zero attempts and records an `email_ingest_requeued` audit
   event. It exits non-zero if any explicitly requested job ID was skipped.
4. Confirm the worker completes the job and the corresponding `ingestion_email_log` row is
   `completed`. A post-parse processing failure is recorded as a failed log row with a short
   error. A failure before the raw email is fetched or parsed creates no log row.

**Known limit:** a worker hard-killed during its final attempt can leave no email-log row. The
failed job can still be recovered with this command when its stored raw email path is available.

### 3.7 Refused quotations after an extraction failure

A quotation is `refused` only when the document is unreadable or the extraction process itself
failed. An unreadable date no longer refuses a quotation; it goes to the review queue as
`date_unparsed` instead.

Line-structure problems also go to review rather than refusal: `merged_line_items` (one
extracted line holds several items), `line_count_mismatch` (the quote's table has more item rows
than lines produced), and `total_unverified` (a PDF/image quote with no stated total or no
computable line totals; CSV/XLSX uploads are exempt). A reviewer's save clears all three.

> **Deploy ordering:** these three values are added to the `review_task_reason` enum by
> `supabase/migrations/20261017000001_review_reason_line_structure.sql`. Apply that migration to
> the hosted database **before** deploying the extraction worker. Deploys do not run migrations,
> and a worker that writes an unknown enum value fails the job and refuses the quotation.

1. Fix the underlying cause (provider outage, worker bug, configuration) before retrying.
2. From an environment with the API's `DATABASE_URL` and `REDIS_URL`, such as the API or worker
   container, preview and then requeue:

   ```bash
   python -m procurepilot_api.workers.requeue_extraction --quotation-id <uuid> --dry-run
   python -m procurepilot_api.workers.requeue_extraction --quotation-id <uuid>
   ```

   `--quotation-id` can be repeated. For every eligible refused quotation in one tenant, use
   `--all-refused --tenant-id <uuid>` (with `--dry-run` to preview). A quotation is eligible only
   when it is `refused`, has a source document, and its latest extraction job is `failed` with
   error code `extraction_failed`; anything else is skipped. Each requeued quotation moves to
   `extracting` with a new queued extraction job and records a `quotation_extraction_requeued`
   audit event. If the Redis enqueue fails, the new job is marked failed
   (`redis_enqueue_failed`) and the quotation returns to `refused`. The command exits non-zero if
   any quotation was skipped.
3. Confirm the quotation reaches the review queue.

## 4. Scaling Actions

- **Database CPU > 70% sustained:** enable Supabase read replicas or review query plans.
- **Storage > 80%:** configure lifecycle rules for old source documents.
- **Backend CPU > 80%:** increase Bunny container CPU/ram or add second container.
- **Extraction queue > 1000 documents:** scale extraction-worker horizontally.

## 5. Backup & Restore

- Supabase provides daily automated backups.
- Test restore monthly in a separate project.
- Document RPO: 24 hours; RTO: 4 hours.

## 6. Security Incidents

1. Revoke affected user sessions via Supabase Auth.
2. Audit `AuditEvent` for suspicious actions.
3. Rotate leaked secrets.
4. Notify affected tenants per DPA.
5. Post-incident review within 5 business days.

## 7. Production Topology

### 7.1 bunny.net App Layout

Production uses **two separate bunny.net Magic Container apps**, not one:

| App | Containers | Purpose |
|---|---|---|
| `procurepilot-production` | `procurepilot-backend` (port 8000), `procurepilot-frontend` (port 80) | API + SPA; shared network namespace |
| `procurepilot-workers` | `procurepilot-extraction-worker`, `procurepilot-email-ingestion-worker`, `procurepilot-optimiser-worker`, `procurepilot-feedback-worker` (§7.9, created 2026-11-19), `shared-redis` (port 6379) | Background extraction, inbound-email ingestion, basket-split and feedback (digest, retention) jobs |

**Scaling of the workers app (2026-11-19):** `procurepilot-workers` is pinned to a single instance
in a single region (min 1 / max 1, Paris), so the feedback digest cannot be sent twice (§7.9). The
cap is app-wide: it applies to every container in the app, so scaling the extraction worker
horizontally (§3.2, §4) now means raising the cap for the whole app, or first moving the feedback
worker to an app of its own.

Each worker container runs one image with its own `CMD`; there is no process manager running
several workers in one container. Terraform (`infra/terraform/main.tf`) manages only the
production app's backend and frontend containers; the workers app and its containers were created
by hand in the bunny.net dashboard. A deploy workflow only swaps the image tag of a container that
already exists.

Other API-package workers run only in `docker-compose.yml` (`export_worker`, `webhook_worker`,
`offer_refresh_scheduler`, `catalogue_refresh_worker`) or nowhere yet (`digest_worker`,
`report_scheduler`, `accounting_sync_worker`, `pos_sync_worker`: modules in
`apps/api/src/procurepilot_api/workers/` with no compose service). None has a Dockerfile, deploy
workflow or bunny.net container yet.

Containers within the same app share a network namespace (communicate via `localhost`).
Containers in **different** apps do not share a namespace — the backend API connects to the
workers app's Redis via its **bunny.net Anycast endpoint**, not `localhost`. Never write that address
in this public repository.

### 7.2 Shared Redis

Redis holds the RQ queues. RQ runs whatever function name it reads there, so anyone who can write to
Redis can run code in the workers. `shared-redis` therefore lets in only clients that hold one of our
certificates **and** an app password (ADR-030). Do not deploy the workers app or give Redis an endpoint
before the steps below are done.

**Set up (owner, once).** On your own computer, in Git Bash or any shell with `openssl`, choose a
directory outside every git checkout:

```
infra/redis/make-credentials.sh ~/shared-redis init
infra/redis/make-credentials.sh ~/shared-redis add-app procurepilot rq:
```

1. Run the **Publish Shared Redis Image** workflow by hand (GitHub offers the button once the workflow
   is on `main`), then set the `shared-redis` container to
   `ghcr.io/<owner>/procurepilot-shared-redis:<commit-sha>`, with no start command.
2. Replace all of that container's variables with the four in `~/shared-redis/redis.env`. This also
   drops `SKIP_DROP_PRIVS`: the image does not run as root. Deploy the workers app.
3. Give the container one Anycast endpoint: port 6379, **TCP only**, and note its address.
4. Clients refuse a server whose certificate does not name the host they connect to. `init` covers
   `localhost`; add the endpoint's address, then replace the container's variables with the new
   `redis.env` and deploy again:

   ```
   infra/redis/make-credentials.sh ~/shared-redis server-address <endpoint-address>
   ```

   Never write the address in this public repository. If it ever changes, repeat this step.
5. The backend and the three workers need images that start through
   `infra/redis/client-entrypoint.sh`. Merge that change only now, because it deploys all four. Then
   put the four variables of `~/shared-redis/procurepilot.env` on the backend and on the extraction,
   optimiser and email-ingestion workers. In `REDIS_URL`, replace `<redis-host>` with `localhost` for
   the workers (same app) and with the endpoint's address for the backend.
6. Run the checks in §9.1, then look for jobs left over from before the change (§7.2.1, steps 4 to 6).

Keep `~/shared-redis` private and backed up. `ca.key` never goes to bunny.net.

**Another app.** Run `add-app <name> <prefix>:`, update `shared-redis` from the new `redis.env` as in
§7.2.1, and give the app its own `.env` file; it needs `infra/redis/client-entrypoint.sh` or its own
way to load the certificate files and check the host name. It can only use keys that start with its
prefix. RQ's prefix is always `rq:`, so a second app that uses RQ needs a Redis container of its own.

**If a password or certificate leaks:** start over with a new directory and replace the variables
everywhere; the old certificates stop working because the CA is new. Do the same before the
certificates expire, two years after `init`.

**If Redis is unreachable:**
1. A `shared-redis: ... refusing to start` line in its log names the missing variable.
2. `certificate` errors in a client's log: its three `REDIS_TLS_*_B64` variables are missing or come
   from another `init`. `Hostname mismatch` or `IP address mismatch`: repeat step 4.
3. `WRONGPASS` or `NOPERM`: the client has an old password, or uses a key or command it may not.
4. Do not work around it by opening an unprotected port.

#### 7.2.1 Replacing Redis Without Losing Jobs

Redis keeps the queues in memory only. Every new image, `redis.env` or deploy of the workers app
replaces the container and **drops the jobs in it**, and so does `add-app`. A dropped extraction job
stays `queued` in the database: its quotation shows as extracting, and both the retry button and
`requeue_extraction` refuse it. So:

1. Pick a quiet moment and stop the production app in bunny.net, so nobody can start a job. The email
   worker may still add one, which step 5 finds.
2. In the Supabase SQL editor, repeat this until both counts are 0. If a count does not fall, that
   job is already lost or its worker is down; go on, and step 4 finds it:

   ```sql
   select 'extraction' as queue, count(*) from extraction_job where status in ('queued', 'running')
   union all
   select 'basket split', count(*) from basket_split_job where status in ('queued', 'running');
   ```

3. Note the time, replace Redis and wait until the worker logs show `Listening on`. Then start the
   production app again.
4. Look for extraction jobs that were lost. Put the time from step 3 in place of `<time>`, for example
   `2027-01-15 21:30+02`:

   ```sql
   select id, quotation_id, tenant_id, status, created_at
   from extraction_job
   where status in ('queued', 'running') and created_at < '<time>';
   ```

5. No rows: done. Otherwise mark exactly those as failed. This prints the quotation ids:

   ```sql
   begin;
   set local role service_role;
   with lost as (
     update extraction_job
     set status = 'failed', completed_at = now(),
         error = '{"code": "extraction_failed", "message": "Lost when Redis was replaced."}'
     where status in ('queued', 'running') and created_at < '<time>'
     returning quotation_id
   )
   update quotation set status = 'refused'
   where id in (select quotation_id from lost) and status = 'extracting'
   returning id, tenant_id;
   commit;
   ```

6. Queue them again with `requeue_extraction --quotation-id <uuid>`, first with `--dry-run` (§3.7).

Basket splits need no repair: a lost one times out by itself and can be started again.

### 7.3 Extraction Worker Environment Variables

The extraction worker has its **own** set of env vars, separate from the backend API. These
must be configured on the `procurepilot-extraction-worker` container in the workers app:

| Variable | Purpose |
|---|---|
| `SUPABASE_URL` | Supabase project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | Service-role key for storage and DB writes |
| `DATABASE_URL` | Direct Postgres connection string |
| `REDIS_URL` | `rediss://procurepilot:<password>@localhost:6379/0` (same app as Redis, §7.2) |
| `REDIS_TLS_CA_B64`, `REDIS_TLS_CERT_B64`, `REDIS_TLS_KEY_B64` | Client certificate for Redis (§7.2) |
| `EXTRACTION_PROVIDER_MODE` | `stub`, `bedrock`, or `azure_di` |
| `EXTRACTION_CONFIDENCE_THRESHOLD` | Default `0.85` |
| `AWS_ACCESS_KEY_ID` | For Bedrock provider |
| `AWS_SECRET_ACCESS_KEY` | For Bedrock provider |
| `AWS_DEFAULT_REGION` | e.g. `us-east-1` |
| `AZURE_DI_ENDPOINT` | For Azure Document Intelligence |
| `AZURE_DI_KEY` | For Azure Document Intelligence |
| `LOG_LEVEL` | `debug`, `info` (default), `warning`, `error`, `critical` |

The worker's `REDIS_URL` uses `localhost` because Redis is in the same workers app. The
backend's uses the Anycast address because Redis is in a different app.

### 7.4 Extraction Provider Mode Switching

To switch the extraction provider (e.g. from `stub` to `bedrock`):

1. Go to bunny.net dashboard → `procurepilot-workers` app → Container settings.
2. Edit `procurepilot-extraction-worker` → Environment variables tab.
3. Change `EXTRACTION_PROVIDER_MODE` to the desired value.
4. Click **Update Container**, then **Save Changes** (this triggers a redeployment).
5. Verify by uploading a test document and checking extraction provenance in the review page.

**Gotcha — stub provider provenance:** The `FakeExtractionProvider` (stub) misleadingly
reports `method: "bedrock"` and `model_version: "stub-provider-v1"` in provenance. Always
check the `model_version` field — a real Bedrock extraction shows the actual model ARN, not
`stub-provider-v1`.

### 7.5 Extraction Fallback Chain

When `EXTRACTION_PROVIDER_MODE=bedrock`, the worker uses this fallback chain:

1. Try Bedrock (Claude Haiku via `boto3`).
2. If Bedrock throws any exception, fall back to Azure Document Intelligence.
3. The provenance shows `method: azure_di` even though `bedrock` was configured, and the job records why
   in `extraction_job.fallback_reason` (since PPS-284): the AWS error code, e.g.
   `UnrecognizedClientException` for a dead key, or the exception class. The worker logs the same code
   («bedrock failed, falling back to azure_di», `fallback_reason`), with no traceback or message, which
   could quote the document.

Check for fallbacks, read-only:

```sql
select fallback_reason, count(*), max(completed_at)
from extraction_job where fallback_reason is not null group by 1;
```

**Hosted (2026-12-07):** the worker runs `EXTRACTION_PROVIDER_MODE=azure_di`, with no AWS key, until a
working key exists (PPS-275). Switch back to `bedrock` only after `aws sts get-caller-identity` succeeds
with the new key, then check the query above stays empty.

Common reasons Bedrock fails silently:
- AWS IAM credentials lack `bedrock:InvokeModel` permission.
- The model ARN is unreachable from the container's region.
- AWS credential environment variables not set on the worker container.

To diagnose: read `fallback_reason` (query above). The bunny.net logs keep only a few days. Before
PPS-284 there was no stored reason, so compare `field_extraction.extraction_method` with the
configured mode: from 2026-09-08 every real extraction was `azure_di` while the worker was set to
`bedrock`, because its AWS key had stopped working (PPS-284). Azure DI fallback often produces excellent results (95%+ confidence) so the
failure may go unnoticed in production.

### 7.6 Container Env Var Changes Require Redeployment

bunny.net does **not** hot-reload environment variables. After changing any env var on any
container:

1. Click **Update Container** in the container settings.
2. Click **Save Changes** at the app level — this triggers a full redeployment.
3. Wait for the container status to return to "Running" before testing.

### 7.7 Optimiser (Basket Split) Worker

The Two-Supplier Basket Split and advanced basket optimisation run in `services/optimiser`, an
RQ consumer on the `basket-split` queue. If it is not running, `basket_split_job` rows stay
`queued` and nothing computes them. Image: `ghcr.io/<owner>/procurepilot-optimiser-worker`
(built from `infra/docker/optimiser.Dockerfile`, rolled by
`.github/workflows/deploy-optimiser-worker.yml`, which only **updates** an existing container).

**One-time owner step:** in the `procurepilot-workers` app, create a container named exactly
`procurepilot-optimiser-worker` from that image (no public port, no endpoint needed) with:

| Variable | Required | Value |
|---|---|---|
| `DATABASE_URL` | yes | Supabase pooler connection string (the worker disables prepared statements itself) |
| `REDIS_URL` and the three `REDIS_TLS_*_B64` | yes | From §7.2, with `localhost` (same workers app as `shared-redis`); must be the **same** Redis the backend's `REDIS_URL` points at |
| `BASKET_SPLIT_QUEUE_NAME` | yes | `basket-split` (must equal the backend's value) |

No other variables are read (`services/optimiser/.../settings.py`). Then **Save Changes** at the
app level (see 7.6). On start the log shows
`optimiser worker starting: queue=basket-split redis=<host>:<port>`; it exits immediately if
Redis is unreachable.

**Backend settings (optional):** `BASKET_SPLIT_STALL_SECONDS` (default 60) fails a queued job
when no worker is registered on the queue for that long; `BASKET_SPLIT_EXPIRY_SECONDS`
(default 900) fails any job still queued, or running, that long. The UI then shows
"the optimisation service is not responding" with a retry button (error codes
`optimiser_unavailable` / `optimiser_timeout`) instead of polling forever.

**Diagnose a stuck basket split:** is a `procurepilot-optimiser-worker` container Running? Do
its logs show the startup line? Does `rq info` against the shared Redis list a worker on
`basket-split`?

### 7.8 Email-Ingestion Worker

Inbound supplier emails (Mailgun → `POST /api/v1/webhooks/inbound-email`) are stored and queued as
`ingestion_jobs` rows with `job_type='email_ingest'` and status `pending`. The email-ingestion worker claims them from
the **database** every 15 s (no Redis queue for this step), stores the attachments, matches the
reply to its RFQ and supplier, and then enqueues extraction on Redis. If it is not running, inbound
quotes pile up as `pending` jobs and never reach the Quotation Inbox. Image:
`ghcr.io/<owner>/procurepilot-email-ingestion-worker`, built from
`infra/docker/email-ingestion-worker.Dockerfile` and rolled by
`.github/workflows/deploy-email-ingestion-worker.yml`, which only **updates** an existing container.

**One-time owner step:** in the `procurepilot-workers` app, create a container named exactly
`procurepilot-email-ingestion-worker` from that image (no public port, no endpoint). It runs the
API package and loads the API's full `Settings`, so it exits at start-up unless every required
API setting is present. Copy them from the backend container:

| Variable | Required | Value |
|---|---|---|
| `DATABASE_URL` | yes | Supabase pooler connection string (same as the backend) |
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | yes | Used to read the raw email and write attachments to Storage |
| `SUPABASE_ANON_KEY`, `SUPABASE_JWT_AUDIENCE`, `SUPABASE_JWT_ISSUER` | yes | Not used by the worker, but required by `Settings` |
| `API_HOST`, `API_PORT`, `API_ENV`, `API_LOG_LEVEL`, `API_CORS_ORIGINS` | yes | Same values as the backend; required by `Settings` |
| `WEB_API_BASE_URL`, `WEB_DEFAULT_LOCALE` | yes | Same as the backend |
| `PLATFORM_INVITATION_TTL_DAYS`, `MEMBER_INVITATION_TTL_DAYS`, `RATE_LIMIT_AUTH` | yes | Same as the backend; required by `Settings` |
| `REDIS_URL` and the three `REDIS_TLS_*_B64` | yes in practice | From §7.2, with `localhost` (same workers app as `shared-redis`). The default has no TLS and is refused; extraction is enqueued here, so it must be the Redis the extraction worker consumes |
| `EXTRACTION_QUEUE_NAME` | if changed | Must equal the extraction worker's queue name |
| `INGESTION_RAW_BUCKET` | if changed | Storage bucket for raw emails (default in `config.py`) |

The authoritative list of required settings is the set of `Settings` fields in
`apps/api/src/procurepilot_api/config.py` with no default. Then **Save Changes** at the app level
(see 7.6).

**Guardrail sweep (PPS-244):** the same worker queues a `guardrail_eval` job, about once an hour
(`GUARDRAIL_DUE_SWEEP_INTERVAL_SECONDS`, default 3600), for each «responded» RFQ whose needed-by
date has passed while a supplier it was sent to never replied: a guardrail waits for every such supplier
until then (ADR-019). One job per RFQ after its date; the log line is `Queued N guardrail evaluations
for RFQs past their needed-by date`.

**Diagnose lost inbound quotes:** is the container Running? Do its logs show jobs being claimed?
Are there `ingestion_jobs` rows with `job_type='email_ingest'` stuck in `pending` (statuses: `pending`, `processing`, `completed`, `failed`)? The operator CLI
`python -m procurepilot_api.workers.requeue_email_ingest` re-queues jobs by `--job-id` or `--all-failed` (try `--dry-run` first).

**RFQ delivery events (PPS-242):** RFQ recipients show **Delivered** or **Bounced** from Mailgun's
event webhook, `POST /api/v1/webhooks/mailgun/events`, signed with the same `MAILGUN_SIGNING_KEY` as
inbound email (Account Settings → API Security → HTTP webhook signing key). Each RFQ email carries
its recipient's id as the Mailgun variable `rfq_recipient_id`, which the event echoes; mail without
it is acknowledged and ignored. Only `delivered` and `permanent_fail` are used; opens are not
tracked. Mailgun never retries a delivery notification, so the webhook stores every event for a
known recipient at once; one that arrives before the send has committed counts when it does.

Registered on 2026-12-07 in the Mailgun dashboard (Send → Webhooks → **Domain-level**, domain
`mail.procurepilot.iron-sys.com`, events **Delivered messages** and **Permanent failure**, URL
`https://procurepilot-api.iron-sys.com/api/v1/webhooks/mailgun/events`); «Test» answers
`200 {"status":"ignored"}`. Mail sent in the first minute or so after a webhook is created lost its events in the
live check: wait a few minutes before testing a new webhook. With an API key, the same registration is:

```bash
for id in delivered permanent_fail; do
  curl -s --user "api:$MAILGUN_API_KEY" \
    "https://api.mailgun.net/v3/domains/$MAILGUN_SENDING_DOMAIN/webhooks" \
    -F id="$id" -F url="https://procurepilot-api.iron-sys.com/api/v1/webhooks/mailgun/events"
done
```

`GET .../domains/$MAILGUN_SENDING_DOMAIN/webhooks` lists what is registered. **Diagnose a recipient
stuck on «Sent»:** Mailgun's Logs show the outcome (Delivered, Failed) and the message's
`user-variables`, but not the webhook post. Filter the `procurepilot-production` application logs on bunny.net
(Logging → Logs) by `mailgun/events`: no request at all means Mailgun never posted; `401` is a signing-key mismatch; `{"status":"ignored"}` means the message is not an RFQ
email (sent before PPS-242, or not an RFQ) or an unused event type. A recorded event that still
shows «Sent» belongs to an earlier email of that recipient, or to a send that never committed.

### 7.9 Feedback Worker (spec 025)

*(added 2026-11-18, T077, PPS-223)* `apps/api/src/procurepilot_api/workers/feedback_worker.py`
runs three jobs every 900 s, each independent of the others:

- **Operator digest:** one email per UTC day to each active platform operator who opted in, once
  `FEEDBACK_DIGEST_HOUR_UTC` has passed and only when there is new feedback.
- **Retention:** deletes feedback older than `FEEDBACK_RETENTION_MONTHS` together with its stored
  files, and writes one `feedback.retention_purged` audit event per pass.
- **Orphan sweep:** removes files in the feedback bucket, older than an hour, that no attachment
  row references.

If the worker is not running, feedback is still accepted and triaged in the app, but no digest is
sent and nothing is ever purged, which breaks the 12-month retention promise.

It runs like the email-ingestion worker (§7.8): image
`ghcr.io/<owner>/procurepilot-feedback-worker`, built from `infra/docker/feedback-worker.Dockerfile`
(`CMD python -m procurepilot_api.workers.feedback_worker --interval 900`) and rolled by
`.github/workflows/deploy-feedback-worker.yml` on every push to `main` that touches `apps/api/**` or
`packages/i18n/**`. The workflow only **updates** an existing container; until the container exists
its last step fails, as the email-ingestion workflow's did before that container was created.

**Status (2026-11-19):** the `procurepilot-feedback-worker` container was created on 2026-11-19 and
is running, and the workers app is pinned to one instance (§7.1). The steps below record how it was
set up; repeat them only for a new environment (such as the production pilot app).

**One-time owner steps:**

1. In the `procurepilot-workers` app (the one `BUNNY_WORKERS_APP_ID` points at), create a container
   named exactly `procurepilot-feedback-worker` from
   `ghcr.io/<owner>/procurepilot-feedback-worker:latest`. No public port, no endpoint. Keep it at
   **one instance**: the digest has no cross-process lock, so two instances can send an operator
   the same digest twice. bunny.net sets instance counts per app, not per container, so pin the
   whole workers app to min 1 / max 1 in one region, as was done on 2026-11-19.
2. The image appears in GHCR only after the first run of the workflow. Either create the container
   after that run (re-run the workflow with **Run workflow** once the container exists), or point
   it at any existing tag first. Make the GHCR package readable by bunny.net the same way as the
   other worker images (§10).
3. Set the environment below, then **Save Changes** at the app level (§7.6).

The worker loads the API's full `Settings`, so it exits at start-up unless every required API
setting is present. The authoritative list is the `Settings` fields in
`apps/api/src/procurepilot_api/config.py` with no default. Copy the values from the backend
container; the third column is what the repo implies the backend has, not a check of the live
dashboard.

| Variable | Required | Expected on the backend container | Value |
|---|---|---|---|
| `DATABASE_URL` | yes | yes | Same as the backend (pooler URL; the worker connects through `db.connect`). Reads `storage.objects`, so it needs the same role as the backend's |
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | yes | yes | Used to delete objects from the feedback bucket |
| `SUPABASE_ANON_KEY`, `SUPABASE_JWT_AUDIENCE`, `SUPABASE_JWT_ISSUER` | yes | yes | Not used by the worker; required by `Settings` |
| `API_HOST`, `API_PORT`, `API_ENV`, `API_LOG_LEVEL`, `API_CORS_ORIGINS` | yes | yes | Same as the backend. `API_LOG_LEVEL` sets the worker's log level |
| `WEB_API_BASE_URL`, `WEB_DEFAULT_LOCALE` | yes | yes | Same as the backend |
| `PLATFORM_INVITATION_TTL_DAYS`, `MEMBER_INVITATION_TTL_DAYS`, `RATE_LIMIT_AUTH` | yes | yes | Same as the backend |
| `RFQ_MAILER_MODE` | **yes, `mailgun`** | yes, if RFQ emails go out | Selects the mailer. Any other value, or unset, uses the in-memory stub. On `API_ENV` `staging` or `production` the worker then skips the digest each pass and logs `Feedback digest skipped: RFQ_MAILER_MODE is not 'mailgun'` at error level; watermarks do not move, so nothing is lost once mail is configured. Retention and the orphan sweep still run |
| `MAILGUN_API_KEY`, `MAILGUN_SENDING_DOMAIN` | yes | yes, if RFQ emails go out | Same as the backend. The digest is sent from `noreply@<MAILGUN_SENDING_DOMAIN>` |
| `WEB_PUBLIC_URL` | **yes in practice** | **new** | Public web origin, used for the triage link in the digest: `https://procurepilot.iron-sys.com` for today's hosted (demo) app; `https://pilot.iron-sys.com` once the production pilot app exists (pilot plan E1-a). Falls back to `WEB_ORIGIN`, then to `http://localhost:4200`. The backend can run without either (invitation links fall back to `API_CORS_ORIGINS`), so set this explicitly on the worker |
| `FEEDBACK_BUCKET` | if changed | new, optional | Default `feedback-attachments`; must equal the backend's value |
| `FEEDBACK_RETENTION_MONTHS` | if changed | new, optional | Default `12` (FR-023) |
| `FEEDBACK_DIGEST_HOUR_UTC` | if changed | new, optional | Default `7` (UTC hour after which the day's digest goes out) |

`REDIS_URL` is not used. The other `FEEDBACK_*` settings in `.env.example` (cooldown, rate limit,
size and count limits, URL TTL) are read only by the backend.

**Check it is alive** (container **Logs** tab, §8.1). The worker uses plain `logging`, not the
JSON format:

- On start: `Starting ProcurePilot feedback worker (once=False)`.
- Every 15 minutes: `Feedback pass completed: {'digest': {...}, 'retention': {...}, 'orphans': {...}}`.
  Before `FEEDBACK_DIGEST_HOUR_UTC` the digest counters are all 0; `sent` rises by one per opted-in
  operator on a day with new feedback.
- A job that fails logs `Feedback worker job failed: <job>` with a traceback and shows
  `{'failed': 1}` in that pass; the other jobs still run. `Feedback digest send failed` means
  Mailgun refused the send; it is retried on the next pass.
- A container that restarts in a loop is usually a missing required setting: the log ends in a
  `pydantic` `ValidationError` that names the missing setting.

To run one pass by hand, from a shell in the container: `python -m
procurepilot_api.workers.feedback_worker --once`. In the database, `platform_operator.digest_last_sent_at`
shows the last successful digest per operator, and `audit_event` rows with action
`feedback.retention_purged` show each purge.

**Granting a platform operator.** The digest goes only to platform operators, and there is no
grant UI. From an environment with the API's full env (the same required `Settings` as above,
including `DATABASE_URL`), such as the backend or a worker container:

```bash
python -m procurepilot_api.workers.platform_operator_cli grant <email>
python -m procurepilot_api.workers.platform_operator_cli list
python -m procurepilot_api.workers.platform_operator_cli revoke <email>
```

The person must already be an active member of some workspace. Each grant and revoke writes a
`platform_operator.granted` / `platform_operator.revoked` audit event, and revoking a non-operator
is a no-op. Run outside the API's venv, put `packages/py-logging/src` on `PYTHONPATH` as well.

### 7.10 Analyst Model (Bedrock)

The procurement analyst understands a question with a model: which kind of question it is, which
supplier or product it names, which dates. With `ANALYST_INTENT_PROVIDER_MODE=stub` (the default) it
falls back to an English keyword list that never reads names or dates, so «with Almarai» answers for
every supplier and most Arabic questions are refused. **Hosted runs the stub** until a working AWS key
exists: the only key (account `524256002093`, shared with the extraction worker) has been rejected since
2026-09-08 (`UnrecognizedClientException`), so the 2026-12-07 switch was reverted (PPS-275). Once there
is one, the owner decision (2026-12-06) is `bedrock` with Claude Haiku 4.5, processed in the US for the
pilot; revisit before a GCC tenant contract requires in-region processing. Test a key first with
`aws sts get-caller-identity`, and run the checks below each in a fresh conversation: on the stub a
follow-up inherits the previous turn's category, so it proves nothing.

Set on the `procurepilot-backend` container in `procurepilot-production` (then §7.6):

| Variable | Value |
|---|---|
| `ANALYST_INTENT_PROVIDER_MODE` | `bedrock` |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | A key for an IAM user limited to the policy below |
| `AWS_DEFAULT_REGION` | `us-east-1` |
| `BEDROCK_MODEL_ID` | Optional. Default: `us.anthropic.claude-haiku-4-5-20251001-v1:0`, AWS's US cross-region profile |

IAM policy (the cross-region profile can route to any US region, so allow the model there):

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": ["bedrock:InvokeModel"],
    "Resource": [
      "arn:aws:bedrock:us-east-1:<account>:inference-profile/us.anthropic.claude-haiku-4-5-20251001-v1:0",
      "arn:aws:bedrock:*::foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0"
    ]
  }]
}
```

Model access for Claude Haiku 4.5 must be enabled in the account's Bedrock console first.

Turns do not record which provider answered, so check behaviour after a redeploy, in a demo
workspace (never «مطاعم سند»):

1. «How much have we spent with Almarai?» (a supplier the workspace doesn't have) says no supplier
   by that name; the stub answers for all suppliers.
2. «كم أنفقنا هذا الشهر؟» is answered as a spend question; the stub refuses it.
3. «How much did we spend in March 2026?» answers for March 2026; the stub cannot read «in March».

If every question fails with 503 `service_unavailable` (details `{"dependency": "analyst_model"}`;
nothing is saved), search the backend logs for `analyst model unavailable`. Its `reason` is a fixed
phrase, never the question or the reply:

| `reason` | Usually |
|---|---|
| `Bedrock client setup failed: <error>` | `AWS_PROFILE` names a profile the container doesn't have; leave it unset on hosted |
| `Bedrock converse failed: AccessDeniedException` | The IAM policy lacks the model, or model access isn't enabled |
| `Bedrock converse failed: UnrecognizedClientException` | A wrong or revoked access key |
| `Bedrock converse failed: ValidationException` | `BEDROCK_MODEL_ID` names a profile this account can't use |
| `Intent reply is not JSON` / `… does not match the intent schema` | The model answered out of format; a one-off is harmless, a run of them needs the prompt checked |

### 7.11 Inviting a New Business (platform invitations, PPS-310)

Sign-up is invitation-only (FR-033) and there is no invitation screen. A platform operator or the
owner creates the invitation from an environment with the API's full env (the same required
`Settings` as above, including `DATABASE_URL`), such as the backend or a worker container:

```bash
python -m procurepilot_api.workers.platform_invitation_cli create <email> [--days 7]
python -m procurepilot_api.workers.platform_invitation_cli list [--all]
python -m procurepilot_api.workers.platform_invitation_cli revoke <email>
```

1. **Create.** The command prints the token and a sign-up link
   (`<WEB_PUBLIC_URL>/onboarding/signup?token=…`) **once**. Only the token's SHA-256 is stored, so
   nobody can show it again. `--days` defaults to `PLATFORM_INVITATION_TTL_DAYS`; pass
   `--base-url` when `WEB_PUBLIC_URL` is not set.
2. **Send the link** to the owner yourself, on a channel you trust (the command sends nothing).
   The link is a credential: it lets its holder create a workspace, but only with the invited
   email, and only once.
3. **The owner opens the link**: the sign-up page fills the invitation code from it. They enter
   the business details, the same email and a password.
4. **Lost link, wrong email or a change of mind.** `create <email> --replace` revokes the pending
   invitation and issues a new link; `revoke <email>` just revokes. Revoking an email with nothing
   pending is a no-op. `list` shows what can still be used; `list --all` adds spent, revoked and
   expired ones. Neither prints a token or its hash.

A second `create` for an email with a usable invitation is refused, so two people never hold a
working link for the same business. Each create and revoke writes a `platform_invitation.created` /
`platform_invitation.revoked` audit event (no workspace, actor = `--created-by` or the OS user); the
token is never in the audit trail. Run outside the API's venv, put `packages/py-logging/src` on
`PYTHONPATH` as well. `pnpm db:seed` still mints an invitation for local development only.

## 8. Logging & Diagnostics

### 8.1 Accessing Container Logs

bunny.net exposes container stdout/stderr in the dashboard:

1. Go to bunny.net → select the app (`procurepilot-production` or `procurepilot-workers`).
2. Select the container → **Logs** tab.
3. API logs are structured JSON; search for `"trace_id":"<value>"` to follow a single request.

### 8.2 Trace ID Correlation

Every API response includes an `X-Trace-Id` header. To trace a user-reported error:

1. Get the trace ID from the error response or browser dev tools (`X-Trace-Id` header).
2. Search the backend container logs for that trace ID.
3. All log lines for that request share the same `trace_id` field.

### 8.3 Changing the Log Level

The API log level is controlled by `API_LOG_LEVEL` (default: `info`). To increase verbosity:

1. Set `API_LOG_LEVEL=debug` on the backend container.
2. Click **Update Container** → **Save Changes** (triggers redeployment per §7.6).
3. Reproduce the issue; `debug`-level logs include detailed request processing.
4. Revert to `info` after diagnosis to reduce log volume.

### 8.4 Worker Logging

The extraction worker uses the same structured JSON logging as the API (shared
`procurepilot-logging` package). Key events to look for:

- `"bedrock failed, falling back to azure_di"` (warning) — Bedrock is misconfigured or
  unavailable; the fallback is no longer silent.
- `"extraction job failed"` (error) — full traceback of the failure.
- `"using stub provider"` (info) — extraction is running in stub mode; check
  `EXTRACTION_PROVIDER_MODE` if this appears in production.

Log level is controlled by the `LOG_LEVEL` env var on the worker container (default `info`).

## 9. Deployment Day Checklist

- [ ] Backend `.env` has all required credentials.
- [ ] New migrations applied to hosted with `pnpm db:migrate` over the session pooler (port 5432,
      not the 6543 transaction pooler) and checked with `supabase migration list`; deploys never
      run migrations. Agents running the Supabase CLI against hosted must pass `--yes`.
- [ ] `/api/v1/health` responds.
- [ ] Frontend builds with `ng build --configuration=production`.
- [ ] `docker compose up --build` succeeds locally.
- [ ] GHCR images pushed with `latest` tag.
- [ ] Bunny production app containers updated and healthy.
- [ ] Bunny workers app containers updated and healthy.
- [ ] Backend and workers reach Redis over TLS (§7.2).
- [ ] Security checklist passed (§9.1).
- [ ] Extraction worker `EXTRACTION_PROVIDER_MODE` set correctly (not `stub` in production).
- [ ] RLS enabled on all tables.
- [ ] Smoke test: onboard → upload → extract → compare → record saving.
- [ ] Verify extraction provenance shows the expected AI provider (not `stub-provider-v1`).

### 9.1 Security Checklist

Go through it before every deploy that adds or changes a container, endpoint or key, and once a month.
CI covers what is in the repository; the dashboard settings can only be checked by hand.

**Endpoints (bunny.net, every app)**
- [ ] Only web containers have an endpoint. The one exception is `shared-redis`, set up as in §7.2.
- [ ] No database, cache, queue or admin port is open. If one must be, it needs TLS and a login first.
- [ ] No endpoint has UDP on unless the service needs it.

**Redis**
- [ ] From a computer without the certificate, `redis-cli -h <address> ping` and
      `redis-cli --tls --insecure -h <address> ping` both fail.
- [ ] `shared-redis` runs our image, not the stock `redis` one.
- [ ] Each app has its own user, and apps no longer in use are removed.

**Keys**
- [ ] Each container holds only the keys it uses.
- [ ] No password, key or server address is in the repository, a ticket or a chat.
- [ ] Keys that were ever exposed have been changed at the provider, not only in bunny.net.

**Watching**
- [ ] CPU and cost of every app look normal. A jump nobody caused is a reason to stop the app and read
      its logs the same day.
- [ ] Images and packages have no known serious hole (CI "Dependency audit").

**If you suspect a break-in:** stop the app, remove the endpoint, save the logs (bunny.net keeps only a
few days), change every key the app held, and only then deploy again.

## 10. GHCR Package Visibility

GHCR packages default to private. bunny.net pulls images from GHCR using a configured Image
Registry with a GitHub PAT (scope: `read:packages`). If a new image fails to pull:

1. Go to GitHub → Packages → select the package.
2. Ensure visibility allows the PAT to read it, or that the repo's package settings are
   correctly linked.
3. Verify the Image Registry credentials in the bunny.net dashboard are still valid.

## 11. Contact Escalation

- Engineering lead — technical issues.
- Founder / Product Lead — commercial, prioritisation, customer comms.
- AI lead — model/prompt regressions.
