# ProcurePilot — Architecture Decision Records (ADRs)

> Key technical decisions and their rationale. Companion to the [Master Roadmap](../roadmap/procurepilot_roadmap.md) and [Tech Stack Blueprint](./tech-stack-blueprint.md).
>
> An ADR is never rewritten. When the code drifts from a decision, the ADR gets a dated **Note** (a fact
> about what is true now) or **Amended** entry (a new decision). Last checked against `main`: 2026-12-09.

---

## ADR-001 — Web Frontend Framework: Angular 19

- **Status:** Accepted
- **Context:** Need a stable, enterprise-friendly SPA with strong TypeScript support, a mature component library, and a single language across web and mobile-generated types.
- **Options considered:** Next.js (App Router), React + Vite, Angular.
- **Decision:** Angular 19 (latest stable) with Angular Material, Angular CDK, SCSS, RxJS, and Angular Reactive Forms.
- **Consequences:**
  - Strong out-of-the-box tooling, routing, forms, and i18n path.
  - NgModule-based structure aligns with the blueprint.
  - Nginx serves the built SPA with SPA fallback.
- **Amended 2026-10-24 (PP-29):** upgraded to Angular 22 + Angular Material 22 (TypeScript 6.0,
  Node 24 to build). Reason: the new design system's Material theme uses the M3 API, including the
  tonal button that first shipped in Material 20, so building it once on the current major is
  cheaper than building it on 19 and porting it. Builders moved from `@angular-devkit/build-angular`
  (deprecated) to `@angular/build`; Karma stays. Every component with state carries
  `ChangeDetectionStrategy.Eager`, which keeps pre-22 behaviour under Angular 22's OnPush default.
- **Note 2026-12-09:** the app is built from standalone components (no NgModules), with signals for
  local state, so the «NgModule-based structure» consequence above no longer holds. Forms use Reactive
  Forms validators. The web app must also be an installable PWA (ADR-030).

## ADR-002 — Mobile Framework: Flutter

- **Status:** Accepted
- **Context:** Single codebase for iOS and Android; native UI performance; store distribution.
- **Options considered:** React Native via Expo, native iOS + Android, Flutter.
- **Decision:** Flutter (Dart) with OpenAPI-generated Dart types.
- **Consequences:**
  - One mobile engineering hire instead of two native teams.
  - Mobile container in CI is build-only; the runtime artifact is an App Store / Play Store binary.
  - Shared domain contracts generated from the same OpenAPI spec as web.
- **Note 2026-12-09:** shipped (auth with biometric unlock, requests, approvals, low-stock, delivery
  confirmation, push registration). The Dart client (`core/api/mobile_api_client.dart`) is written by
  hand against `specs/009-mobile-app-mvp/contracts/mobile.openapi.yaml`, not generated. There is no
  store-binary CI job: `mobile-build-size-check` only gates build size, and push sends are still a stub
  (no FCM/APNs credentials). The web PWA (ADR-030) does not replace this app; device features
  (camera capture, biometric unlock, push, the offline queue) stay here.

## ADR-003 — Database & Auth Platform: Supabase

- **Status:** Accepted
- **Context:** Need managed Postgres, Auth, Storage, and Realtime with minimal initial infrastructure work.
- **Options considered:** Self-managed PostgreSQL + custom Auth, Managed provider, Supabase.
- **Decision:** Supabase Postgres 17 with Auth, Storage, Realtime, and Row-Level Security.
- **Consequences:**
  - No hand-rolled auth in Phase 1.
  - Future path to self-managed Postgres remains available.
  - Python backend uses `supabase-py` 2.11.0; frontend uses `@supabase/supabase-js` ^2.105.

## ADR-004 — Document Intelligence: AWS Bedrock + Azure Document Intelligence

- **Status:** Accepted
- **Context:** Need template-free extraction from PDFs/images with a cost-controlled fallback.
- **Options considered:** Frontier VLM only, PaddleOCR/Tesseract, AWS Bedrock (Claude 3 Haiku) + Azure DI fallback.
- **Decision:** Primary extraction via AWS Bedrock (Claude 3 Haiku); fallback to Azure Document Intelligence for cost control and layout heuristics.
- **Consequences:**
  - Strict JSON schema with field-level confidence.
  - Structured inputs (Excel/CSV) bypass LLM calls.
  - Cost per document tracked; caching by document hash.
- **Note 2026-11-19:** the decision stands; the default Bedrock model is now Claude Haiku 4.5
  (`BEDROCK_MODEL_ID` in `services/extraction-worker`), not Claude 3 Haiku.
- **Note 2026-12-09:** hosted does not run Bedrock today. The only AWS key has been rejected since
  2026-09-08 (`UnrecognizedClientException`), so every real extraction since then went to Azure DI
  through the fallback (ADR-014). On 2026-12-07 the key was removed from the hosted extraction worker,
  which now runs `EXTRACTION_PROVIDER_MODE=azure_di` (owner decision, PPS-284). The code default is still
  `bedrock`. Bedrock stays the intended primary: switch back once a new key passes
  `aws sts get-caller-identity` (runbook §7.5).

## ADR-005 — Container Hosting: bunny.net Magic Containers

- **Status:** Accepted
- **Context:** Need managed containers with minimal ops headcount pre-scale.
- **Options considered:** Vercel, Fly.io, AWS ECS, bunny.net Magic Containers.
- **Decision:** bunny.net Magic Containers for Web FE (Nginx, port 80) and Backend (Uvicorn, port 8000); mobile CI produces store binaries.
- **Consequences:**
  - Containers share a network namespace; frontend uses `BACKEND_HOST=localhost`.
  - CI deploys via `BunnyWay/actions/container-update-image` with GHCR images.
  - Three path-filtered workflows: backend, frontend, mobile build.
- **Note 2026-11-19:** the workflows are now `ci`, `deploy-backend`, `deploy-frontend`,
  `deploy-extraction-worker`, `deploy-email-ingestion-worker`, `deploy-optimiser-worker`,
  `deploy-feedback-worker`, `docs-screenshots` and `mobile-build-size-check`. There is no mobile
  deploy workflow; `mobile-build-size-check` gates build size only.
- **Note 2026-12-09:** `e2e-durations-refresh` (PPS-229) refits the E2E shard manifest weekly and opens a
  PR. `deploy-frontend` waits until `/version.txt` serves the new build, then purges the bunny CDN
  (PPS-78).

## ADR-006 — Reverse Proxy: Nginx

- **Status:** Accepted
- **Context:** Angular SPA needs `/api/` proxy to backend, SPA fallback, and security headers.
- **Options considered:** Traefik, Caddy, Nginx.
- **Decision:** Nginx Alpine in the frontend container; config template injects `BACKEND_HOST` at runtime.
- **Consequences:**
  - SPA fallback with `try_files`.
  - Security headers (CSP, HSTS, X-Frame-Options, X-Content-Type-Options).
  - Gzip and cache control for CSS/index.html.
- **Note 2026-12-09:** `index.html`, `/version.txt` and `/assets/i18n/*.json` are served `no-store`, so
  a new build or translation key is never hidden by a cache. The CSP is strict (`script-src 'self'`, no
  inline script), and that has consequences for the build. Production builds don't inline critical CSS,
  because Angular's loader for it is an inline script that the CSP blocks, which left the global
  stylesheet print-only (PPS-307). CI checks the built `index.html` for anything the CSP would block
  (`scripts/ci/check_built_index.py`). ADR-030 adds the service-worker and manifest files to the
  `no-cache` set.

## ADR-007 — Schema Migrations: Versioned SQL + Supabase CLI

- **Status:** Accepted
- **Context:** Need auditable, reproducible schema evolution against Supabase Postgres.
- **Options considered:** SQLAlchemy + Alembic, versioned SQL files, Supabase CLI migrations.
- **Decision:** Application-managed versioned SQL files in `<project>-backend/migrations/`; Supabase CLI migrations for local dev.
- **Consequences:**
  - Explicit, reviewable migrations.
  - No runtime ORM dependency; backend uses `supabase-py` and Pydantic schemas.
- **Note 2026-11-19:** migrations live in `supabase/migrations/`, applied with
  `pnpm db:migrate` (Supabase CLI, then `pnpm db:check-privileges`); `apps/api/migrations/` is a
  pointer. The backend also talks to Postgres directly through psycopg 3
  (`procurepilot_api.db.connect`).

## ADR-008 — Monorepo Layout: Apps + Packages + Services

- **Status:** Accepted
- **Context:** Web, mobile, backend, shared types, and AI workers in one repo.
- **Options considered:** Separate repos per service, blueprint `formcraft-backend`/`formcraft-frontend` root directories.
- **Decision:** `apps/` (web, mobile, api), `packages/` (domain-types, ui, validation, i18n), `services/` (extraction, matching, optimiser), plus `ml/`, `infra/`, `.github/workflows/`.
- **Consequences:**
  - Shared types and validation generated from OpenAPI.
  - Turborepo + pnpm for JS; uv for Python.
  - CI path-filtered workflows keep builds fast.
- **Note 2026-11-19:** `packages/` holds `domain-types`, `ui`, `i18n` and `py-logging`; there is no
  `packages/validation`, and types are hand-written rather than generated from OpenAPI.
  `services/matching-worker` is a README placeholder (matching runs inside `apps/api`); the
  extraction worker and optimiser are real, separately deployed workers.

## ADR-009 — AI Evaluation Harness in CI

- **Status:** Accepted
- **Context:** Prevent silent regression on extraction and matching accuracy.
- **Options considered:** Manual QA only, periodic offline evals, CI gate on every model/prompt change.
- **Decision:** Versioned benchmark datasets; any model, prompt, or threshold change runs the eval suite; precision regression blocks merge.
- **Consequences:**
  - Quality of AI outputs is measurable and enforced.
  - Dataset grows continuously from review-queue corrections.
- **Note 2026-12-09:** not built as decided, because the data doesn't exist yet. CI runs
  `ml/evals/product_matching/run_eval.py` as a smoke gate that must report
  `not_validated_no_held_out_benchmark`. Calibration needs a labelled held-out set of 500+ confirmed
  human match decisions (`specs/004-matching-normalisation/research.md` R5/R10), and hosted has a
  handful. No precision gate blocks a merge yet. `ml/evals/quotation_extraction/` is a harness that is
  not run in CI. The harness never reports a metric it can't measure.

## ADR-010 — Recorded exception: proceeding to Phase 2 without a passed G1 gate

- **Status:** Accepted (exception, not a principle amendment)
- **Context:** The constitution's Development Workflow and Phase Discipline section states stage
  gates are binding — "Phase N+1 code MUST NOT be written until gate G(N-1) is passed and
  recorded" — and non-compliance blocks merge "unless an explicit, recorded exception is granted
  by the project owner." Phase 1 (chunks 4.1–4.6 / R1.0–R1.5) merged to `main` on 2026-08-22 (PR
  #2), completing Phase 1's engineering scope. The roadmap's G1 → Phase 2 exit criteria (§2.3) —
  matching precision and extraction accuracy targets met against the Phase 0 benchmark datasets,
  ≥10 verified savings, ≥8 paying customers on the self-serve product — are business/usage
  milestones that have not been independently evidenced anywhere in this repo.
- **Decision:** The project owner explicitly chose to proceed into Phase 2 build work on
  2026-08-22 without that evidence, overriding the gate rather than waiting for it. This is
  recorded here per the constitution's own exception-granting mechanism, not treated as the gate
  having been passed.
- **Consequences:**
  - `CLAUDE.md`'s Current phase section reflects this exception and Phase 2 as active.
  - The G1 exit criteria remain unmet; if usage data later contradicts the product assumptions
    Phase 2 is being built on (accuracy, retention, willingness to pay), that risk was knowingly
    accepted at this decision point, not discovered late.
  - Future phase transitions (G2 → Phase 3, G3 → Phase 4) still default to requiring their gates
    unless a similar explicit, recorded exception is granted.

## ADR-011 — Separate bunny.net App for Background Workers

- **Status:** Accepted
- **Context:** The extraction worker and Redis need to run alongside the API but should not
  share compute resources or restart cycles with the production app.
- **Options considered:** (a) Add worker + Redis containers to the production app — simplest
  but couples deployments and shares CPU/RAM. (b) Separate bunny.net app — independent scaling,
  isolated restarts, but requires cross-app networking. (c) External VPS — full control but
  more ops overhead.
- **Decision:** Separate bunny.net app (`procurepilot-workers`) with the extraction worker and
  Redis in a shared network namespace. The production app's backend connects to Redis via the
  workers app's Anycast IP.
- **Consequences:**
  - Worker deployments do not restart the API or frontend.
  - Cross-app communication uses bunny.net Anycast IPs, not DNS names.
  - A fourth GitHub secret (`BUNNY_WORKERS_APP_ID`) is required.
  - The `REDIS_URL` on the backend container differs from the worker's `REDIS_URL`
    (`<anycast-ip>:6379` vs `localhost:6379`).
- **Note 2026-11-19:** the workers app now also runs the email-ingestion, optimiser and feedback
  workers alongside shared Redis and the extraction worker, and is pinned to a single instance. The
  other API workers (export, webhook, offer-refresh, catalogue-refresh, digest, report, accounting
  and POS sync) are not deployed to bunny.net.

## ADR-012 — Responsive-First Web Design with Shared Breakpoints

- **Status:** Accepted
- **Context:** The web SPA must be usable on mobile, tablet, and desktop viewports. Many
  procurement users access the system from phones or tablets on the shop floor.
- **Decision:** A shared SCSS breakpoints mixin (`apps/web/src/styles/_breakpoints.scss`)
  defines three tiers: mobile (≤ 599px), tablet (600–959px), desktop (≥ 960px). CSS logical
  properties are mandatory for RTL support.
- **Consequences:**
  - Every component includes responsive adjustments via `@include bp.mobile { ... }`.
  - Layouts collapse gracefully: side-by-side → single column, reduced padding, condensed
    fonts.
  - No horizontal overflow on any viewport width.
  - RTL (Arabic) layout is a first-class citizen, not an afterthought.

## ADR-013 — Remote-Only Database (No Local DB Build)

- **Status:** Accepted
- **Context:** Supabase provides Postgres, Auth, Storage, and Realtime as a hosted service.
  Building and maintaining a local Postgres instance duplicates infrastructure that Supabase
  already manages.
- **Decision:** The application uses hosted Supabase exclusively. Local development uses the
  Supabase CLI (`supabase start`) for a local stack, or connects directly to the hosted
  project. Docker Compose does not include a Postgres service.
- **Consequences:**
  - Developers run `supabase start` instead of `docker compose up` for database services.
  - Migrations are the single source of truth for schema.
  - No database container to build, version, or maintain in Docker Compose.
  - Development requires internet access (for hosted project) or the Supabase CLI (for local).
- **Note 2026-12-09:** in practice, local development points at the hosted project and runs no local
  Supabase stack (`docs/operations/local-dev.md`). A migration that is not merged yet is tried on a
  throwaway Postgres. `supabase start` runs only in CI's E2E job.

## ADR-014 — Extraction Provider Fallback Chain

- **Status:** Accepted
- **Context:** The extraction worker supports multiple AI providers. Bedrock (Claude 3 Haiku)
  is the primary provider; Azure Document Intelligence is the fallback. Provider failures
  should not block extraction entirely.
- **Decision:** When `EXTRACTION_PROVIDER_MODE=bedrock`, the worker tries Bedrock first. If
  Bedrock throws any exception, it silently falls back to Azure DI. The provenance metadata
  records which provider actually performed the extraction.
- **Consequences:**
  - Extraction continues even when Bedrock credentials are misconfigured or the service is
    unavailable.
  - The fallback is silent — operators must check provenance metadata to know which provider
    ran. Monitoring should alert when `method != bedrock` despite the mode being `bedrock`.
  - The stub provider (`FakeExtractionProvider`) misleadingly sets `method: "bedrock"` in
    provenance — always verify `model_version` is not `stub-provider-v1`.
- **Note 2026-11-19:** the fallback is no longer silent: the worker logs
  `bedrock failed, falling back to azure_di` at `warning` with the traceback. The stub provider is
  selected only by `EXTRACTION_PROVIDER_MODE=stub` (CI e2e) and is never a fallback.
- **Amended 2026-12-07 (PPS-284):** a log line alone missed three months of fallbacks: a dead AWS key
  sent every real extraction to Azure DI from 2026-09-08 unnoticed. A fallback now stores a fixed
  reason code on the job (`extraction_job.fallback_reason`: the AWS error code, else the exception
  class; a check constraint keeps it an identifier). The warning logs only that code, with no
  traceback or message, which could quote the document. Runbook §7.5 has the read-only query. Hosted
  runs `azure_di` directly until a working key exists (ADR-004 note).

## ADR-015 — Structured JSON Logging with Trace IDs and Secret Redaction

- **Status:** Accepted
- **Context:** Container-based deployments write to stdout; structured logs are essential for
  filtering, correlation, and aggregation. Sensitive data (tokens, API keys) must never appear
  in log output.
- **Options considered:** (a) Plain text logging with grep. (b) Structured JSON with manual
  field construction. (c) Structured JSON via a custom `logging.Formatter` with middleware-
  injected trace IDs and automatic secret redaction.
- **Decision:** Option (c). A `JsonFormatter` in `shared/logging.py` emits one JSON object
  per log record to stdout. `TraceIdMiddleware` propagates or generates a UUID4 trace ID per
  request via `ContextVar`, included in every log record and every error response. A `redact()`
  function scrubs sensitive dict keys and string patterns before output.
- **Consequences:**
  - Every API log record is machine-parseable and carries a trace ID for request correlation.
  - Secrets are scrubbed automatically — no per-call redaction needed by module code.
  - Both the API and the extraction worker share the `procurepilot-logging` package,
    ensuring identical log format across all services.
  - Log level is configurable at deploy time via `API_LOG_LEVEL` without code changes.

## ADR-016 — G2 Stage Gate Evaluation & Transition to Phase 3

- **Status:** Accepted (recorded transition and evaluation)
- **Context:** Phase 2 ("Workflow Expansion", releases R2.0–R2.5) engineering scope completed with
  the close-out of Wave 18 (`012-reporting-hardening`). All technical gates passed in CI run
  `35146371910` with 1000 backend tests, 343 web unit tests, Playwright E2E suites, axe-core WCAG
  2.1 AA a11y across English and Arabic, and RLS tenant isolation all verified green. The roadmap's
  G2 exit criteria (§2.3) require ≥70% workflow-origination, mobile adoption target met, and ≥90%
  retention — business adoption metrics that depend on live multi-month pilot cohort usage.
- **Decision:** Formally record software completion of Phase 2 in `docs/quality/g2-stage-gate-evaluation.md`
  and authorize the engineering transition into Phase 3 ("Connected Procurement", starting with R3.0
  Automated Ingestion: email forwarding + WhatsApp capture), mirroring the precedent established by
  ADR-010 for Phase 1→Phase 2.
- **Consequences:**
  - `AGENTS.md` and `CLAUDE.md` updated to reflect Phase 2 complete and Phase 3 initiation.
  - Development may proceed into Phase 3 specification, architecture, and implementation.
  - Third-party penetration testing is scoped in `docs/operations/pentest-scope.md` and ready for
    external engagement prior to general commercial availability.

## ADR-017 — Grounded Procurement Analyst Retrieval Architecture

- **Status:** Accepted
- **Context:** R4.2 introduces the Grounded Procurement Analyst feature. To comply with Constitution Principle I (Evidence Over Assertion) and ensure deterministic, auditable answers, the system must separate question understanding (intent classification) from answer generation (factual content, numbers, and citations).
- **Decision:** Question understanding for R4.2 reuses the existing Bedrock/Claude provider pattern from ADR-004 (initial provider choice) and ADR-014 (fallback chain) — no new LLM provider was introduced. The language model in `intent.py`'s `BedrockIntentProvider` ONLY classifies the question into a category + entities (FR-005) — it never generates the answer's factual content, numbers, or citations; those come exclusively from `retrieval.py`'s deterministic pure functions.
- **Consequences:**
  - The feature provides retrieval-augmented question routing, not free generation.
  - The `IntentResult` Pydantic model enforces this at the boundary, ensuring no free text leaks through from the LLM.
  - Calculation and formatting logic inside `retrieval.py` guarantees replay-determinism (Constitution Principle II) and relies on explicit typed input objects passed by the caller.
- **Note 2026-12-09:** hosted runs the offline keyword stub for intent (`ANALYST_INTENT_PROVIDER_MODE`
  unset). The owner chose Bedrock with Claude Haiku 4.5, processed in the US (2026-12-06, PPS-275), and
  #708 shipped the account-free default model id and a 503 when the model is unavailable. The switch
  was reverted on 2026-12-07 because the only AWS key is dead (ADR-004 note). PPS-275 is blocked on a
  working key (runbook §7.10). On the stub, entities such as supplier names and dates are not parsed,
  and most Arabic questions are refused.

## ADR-018 — Reuse Mailgun for Outbound RFQ Dispatch

- **Status:** Accepted
- **Context:** R4.3 introduces outbound RFQ email dispatch. The inbound side of email ingestion already runs on Mailgun (via webhook security configured with `MAILGUN_SIGNING_KEY`). We need an email provider to dispatch these outbound RFQs. Introducing a second transactional email vendor just for outbound would duplicate domain verification and configuration complexity.
- **Decision:** Outbound RFQ dispatch reuses the Mailgun vendor relationship already established for inbound ingestion, rather than introducing a second transactional-email vendor. A thin outbound wrapper (`MailgunMailer`) will interact with the Mailgun Messages API using `MAILGUN_API_KEY` and `MAILGUN_SENDING_DOMAIN`. Note that `ingestion_email_provider` currently defaults to `"stub"` in this deployment; Mailgun is the chosen vendor via real webhook-verification code, but not yet a fully live-in-production inbound integration.
- **Consequences:**
  - One email vendor for both inbound and outbound routing.
  - Reduced DNS and credentials management overhead.
  - Mailgun send failures must leave the RFQ recipient in a `draft` status, never silently marking it as `sent`.
- **Note 2026-12-09:** both directions are live on hosted. Outbound uses `RFQ_MAILER_MODE=mailgun`. For
  inbound, `INGESTION_EMAIL_PROVIDER=mailgun` is set and a catch-all route
  posts to `/api/v1/webhooks/inbound-email` (`docs/quality/r4.3-release-evidence.md`, runbook §7.8).
  The «not yet live» caveat above no longer applies; the code defaults are still `stub`. Since PPS-242
  (2026-12-07), a domain-level Mailgun webhook posts Delivered and Permanent-fail events to
  `/api/v1/webhooks/mailgun/events`, and RFQ recipients show «Delivered» or «Bounced». A bounced
  recipient can't reply, so the guardrail stops waiting for it (ADR-019, PPS-244). The same mailer
  sends RFQ reminders (ADR-026), digests and the feedback digest.

## ADR-019 — Evaluate RFQ Auto-Preparation Guardrails at Match-Decision Time

- **Status:** Accepted
- **Context:** R4.3 evaluated auto-preparation guardrails inline in `process_inbound_email()`,
  immediately after a supplier's reply was captured. At that point the reply has no extracted
  lines and no product matches: extraction is asynchronous (the extraction worker), and matching
  only runs once a human has confirmed the quotation in Quotation Review (`status='reviewed'`).
  Every candidate therefore failed `all_lines_matched`, and guardrail-triggered auto-preparation
  could never fire on a real captured response. The R4.3 end-to-end test hid this by
  monkeypatching a pre-matched line into the capture call. Found during the T047 live hosted
  walkthrough.
- **Decision:**
  - Guardrails are evaluated when a `match_decision` is created — the only point at which a
    response's eligibility can actually change. Both decision paths (automatic acceptance and
    human resolution in Match Resolution) enqueue a `guardrail_eval` job on `ingestion_jobs` for
    quotations linked to an RFQ response; the standing email-ingestion worker evaluates it. The
    capture-time evaluation is removed.
  - Evaluation runs through the queue, not inline in the match-resolution request: the
    auto-preparation keeps acting as the guardrail's creator rather than the person resolving the
    match, a guardrail failure cannot break or slow match resolution, and failed evaluations retry.
  - **Settled response set:** a guardrail only fires once every captured response for the RFQ is
    settled — either terminal (refused/deleted) or reviewed with every line matched. Otherwise the
    first response a human happened to review could auto-prepare ahead of a cheaper response still
    in review, breaking FR-012's "single lowest-priced qualifying response".
  - **FR-014, conservative reading:** a guardrail only applies to responses captured after the
    guardrail was created.
  - **Human data review stays in the loop:** auto-preparation still requires a human-confirmed
    quotation. The guardrail saves the buyer the compare-and-prepare step, not the review step.
  - Pending responses block firing indefinitely in v1 (no response-window cutoff).
  - The RFQ row is locked for the duration of an evaluation, the prepare-request idempotency key
    stays deterministic per (tenant, RFQ, guardrail), and the price-history baseline excludes the
    candidate responses' own landed costs (which now exist by the time evaluation runs).
- **Consequences:**
  - Guardrail auto-preparation can fire on real captured responses; draft purchase requests still
    enter the unmodified human approval workflow (Constitution Principle III unchanged).
  - A response stuck in review delays auto-preparation for its whole RFQ. Revisit with real usage;
    a response-window cutoff (e.g. the RFQ's needed-by date) is the likely follow-on.
  - Fuller autonomy — auto-matching quotations whose extraction was fully high-confidence and
    reconciled, without human review — remains a separate, explicit product decision.
- **Amended 2026-12-03 (owner decision, PPS-148):** a guardrail converted the RFQ as soon as its replies
  were matched, and a converted RFQ can't be split (spec 024), so on a workspace with a guardrail the split
  was unreachable, and its saving with it (SAR 74 on SAR 4,137 in the round-1 re-walk). Decided: the
  guardrail **holds when a split is cheaper** (built 2026-12-07; see below). Before firing, it will compare the best single qualifying reply's landed
  total with the split, each RFQ line at its lowest landed cost across the settled replies, from the same
  `current_landed_cost` the Responses grid shows. If the split saves more than the guardrail's threshold,
  a new per-guardrail percentage of the best single total (proposed default 1%; empty means off), it
  will not fire. The RFQ stays open and Responses gives the reason next to «Split between suppliers». When
  any reply carries supplier terms (minimum order, delivery fee), the per-line comparison is unreliable and
  the hold is skipped. This follows the settled-response-set reasoning above: don't auto-prepare ahead of
  a cheaper option. Rejected: accepting the gap (weakens proven savings where automation is on), letting
  the guardrail prepare the split (more autonomy over money; spec 024 kept it out), and reopening an RFQ
  when its guardrail draft is withdrawn (breaks ADR-023's convert-once rule). Decided the same day, as a
  separate change (PPS-244): the guardrail will also wait until every recipient the RFQ was sent to has
  replied, or its needed-by date has passed. PPS-244 is the response-window cutoff the consequences above
  anticipated.
- **Amended 2026-12-07 (PPS-244, built):** a guardrail waits while any supplier the RFQ was emailed to
  (`rfq_recipient.status = 'sent'`) has not replied and the needed-by date has not passed. A failed send
  or a bounced email (PPS-242) can't be replied to, so neither is awaited; a manually added supplier has
  replied by definition. Responses explains the wait («Waiting for 1 of 2 suppliers to reply (needed by
  …)»). Nothing else re-evaluates on the needed-by date, so the email-ingestion worker sweeps hourly
  (`GUARDRAIL_DUE_SWEEP_INTERVAL_SECONDS`) and queues one `guardrail_eval` for each «responded» RFQ past
  its date with a supplier still unheard from; a recorded bounce also queues one, since it may be what
  the guardrail was waiting for. A request prepared after the needed-by date is required by today
  (preparation used the needed-by date as is, and a request can't be required by a past date); the
  Compare screen still disables manual preparation after the date, so in practice this is the
  guardrail's path. «Pending responses block firing indefinitely» above still holds for replies
  in review; the cutoff applies only to suppliers who never replied.
- **Amended 2026-12-07 (PPS-148, built):** `auto_preparation_guardrail.split_hold_threshold_pct`
  (`numeric(5,4)`, default `0.0100`, null is off; existing guardrails take the default) is the threshold.
  Only when exactly one guardrail would fire (two are ambiguous and neither prepares, so holding one
  would let the other fire alone) does the evaluation price the split: each RFQ product at its lowest
  landed cost across the replies «Split between suppliers» would use (`rfq_split_inputs`: the latest
  reviewed, fully matched reply per supplier; no hold when it would refuse, e.g. one supplier or mixed
  currencies), from `rfq_landed_costs` (the query the Responses grid reads, moved to
  `modules/rfq/landed_costs.py`), against the winning reply's own landed total. A saving strictly above
  the threshold's share of that total holds the guardrail with reason `split_cheaper`; Responses shows
  the saving and its share on the reply («Held: splitting between suppliers saves SAR 123 (72.4%) over this reply.») and
  a note above «Split between suppliers». No hold when supplier terms apply to any reply, the winner
  lacks a landed cost on a product, or the landed costs are in more than one currency: the comparison
  would be unreliable, so the guardrail fires as before. The split's own optimiser prices from each
  supplier's latest offer, so its result can differ slightly from the hold's reply-level estimate. A held RFQ stays open until a person splits or
  prepares it; nothing re-fires it on its own.

## ADR-020 — Quantities and Estimates Are in the Purchasing Unit (Pack), Not the Base Unit

- **Status:** Accepted (2026-10-17)
- **Context:** A demo walkthrough on the hosted tenant showed a 56,425 EGP request re-estimated to
  6,135.58 at submit. Request quantities are in packs (10 tins of 18 L), but the submit-time
  estimate came from `landed_cost.total_amount / normalised_base_quantity`, a price per litre or kg.
  Pack quantity × per-base price understated the total ~9×, so approval thresholds and budget
  checks saw the wrong amount. The estimate also ignored the RFQ response the request was prepared
  from and used another supplier's latest landed cost.
- **Decision:**
  - Quantities on requests, RFQs and purchase orders are in the product's **purchasing unit** (a
    pack: tin, sack, carton, or one kg for loose goods). Prices on those documents are **per pack**.
  - Base-unit conversion (`pack_count × unit_size`) is used only to normalise across suppliers
    (Smart Compare, Basket Split, price history). Those screens take quantity in packs and show the
    base-unit equivalent ("10 × 18 litre = 180 litre") before calling the base-unit APIs.
  - A request's line estimates are the per-pack prices of its source RFQ response
    (`purchase_request.source_rfq_response_id`) when it has one, else the latest landed cost per
    pack (`landed_cost.total_amount / landed_cost.quantity`). Submit and draft edits use the same
    rule, so submit never swaps the estimate the user saw for another supplier's.
  - Purchase-order prefill from a request carries the pack label and the per-pack estimate.
- **Consequences:** `estimated_unit_price` on request lines now means "per pack". Existing draft
  requests prepared before this change should be withdrawn and re-prepared. Pre-filling the PO
  supplier from the source response has since shipped (#112: the request carries its source supplier,
  and the order form pre-fills it).

## ADR-021 — VAT-Inclusive Quotes Keep Their Printed Prices; Orders and Savings Are Net + Tax

- **Status:** Accepted (2026-10-30, owner; PPS-122, PPS-128)
- **Context:** Saudi suppliers print prices that already include 15% VAT («الأسعار شاملة ضريبة
  القيمة المضافة 15%»). Extraction left line `vat_rate` empty, so the review screen showed no VAT,
  purchase orders carried tax 0, and Record outcome saved VAT-inclusive amounts as «Total paid excl.
  tax» (flow review R9, R17). The obvious fix, extracting `vat_rate = 0.15`, is wrong: landed-cost
  rule v1 adds VAT on top (`total = price × qty × (1 + r)`), so SAR 4,830 would become 5,554.50.
  The empty rate was the only thing keeping Saudi comparisons right.
- **Options considered:**
  1. Convert printed prices to net at extraction. Rejected: the stored quote would no longer match
     the document the reviewer sees, and every reviewer correction would need converting back.
  2. Store the rate and keep v1. Rejected: double-counts VAT.
  3. Keep printed prices, record the basis on the quote, and make the rule aware of it. Chosen.
- **Decision:**
  - `quotation.prices_include_vat` records the document's basis. Extraction sets it from an
    explicit statement («الأسعار شاملة ضريبة القيمة المضافة N%», «prices include VAT», «incl. VAT
    N%»). A total-row label alone counts only when the lines sum to the stated total. Lines take
    the document rate unless they print their own. The reviewer confirms or changes both: they are
    shown as flagged fields.
  - **Landed-cost rule v2** (`landed-cost-v2`): on a VAT-inclusive quote,
    `vat = gross × qty × r / (1 + r)` and `total = gross × qty + delivery − discount`. On an
    exclusive quote v2 equals v1. Rows already priced under v1 stay v1 (append-only, FR-016/017).
    Both versions put the landed total on the same basis (including VAT, delivery and discount).
    For that reason the latest offer per supplier is chosen across rule versions: the readers'
    `row_number()` window no longer partitions by `rule_version`, so a version bump never splits a
    supplier into two offers. A decision's cost is its latest landed_cost row: readers that list
    offers, price history or alert rows read the `current_landed_cost` view, so a decision with a
    v1 and a v2 row is counted once. The earlier row stays as evidence.
  - **Purchase orders are net + tax.** An order line priced from a VAT-inclusive quote gets
    net unit price = `gross / (1 + r)` rounded to 4 dp, and line tax = gross line total − net line
    total. The order total therefore equals the printed total exactly, with no cent drift.
  - **Savings compare net to net.** Record outcome pre-fills the order's net line totals (and since
    ADR-029, submitting an order records those same figures automatically). Quoted
    baselines use the landed total minus its VAT. The last-PO-price baseline uses the PO's net unit
    price (`saving-baseline-v4`).
- **Consequences:** Offers, Smart Compare and price history stay VAT-inclusive (landed cost);
  orders and savings are net. Existing VAT-inclusive data recorded before this decision (the
  «مطاعم رواق» demo quotes and PO-000001…PO-000009) needs a one-off correction, run with the
  owner's approval. The saving ledger rows already recorded are left as they are. A quote whose
  lines mix inclusive and exclusive prices is not modelled: the flag is per document.

## ADR-022 — Match Decisions Are Corrected by Supersession, Never Updated

- **Status:** Accepted (2026-10-29, spec 023 research R5; PPS-95)
- **Context:** `match_decision` is append-only and held one row per quotation line, with correction
  left to "a supersession model later". Spec 023 accepts an unambiguous RFQ fit automatically (owner
  decision Q1, 2026-10-28), so a wrong automatic match must be correctable. About 19 modules read
  decisions (offers, landed cost, savings, supplier IQ, alerts, analyst, request valuation, RFQ
  responses, the guardrail, the optimiser worker).
- **Options considered:**
  1. `superseded_at` on the old row. Rejected: it updates an outcome record (Constitution II).
  2. Delete and reinsert into a history table. Rejected: it destroys history and breaks the
     `landed_cost` cascade.
  3. A separate supersession table. Rejected: the database cannot enforce one current decision per
     line across two tables without triggers on both.
  4. An insert-only chain on `match_decision`. Chosen.
- **Decision:**
  - `match_decision.supersedes_decision_id` names the decision a correction replaces;
    `learned_from_decision_id` names the decision that taught the wording (the alias sweep).
  - The database enforces one chain per line with one head: unique nulls not distinct
    `(tenant_id, quotation_line_id, supersedes_decision_id)` and unique `(supersedes_decision_id)`,
    plus a trigger that requires the same line. Two concurrent corrections of one head are
    stopped by the unique index (`23505`).
  - The view `current_match_decision` (`security_invoker`) serves the heads. Readers that mean "the
    line's match" read the view; lookups by decision id and history read the table.
  - A correction inserts a new human decision, computes its landed cost (old rows stay as
    evidence), enqueues guardrail evaluation (ADR-019) and audits `matching.decision_corrected`.
  - A correction is refused (`409 line_on_purchase_request`) while a live purchase request is priced
    from the decision. `match_decision_live_request()` answers that for the caller's tenant whatever
    branch the caller can see.
- **Consequences:** Every new reader must choose the view or the table on purpose. A superseded
  decision's product attribution stops counting toward offers, supplier IQ and alerts. Corrections
  are blocked, not cascaded, once a request is priced from the decision: the buyer must withdraw it first.

## ADR-023 — An RFQ Split Is One Request Group with One Preparation Lock

- **Status:** Accepted (2026-10-28, spec 024 research R4, R5; PPS-96)
- **Context:** A basket split divides one RFQ between the suppliers who replied. Approval, budgets,
  purchase orders, notifications and the phone all hang off a per-request `approval_step`. An RFQ may
  be converted to requests once; the guardrail (ADR-019) prepares through the same path.
- **Options considered:**
  1. One `approval_step` on the group. Rejected: every consumer of a request's step (PO validation,
     budgets, mobile) would need a second path.
  2. Independent requests with no group. Rejected: nothing stops splitting an order below an approval
     threshold, and the buyer could approve half.
  3. A group of requests, each keeping its own step, decided together. Chosen.
- **Decision:**
  - `purchase_request_group` (one per RFQ, `unique (tenant_id, rfq_id)` as the database backstop)
    records the split's totals and saving as computed at preparation. Its state is the state of its
    requests. Each request names its group in `request_group_id`.
  - Preparation takes the same transaction advisory lock as single-request preparation
    (`rfq-prepare:{tenant}:{rfq}`) and the same status check, creates the group and its requests in
    one transaction, and calls `mark_rfq_converted` once. The guardrail goes through that lock too,
    so it cannot race a split.
  - Submit resolves one approver from the group's combined total and branch (the anti-splitting
    control) and creates one step per request, all with source `group_threshold_match` or
    `owner_fallback`. Approve, reject and withdraw run the existing per-request decision SQL for every
    request in one transaction, with one notification.
  - The single-request endpoints answer `409 part_of_split` for a request in a group.
  - A split result is compared with the quotations it was priced from; a stale one is refused.
- **Consequences:** An enabled guardrail prepares a single request as soon as every reply is matched
  and converts the RFQ, so the split cannot be prepared on that RFQ. That is by design in 024's edge
  cases (W2). Decided 2026-12-03 and built 2026-12-07: the guardrail holds back when a split is
  cheaper by more than its threshold (ADR-019 amendment, PPS-148).

## ADR-024 — The Requester Does Not Approve Their Own Request, Except a Sole Owner, Who Is Marked

- **Status:** Accepted (2026-11-03, owner decision on P-173 / PPS-167)
- **Context:** Routing (`resolve_approver`) picks the approver from the threshold rules, then the
  active delegation, then the owner. It never looks at who submitted the request, and
  `_require_assigned_approver_or_owner` lets an owner decide any step. A requester who is the
  matching approver, the delegate or the owner could therefore decide their own request, and
  nothing in the queue or the audit trail said so.
- **Options considered:**
  1. Leave routing alone and rely on policy. Rejected: nothing enforces it and nothing shows it.
  2. Change routing only. Rejected: the owner override would still let a requester decide their
     own request.
  3. Routing plus a decision-time rule, with a visible mark for the one case that cannot be avoided
     (a workspace with a single active owner). Chosen.
- **Decision:**
  - **Routing.** After the threshold rule and the delegation are resolved, a step is not assigned
    to the requester when someone else is eligible. A requester who is the matching approver is
    replaced by an active owner other than the requester (source `owner_fallback`). A delegate who
    is the requester is skipped and the step stays with the delegator. An owner who is the
    requester is replaced by another active owner. The same rule applies to a split, which is
    routed once for the group.
  - **Decision.** A member cannot approve or reject a request they submitted, through either the
    assigned-approver path or the owner override, unless they are the only active owner of the
    workspace (`403 self_decision_not_allowed`). The rule covers a split decision too.
  - **Mark.** A decision made by the requester is «self-approved». The mark is delivered in two
    steps: this change ships the audit mark (`self_approved: true`) and the derived `self_approval`
    flag in API responses (the requester is the assignee, or the decider); the queue and
    request-page display (and a dedicated message for the 403 reason in the clients) ship in the
    next web change tracked as P-173 part 2 (shipped in #496). No stored column is added: the flag is derived from the
    step and the request, so there is no migration, and row-level security is unchanged.
  - **Existing steps.** Pending steps created before this change keep their assignee. The
    decision rule applies to them, so a requester-assigned step is decided by another owner or
    approver unless the requester is the sole owner.
- **Acceptance:**
  - Submitting as the matching approver, as a delegate or as an owner assigns someone else when
    one exists, for a single request and for a split.
  - A sole owner's request is assigned to that owner, can be decided by them, and is marked.
  - A requester with another eligible approver gets `403 self_decision_not_allowed` on approve,
    reject and the split decisions; the other approver or owner can decide.
  - The audit event carries `self_approved: true` and API responses carry `self_approval: true`
    (the queue and request-page display, and dedicated client messaging for `self_decision_not_allowed`,
    ship in part 2); a decision by someone else carries no mark.
- **Consequences:** In a workspace with two owners, an owner's own requests go to the other owner.
  In a one-owner workspace nothing changes except the mark. The owner override still exists for
  requests the owner did not submit. The rule is application-layer routing and decision logic, so it
  is tested at the service and API level, not in the database; it makes no change to tenant
  isolation.

## ADR-025 — An Approved Request Stays «Approved» Until a Purchase Order Exists

- **Status:** Accepted (2026-11-04, owner decision on P-174 / PPS-168, confirmed 2026-11-03)
- **Context:** Approving a request sets `purchase_request.status` to `ordered` (chunk R2.3, spec 010
  R1), although no purchase order exists yet; creating a purchase order never touches the request.
  The request page therefore shows «Ordered» next to «Approved» and still offers «Create purchase
  order», the list shows «Ordered» for requests that have no order, and in Arabic the label reads as
  «requested». The `approved` value already exists in `purchase_request_status`, and the order code
  already accepts both `approved` and `ordered` as orderable.
- **Options considered:**
  1. Relabel «Ordered» in the clients while no order exists. Rejected: each client would derive the
     meaning separately and filters, the phone and exports would still disagree.
  2. Add a new status value. Rejected: `approved` is already in the enum.
  3. Use `approved` for approved requests and move to `ordered` when an order exists. Chosen.
- **Decision:**
  - A single, keyed or split approval sets the request to `approved`. The approval step still
    records `approved`; the request status now says the same.
  - A request becomes `ordered` when its first live purchase order (any status except cancelled)
    takes quantity from it, in the same transaction as the order change and under the existing
    request advisory locks. It returns to `approved` when its last live order is cancelled.
  - Unchanged: the orderable statuses (`approved`, `ordered`), delivery confirmation requiring
    `ordered`, committed-spend statuses, the approval step, notifications.
  - Withdrawal is allowed from `draft`, `submitted` and `approved`, and from `ordered` under the
    rules it has today. A rejected request stays terminal.
  - Clients show the request status as it is. «Create purchase order» is offered while the request is
    `approved`, and for a legacy `ordered` request that has no live order.
  - The Arabic label for `ordered` is reworded so it reads as «order placed», not «requested».
- **Legacy data:** No migration and no backfill. Requests already `ordered` without an order keep
  their status and still offer «Create purchase order» (the clients above). Moving them to `approved`
  is a one-off data change that touches existing rows of every tenant, including demo tenants, so it
  is left to an explicit operator decision and is not part of this change.
- **Consequences:** The status says what is true at every step. Order creation and cancellation now
  write the request status, so they must keep the request lock order they already use. Exports and
  reports that group by status will show `approved` for newly approved requests until an order exists.
  There is no schema change and nothing to apply to the hosted database.

## ADR-026 — RFQ Lifecycle: Expiry Is Derived, Cancel Is Terminal, Reminders Are Manual

- **Status:** Accepted (2026-11-02 audit P-142 / PPS-176; owner decisions 2026-11-03 to 2026-11-06)
- **Context:** An RFQ had a status `expired` that nothing set, no way to withdraw one, and no
  per-supplier reply state, so a sent RFQ whose needed-by date had passed still read «Sent» and a
  supplier that had not answered looked the same as one that had.
- **Options considered:**
  1. A scheduled job that writes `expired`. Rejected: a second writer of the status, a lag between
     the date passing and the row changing, and nothing to run it on demand in tests.
  2. «Close» as a soft state that can be reopened. Rejected by the owner: «Cancel» says what happens
     (nothing more is sent or prepared) and a reopen path would need its own rules.
  3. Scheduled or automatic reminders. Rejected by the owner: a message to a supplier is always a
     person's click (constitution: no autonomous purchasing, automation prepares and a human acts).
- **Decision:**
  - **Expiry is derived at read time.** The stored status stays `sent`; readers use the one SQL
    fragment `_EFFECTIVE_STATUS_SQL` (`sent` with `needed_by_date < current_date` reads as `expired`).
    `lock_rfq_for_preparation` returns the effective status, so prepare, split and the guardrail
    path refuse an expired RFQ. Nothing writes `expired`.
  - **Cancel is terminal.** `cancel_rfq(uuid)` (SECURITY DEFINER, pinned search path) sets `cancelled`
    and `cancelled_at` for a draft, sent or responded RFQ, by an active owner or by the creating
    buyer. It emails nobody; lines, recipients and received replies stay. Nothing can be sent, split
    or prepared from a cancelled RFQ. A converted or already cancelled RFQ cannot be cancelled.
  - **Owner can act.** An owner may send, retry and cancel a buyer's RFQ (`rfq_update` and
    `rfq_recipient_update` admit the owner); a buyer acts on RFQs they created.
  - **Per-supplier reply state.** Each recipient shows awaiting, replied or no reply; the list shows
    the count of replies. ADR-028 adds a fourth state, «Added manually», for a supplier added by linking
    an uploaded quotation.
  - **Reminders are manual, per supplier, and bounded.** An owner, or a buyer on their own RFQ, may
    remind a supplier only while the RFQ is open (effective status `sent` or `responded`, needed-by
    date not passed), the send succeeded, there is no reply, at least 24 hours have passed since
    the RFQ was sent, 24 hours since the last reminder, and fewer than two reminders were sent. The
    first failing rule is reported, in that order: `rfq_not_open`, `not_delivered`, `replied`,
    `too_early`, `cooldown`, `limit_reached`. The person sees the exact email first; the send writes
    an `rfq.reminder_sent` audit event and updates `reminder_count` / `last_reminder_at` in one
    transaction; the subject is «Re: » plus the RFQ email's subject so mail clients group it, and
    the message carries `In-Reply-To` / `References` of the original.
  - **Send-then-commit is accepted.** The reminder email is sent before its counters commit. A crash
    in that gap can allow one duplicate reminder; the owner chose to keep this (option A, 2026-11-06)
    over record-then-send with compensation.
- **Consequences:** The status a reader sees depends on the date, so every reader must use the shared
  fragment and a stored `sent` is not by itself «open». `rfq.status` has one more value
  (`cancelled`) that exports and reports must handle. Reminders add two columns to `rfq_recipient`
  and one audit action; the rules above are enforced in the API, not by the database.

## ADR-027 — Platform-Operator Access to Feedback Is a Narrow, Audited Cross-Workspace Exception

- **Status:** Accepted. Owner approval 2026-11-18 (spec `025-user-feedback`, PPS-223 / P-197); shipped
  in wave 1, PR #590.
- **Context:** The ProcurePilot team must read pilot feedback from every workspace and move it through
  new, reviewed and resolved. Constitution Principle V says a user of workspace A cannot read workspace
  B's data, and Principle IV says an insight surface must carry an action. Governance allows a justified,
  owner-approved deviation recorded in a plan or ADR; this is that record. On 2026-11-18 the owner
  approved both deviations below as recorded exceptions, with no constitution amendment.
- **Decision:**
  - **Operator identity.** An operator is an existing workspace member (the JWT parser requires a
    tenant claim) who also has a live row in `platform_operator` (`20261118000200`). The table has RLS
    enabled and forced, no client policy and no client grant; only `service_role` touches it, and rows
    are written only by `workers/platform_operator_cli.py` (`grant`, `revoke`, `list`). There is no
    grant UI.
  - **Live check, every request.** `is_platform_operator()` (SECURITY DEFINER, pinned `search_path`)
    returns whether the JWT `sub` has a row with `revoked_at is null`. The API dependency
    `current_operator` (`modules/auth/operator.py`) calls it on each request, so a revoke takes effect
    on the next request; a non-operator gets the plain 404 of an unknown route. The `platform_operator`
    token claim stamped by the auth hook (`20261118000700`) is a navigation hint only: neither the API
    nor any policy reads it, and dropping that migration changes nobody's access.
  - **Narrow policies, not service role.** Operators reach data only through `feedback_select_operator`
    and `feedback_update_operator` on `feedback_submission` and the operator branch of
    `feedback_attachment_select`. Operator requests run on the same direct-connection-with-claims path
    as members (`set local role authenticated`), never as `service_role`, so a bug in an operator route
    cannot read quotations, orders or any other table. The one service-role call is signing a storage
    URL, after the attachment row check has passed.
  - **Three definer functions, nothing wider.** `feedback_operator_labels(uuid)` is the operators' only
    read of `labels`; `operator_tenant_names(uuid[])` (`20261118000600`) returns workspace display names,
    and no other `tenant` column, for the ids asked about; `operator_digest_preference()` /
    `set_operator_digest_preference()` touch the caller's own `platform_operator` row. Each returns
    nothing (null or zero rows) to a non-operator or a revoked one.
  - **Labels are internal.** The `authenticated` role's `SELECT` on `feedback_submission` is
    column-level and omits `labels`, so no tenant JWT can read them, PostgREST included. Tenant-facing
    API models have no labels field and audit targets carry label counts, not labels.
  - **Status and labels only, forward only.** The update grant is column-level (`status`, `labels`,
    `status_changed_at`, `status_changed_by`), and the `feedback_submission_guard` trigger allows only
    `new -> reviewed -> resolved` or `new -> resolved`, refuses any other column change, and writes
    `status_changed_at` / `status_changed_by` itself. It applies to every role, `service_role` included.
    The API pre-checks the same table and answers 409 `feedback.invalid_transition`. Backward moves are
    refused because they would reopen the submitter's withdrawal.
  - **Audit on operator reads as well as writes.** Every operator list request writes one aggregate
    `feedback.operator_listed` event (filters and result count, no tenant); every detail view, attachment
    URL, status change and label change writes an event tagged with the submission's own workspace
    (`feedback.operator_viewed`, `…_attachment_url_issued`, `…_status_changed`, `…_labels_changed`).
    Events are written before data is returned or before the change commits, so a failed audit write
    means the operator saw or changed nothing. Grant and revoke are audited by the CLI in the same
    transaction. Events filed under another workspace name the operator by email with a null
    `actor_membership_id`; the owner's workspace can read them, which makes operator access visible to
    the tenant.
  - **Owner inbox (Principle IV).** The workspace owner's inbox is read-only. It is a support surface that
    surfaces no derived value, saving or recommendation; the triage view carries the actions.
- **Rejected:** a tenant-owner-only inbox (never reaches the team); `service_role` in operator routes
  (blast radius is every table); a JWT claim as the authority (cannot be revoked before the token expires);
  hiding labels only in the API response model (a tenant JWT could still read the column directly);
  owners triaging their own feedback (a second status authority for a ProcurePilot-internal queue); a
  separate database or service for feedback (a second deployable, against Principle VI).
- **Consequences:** `platform_operator`, its CLI and the operator digest in `workers/feedback_worker.py`
  are new operational surface; the first operators are granted by an ops step after migrations.
  Operators without a workspace membership are not supported in v1. Isolation tests cover the operator
  cases (`tests/integration/test_feedback_isolation.py`, `test_feedback_operator.py`): reads across
  workspaces, forward-only status, no other column, no access once revoked, no reach into other tables.
  Any later table an operator should see needs its own policy and a new ADR, not a wider function.
  Flutter mobile is out of scope for v1.
- **Amended 2026-11-20 (migration `20261120000100`, debate-review of the merged feature):** the
  feedback tables were reachable as `authenticated`, which is also the role PostgREST uses, so an
  operator's or member's own token could read, triage or insert directly and skip the API's audit
  events, cooldown and server timestamps. The feedback grants, policies and operator read helpers
  (`feedback_operator_labels`, `operator_tenant_names`) now belong to `feedback_app`, a member of
  `authenticated` that only the API's `DATABASE_URL` connection can become (`set local role
  feedback_app`; never granted to `authenticator`). "Every operator read and change is audited" now
  holds for every path, not just the API's. The same migration binds attachment paths to their own
  submission, requires live membership for own-feedback access, and forces `created_at` to the
  database's time; the member service writes its audit events on the submission's own transaction.

## ADR-028 — A Member Links a Quotation to Its RFQ Only Through Definer Functions

- **Status:** Accepted (2026-12-03, spec 026 / PPS-246; owner decisions 2026-12-03)
- **Context:** An RFQ reply (`rfq_response`) was created only by the ingestion worker, as
  `service_role`, when an inbound email threaded onto an RFQ recipient's message. Client writes on
  `rfq_response` were revoked on purpose (20261018000009). A quote that reached the buyer outside the
  thread — a WhatsApp photo, a PDF forwarded from their own inbox — could be uploaded and reviewed,
  but never became one of the RFQ's replies: it was left out of Responses, RFQ-aware matching
  (spec 023), the guardrail (ADR-019) and the split (spec 024), and the supplier still read as
  "no reply". Recipient insert and delete are creator-only under RLS, so an owner couldn't add a
  supplier to a buyer's RFQ either.
- **Options considered:**
  1. An insert policy with `WITH CHECK` on `rfq_response`. Rejected: a client could then insert a
     reply for any quotation it can see, and the recipient and RFQ-status side effects would rest on
     the API.
  2. `service_role` writes from the API. Rejected: tenancy belongs in the database (constitution V);
     a request running as `service_role` bypasses RLS.
  3. A boolean `added_manually` beside status `sent` for a supplier added by a link. Rejected: `sent`
     would then be false, and every reader of `sent` (reminders, delivered counts) would need a
     second check.
- **Decision:**
  - **Two SECURITY DEFINER functions are the only member write path:** `link_quotation_to_rfq` and
    `unlink_quotation_from_rfq` (migration 20261203100000), with a pinned search path and the
    caller's tenant on every table they touch. Callers: an active owner, or the buyer who created
    the RFQ (the cancel and reminder rule, ADR-026). Each takes the RFQ's preparation lock
    (`rfq-prepare:<tenant>:<rfq>`), so a link can't interleave with prepare, split or cancel.
  - **A reply records how it arrived:** `rfq_response.source` is `email_thread` or `member_link`,
    with `linked_by_membership_id` for a member link. Only member links can be moved or removed, and
    only while the quotation is in review; after authorize the link is fixed, because matching has
    run against that RFQ (re-linking would need supersession, ADR-022). A supplier change on a
    member-linked quote removes the link; on an emailed reply it is refused (the thread fixes the
    supplier; owner, 2026-12-03).
  - **Linkable RFQs:** stored status `sent` or `responded`, including past the needed-by date (a late
    emailed reply is accepted too). Draft, converted and cancelled RFQs are refused.
  - **A supplier the RFQ wasn't sent to** becomes a recipient with status `manual`: never emailed,
    never reminded. Send (draft/failed only) and reminders (`sent` only) skip it with no code change.
    The client recipient policies refuse to create, change or remove a `manual` row; unlinking the
    last reply removes it.
  - **One RFQ per quotation:** unique `(tenant_id, quotation_id)` on `rfq_response`.
  - **The functions write their own side effects**, in the same transaction:
    `rfq.response_linked`, `rfq.response_unlinked` and `rfq.recipient_added_manually`, and, when a
    reply leaves an RFQ, a guardrail re-evaluation job for it (the job carries the RFQ; the worker
    checks it against the job's tenant). They are exposed to members, so a direct call skips
    nothing, and nothing is left to do after commit. A repeated link to the same RFQ changes and
    writes nothing.
  - **Ordering:** each function locks the quotation row first, then the RFQ's preparation lock and
    row lock, so it runs after (and sees) another link of the same quotation, the quotation's
    confirmation, a prepare, a split or `cancel_rfq`.
  - **Client guards on what a reply hangs on:** a recipient's tenant, RFQ and supplier can't be
    changed, and a recipient or an RFQ with a reply can't be deleted, by a client role. This also
    closes the same gap for emailed replies, which a creator could delete or re-point before.
  - **Keyed retries (20261203130000):** `PUT`/`DELETE /quotations/{id}/rfq-link` pass their
    `Idempotency-Key` to keyed overloads of the two functions, which keep each key's first result in
    `rfq_link_request` (RLS forced, no client grant) and return it on a replay without changing
    anything, so a delayed retry can't move a link back or remove a newer one. A key reused for
    another action, quotation or RFQ is refused (`idempotency_key_reused`), and the caller's role is
    checked before a replay.
  - **A supplier correction unlinks (20261203130000):** a `BEFORE UPDATE OF supplier_id` trigger on
    `quotation` removes a member link with the change (audit `rfq.response_unlinked`,
    `reason: supplier_changed`, and a guardrail re-evaluation) and refuses the change for an emailed
    reply (`supplier_fixed_by_rfq_reply`), a link a request uses (`link_in_use`), an authorized
    quotation (`quotation_not_editable`) and a member who may not act on the RFQ (`link_not_yours`):
    the rules of `unlink_quotation_from_rfq`.
- **Consequences:** a linked reply behaves like an emailed one everywhere downstream with no reader
  changes. `rfq_recipient.status` has a fourth value that RFQ screens must show («Added manually»).
  The functions bypass RLS like every definer here (20260915000005), so their tenant pinning is
  covered by isolation tests (`test_rfq_link.py`, `test_rfq_isolation.py`).

## ADR-029 — A Submitted Purchase Order Records Its Savings; Cancelling or Withdrawing Reverses Them

- **Status:** Accepted (2026-12-03, owner decisions on PPS-103 item 2 and PPS-247)
- **Context:** A saving was recorded only when someone used «Record outcome» on a purchase order, so
  every order nobody recorded was missing from the ledger and from the savings figure the product is
  judged on (round-1 UX audit R1-M12). Recording on submit ran into three rules: a withdraw (submitted
  → draft) was refused whenever a purchase record existed for the order; a unique index allowed one
  purchase record per order line, ever; and `saving_record` is pending or verified, with no way to
  take a saving back. Outcome history is append-only (Constitution II).
- **Options considered:**
  1. Record on full receipt. Rejected: savings appear days later and partial receipts need a rule.
  2. Keep it manual and prompt for it after submit. Rejected: the ledger still misses what people skip.
  3. A `voided` status on `saving_record`. Rejected: it updates an outcome record, and a verified
     saving could not be voided, so cancelling an order with one would have to be refused.
  4. Record on submit; reverse with an append-only `saving_reversal` row. Chosen.
- **Decision:**
  - Submitting a purchase order records, in the same transaction, one purchase record and one
    **pending** saving per line that has a product and a quantity, computed exactly as «Record outcome»
    pre-fills it (net prices, ADR-021; `saving-baseline-v4`, excluding this order). `recorded_by` is the
    submitter and `purchase_record.recording_source` is `order_submitted`. Verifying stays a human step
    (Constitution III).
  - `saving_reversal` holds at most one row per saving, with a reason (`order_cancelled`,
    `order_withdrawn`), the order, who and when. No role may update, delete or truncate it. It is
    written by a trigger on the order's status change, so cancelling or withdrawing reverses the
    savings whichever path makes the change, the API or a direct write through the database API. A
    member inserting one directly is held to the same rule: the order is already cancelled, or back
    in draft with the saving automatic and pending. A reversed saving can't be verified.
  - An automatic record carries the order date as `ordered_at` and the source request line's landed
    cost, so bill matching dates it by the order. Reports, exports and digests attribute a purchase
    to the branch of the request its own order line came from (else, as before, the newest request
    priced from its compared offer), and filter by that one branch.
  - Cancelling an order reverses every current saving on its lines, pending or verified. Withdrawing
    reverses only automatic pending ones; a manual or verified saving, a confirmation or a receipt
    still blocks the withdraw. A re-submitted order records afresh: the database now allows one
    **current** purchase record per order line (trigger, serialised per line), not one ever. Editing
    the withdrawn draft replaces its lines, which clears the reversed records' line link.
  - Withdraw and cancel lock the order's current savings before deciding, and verification takes
    the same row lock; recording an outcome by hand holds the order header. So a saving can't be
    verified, reversed or recorded against an order that is changing state at the same moment.
  - Purchase records are written only by owner or buyer, on a line only once its order is submitted,
    and never updated or deleted by a client. Before, any member could write, change or delete one.
  - The views `current_saving_record` and `current_purchase_record` (`security_invoker`) serve what
    still counts. The ledger, digests, exports and reports, the analyst, supplier scorecards, alerts
    and bill matching read them; a saving's evidence page and history read the tables.
  - `savings.order_savings_recorded` and `savings.order_savings_reversed` are audited against the order.
  - The analyst and Supplier IQ's savings contribution count verified savings only (the delta, never
    the amount paid).
  - Supplier IQ's fulfilment and quality metrics and the supplier dispute alert score only purchases
    with a known delivery outcome. An `ordered` purchase, which is what submitting records, is an open
    order, not a failed delivery. Spend still counts it.
- **Consequences:** Every reader of savings or purchases must choose the view or the table on purpose,
  as with ADR-022. Orders submitted before this shipped are not backfilled. A short delivery leaves
  the saving as submitted until someone corrects it through «Record outcome» (PPS-250, amendment
  below). New orders don't move the delivery score until PPS-251 scores
  delivery from receipts. Owners and buyers can still submit an order directly through the database
  API, which records no savings (PPS-252), and a supplier bill matched to a purchase that is later
  reversed keeps its match (PPS-253, amendment below). A reversed saving's evidence page offered Verify
  until PPS-254; it now shows the reversal (reason, date, order, and for a correction the saving that
  replaced it).
- **Amended 2026-12-03 (PPS-252):** the ledger tables are written only by the API. The new role
  `ledger_app` holds the writes on `purchase_order`, `purchase_order_line`, `purchase_record`,
  `saving_record` and `saving_reversal`. It is a member of `authenticated`, so every policy and trigger
  applies to it unchanged, and it is never granted to `authenticator`, so no token can reach it (the
  ADR-027 pattern, as `feedback_app` and `ingestion_app`). The orders service's transaction runs as
  `ledger_app`; the savings service switches to it for «Record outcome» and verify (their row locks need
  UPDATE) and back. It ships in two steps so no running API loses its writes: migration
  `20261203170000` only adds the role and its grants, and the API switches to it in the same release;
  `20261203180000` then revokes INSERT, UPDATE and DELETE on those tables from `authenticated`, the
  role a member's own token gets against PostgREST, once every running API writes as `ledger_app`.
  That second step closes the direct-write gaps above: a direct submit, cancel or withdraw, a forged
  `recording_source`, a purchase without its saving, and the races between direct writes and the API.
  Rejected: definer functions for every write (sound, but about ten functions and both services rebuilt
  around them) and a transaction flag a trigger checks (any caller that can run SQL could set it).
  `check_privileges.py` (check 11) fails when a client role can write these tables or is a member of
  `ledger_app`.
- **Amended 2026-12-05 (PPS-265):** the order evidence follows: a member's `supplier_confirmation`,
  `delivery_receipt` and their lines are inserted only through the API, as `ledger_app` (migration
  `20261205100000`); `service_role` keeps its INSERT for server-side jobs. A direct one, from a member's
  own token, skipped the order's status progress and the audit that the API writes with it (accounting
  sync runs the three-way match on stored evidence later either way), and still blocked a withdraw or an
  edit of the draft's lines. The API already wrote them as `ledger_app`, so one migration grants and
  revokes together. Check 11 covers the four tables.
- **Amended 2026-12-03 (PPS-250):** an automatic saving can be corrected while it is pending.
  «Record outcome» on such a line (the prefill marks it `correction`) names the saving it replaces
  (`corrects_saving_id`), appends a `saving_reversal` with reason `corrected` and records the entered
  figures as a new **manual** purchase record and pending saving, in one transaction; the original
  stays in the history, unchanged, and the ledger counts the line once. The service takes the
  saving's row lock (as verify, withdraw and cancel do) and decides after it: when the line's
  automatic pending saving is no longer the one named (verified, reversed, or replaced by a withdraw
  and resubmit since the form opened) it refuses with `saving_changed`. An outcome that names no
  saving still finds the line already recorded. A verified saving, or a manual one, can't be
  corrected this way. The insert policy allows
  `corrected` only on an order submitted or later and not cancelled, for an automatic pending saving
  recorded from that order's lines (migration `20261203190000`). The corrected saving is manual, so
  it blocks a withdraw; cancelling reverses it like any other. `savings.saving_corrected` is audited
  against the order. A supplier bill already matched to the corrected purchase keeps that match, as
  after a cancel; PPS-253 covers both.
- **Amended 2026-12-04 (PPS-253):** a supplier bill matches the **purchase order**, not one of its
  purchase records. A bill is the supplier's total for the whole order, tax included (QuickBooks
  `TotalAmt`, Xero `Total`), while this ADR records one purchase per line, net of tax, so a bill could
  only ever match a single-line untaxed order. `purchase_bill_match` now links a bill to exactly one of
  a `purchase_order` (compared on its `total_amount`, which is the sum of its lines' gross totals) or a
  `purchase_record` recorded without an order; one match per order (migration `20261204100000`).
  The matcher offers sent, uncancelled orders with no match on the order or on any of its records,
  plus order-less records; the 14-day window uses the order date. Reconciliation flags an old
  unmatched order once, not once per line, and checks a matched bill against the order's total.
  Cancelling an order, or withdrawing it to draft, deletes its bill matches, including a line-level
  one made before this change, in the same trigger-driven way as the savings reversal, and audits
  `accounting.bill_match_ended` with what the match linked; the bill is unmatched and can match again
  on the next sync. A correction (PPS-250) leaves the order's match alone: the order and its total
  still stand. A match is refused for a void bill or an order not open for billing, and it waits
  for an order status change in flight (a share lock on the order), so a cancel can't miss a match
  made at the same moment. A bill the provider voids ends its automatic match (`bill_voided`).
  Automatic matches are created and deleted only by the sync worker's session (no `member_role`
  claim); before, a member's own token could create one, hiding the order from reconciliation, or
  delete one with no audit (PPS-260 covers policies that trust the token's claims). Rejected: a status column on the match (the table is superseded by insert-then-delete,
  never updated) and matching the order's net total (a bill always carries the tax). Existing
  line-level matches stay as they are.
- **Amended 2026-12-05 (PPS-251):** delivery is scored from what arrived, not from «Record outcome».
  An order earns the share of its ordered quantity received by its expected date (delivery
  receipts), averaged over its lines, each line capped at 1; a receipt after that date counts as not
  received, and a receipt dated after today doesn't count yet. An order is scored once it is due or
  fully received by receipts dated today or earlier, whatever its status (a later-dated receipt can
  already have made it received or closed); cancelled and draft orders are not. An order with no
  receipts keeps the outcomes recorded by hand on its lines (orders from before this ADR), whatever
  its status or date; a purchase recorded by hand outside any order keeps its recorded outcome. An
  order belongs to a window when it was placed, was due or had a receipt in it, or an outcome on one
  of its lines was recorded in it; then all its receipts and its lines' current outcomes up to the
  window end count. Orders, receipts and outcomes are read in one statement (one snapshot), and the
  scorecard's evidence names each order with the receipt lines or purchase records its score came
  from. The scorecard scores as of its window end. Supplier IQ's fulfilment rate and quality sample,
  and the supplier dispute alert, all count this set (`offers/delivery_scoring.py`): a delivery is
  disputed once if its outcome, or one recorded on any of its order's lines, is `disputed`, so the
  dispute rate can't pass 100%. Scorecard rule `supplier-scorecard-v1.1`.

## ADR-030 — The Web App Is an Installable PWA That Caches the App Shell, Never Workspace Data

- **Status:** Accepted (2026-12-09, owner requirement: «the web app must support PWA»). Not built yet:
  PPS-309 (P-280).
- **Context:** Buyers, approvers and branch managers use ProcurePilot from phones and tablets as much as
  from desks (ADR-012). The Flutter app (ADR-002) covers the device features, but not everyone installs
  it, and the web app is the only client for most screens: compare, RFQs, orders, reports and settings.
  Today the web app can't be installed and has no update or offline behaviour of its own. A deploy can
  leave an open tab on missing chunks; PPS-301 only recovers from that by reloading. Several existing
  rules constrain the design. Tenant data must never leak across sessions or devices (constitution V).
  Tokens live in `localStorage`, and tabs coordinate who is signed in (PPS-269, PPS-270). nginx serves
  `index.html` and the i18n catalogues `no-store` (ADR-006). The CSP allows `'self'` scripts only. The
  bunny CDN is purged after each frontend deploy (PPS-78).
- **Options considered:**
  1. Leave the web app as a plain SPA and point phone users at Flutter. Rejected by the owner.
  2. A hand-written service worker or Workbox. Rejected: a second build pipeline beside `@angular/build`,
     and update handling we would write and test ourselves.
  3. `@angular/service-worker` (ngsw) with a web app manifest. Chosen: it ships with Angular 22, versions
     the cache from the build's hashed files, and exposes updates through `SwUpdate`.
- **Decision:**
  - **Installable.** `manifest.webmanifest` with name and short name «ProcurePilot», `start_url` and
    `scope` `/`, `display: standalone`, theme and background colours from the Ledger tokens, and icons
    from `docs/brand/logo` (the app icon at 192 and 512 px, plus a maskable 512; the brand README already
    lists them for PWA use). `index.html` links the manifest and a `theme-color` meta. The manifest has
    no language of its own (`dir: auto`); the app keeps choosing en or ar at run time.
  - **The service worker caches the app shell only.** `index.html` and the hashed JS, CSS, fonts and
    images are prefetched or loaded lazily per ngsw version. **No `/api/` response and no Supabase call
    is ever cached** (no data group matches them). The reason is that tenant data must not outlive the
    session that read it or show to the next person on a shared device, and a cached price or status
    would break the evidence rules. `assets/i18n/*.json` is a `freshness` data group (network first,
    cache only when offline), so a new key is never hidden, the same intent as nginx's `no-store`.
  - **Offline means a clear message, not offline work.** When there is no network, the shell loads and
    data screens say the app is offline (en + ar). No writes are queued on web. The offline queue stays
    in the Flutter app, where it was designed with idempotency keys.
  - **Updates are announced, not forced.** Registration waits until the app is stable
    (`registerWhenStable:30000`) and is off in dev builds. When `SwUpdate` reports a ready version, the
    shell offers «A new version is available» with Reload, and never reloads on its own, so an unsaved
    form is never lost. An `unrecoverable` state reloads. PPS-301's chunk-load recovery stays for the
    first visit and for browsers without a service worker.
  - **Served fresh.** nginx serves `ngsw-worker.js`, `ngsw.json`, `safety-worker.js` and
    `manifest.webmanifest` with `no-cache` and the manifest as `application/manifest+json`, and the
    deploy's CDN purge covers them. The CSP needs no new source: `worker-src` and `manifest-src` fall
    back to `'self'`. The service worker must stay same-origin, with no inline registration script.
  - **Sign-out and session rules are unchanged.** The worker holds no tokens and no data, so it needs
    no clearing on sign-out. An installed window shares `localStorage` with the browser's tabs, so
    PPS-269 and PPS-270's cross-tab session rules apply to it as to a tab. On iOS, the installed app has
    its own storage, so the user signs in once more after installing.
  - **Kill switch.** If a bad worker ships, deploying Angular's `safety-worker.js` as `ngsw-worker.js`
    unregisters it on the next visit. The runbook will document this.
- **Out of scope:** web push (mobile push is still a stub, ADR-002 note), offline data or writes on web,
  background sync, and app-store listing of the PWA.
- **Consequences:**
  - The blueprint (§3, §8, §11, §15) and the runbook gain the service-worker files, their caching and
    the kill switch.
  - Every frontend deploy is picked up by installed clients through the update prompt. A client can run
    the previous version until it reloads, so the API must keep accepting the previous frontend for a
    deploy cycle. That is already true for open tabs.
  - E2E runs against `ng serve`, where the worker is off. PWA behaviour is therefore tested against a
    production build behind the real nginx config: it registers, is installable, serves the shell
    offline, caches nothing under `/api/`, and picks up a new build. The production-build CI check
    (`check_built_index.py`) also asserts that `ngsw.json` and the manifest exist. Other E2E specs and
    the docs-screenshot capture block service workers, so a cached shell can't skew them.
  - The update and offline notices are user-facing strings in `packages/i18n`, and they pass axe like
    every other screen.
