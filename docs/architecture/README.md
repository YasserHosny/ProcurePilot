# Architecture

> Design documents and flow diagrams for ProcurePilot. The code and `specs/` win where they disagree.

---

## Documents

- [`tech-stack-blueprint.md`](tech-stack-blueprint.md) — Technologies, versions and repository structure.
- [`adrs.md`](adrs.md) — Architecture Decision Records and their rationale.
- [`engineering-spec.md`](engineering-spec.md) — Low-level design: service boundaries, API patterns, data layer, security model.
- [`api-specification.md`](api-specification.md) — OpenAPI-style contract for the endpoints, specs `001`–`026`.
- [`data-dictionary.md`](data-dictionary.md) — Field-level definitions for the entities in `supabase/migrations/`.

## Flow diagrams

Interactive HTML diagrams: open them in a browser. Every box links to the source lines it describes, at the commit
named in its `.json` source.

| Diagram | Shows | Source commit |
|---|---|---|
| [Quotation extraction flow](quotation-extraction-flow.html) | Web, email and mobile intake → extraction worker → readers (CSV/XLSX, Bedrock, Azure DI) → review gate → extracted / in review / refused | `78eb1b6` |
| [RFQ sourcing flow](rfq-sourcing-flow.html) | Draft RFQ → Mailgun → supplier reply matched by email threading → draft purchase request, manually or by guarded auto-preparation. **Predates** linking an uploaded quote to its RFQ (spec 026, ADR-028), the RFQ split into a request group (ADR-023), expiry, cancel and reminders (ADR-026) | `eaccf18` |
| [Purchase request approval lifecycle](purchase-request-approval-lifecycle.html) | Draft → submitted → ordered → delivered, reject and withdraw exits, approver routing. **Predates** the `approved` state (approval stays approved until a purchase order exists, ADR-025), request groups (ADR-023) and the no-self-approval rule (ADR-024) | `9fcd827` |
| [System architecture](system-architecture.html) | bunny.net production and workers apps, Redis, Supabase (Postgres, Auth, Storage), Mailgun, Bedrock / Azure DI. **Predates** Angular 22, the feedback worker and platform operators (ADR-027), and the API's direct-SQL path and API-only database roles | `73deb00` |
| [Authenticated request and tenant isolation](auth-tenant-isolation-sequence.html) | Token hook adds tenant_id → JWT verification → row-level security → cross-tenant reads return 404 | `73deb00` |
| [Quotation status lifecycle](quotation-status-lifecycle.html) | Pending → extracting → extracted → reviewed, with in review and refused branches | `6f3382c` |
| [Product matching flow](product-matching-flow.html) | Exact lookup → similarity search → auto-accept or review queue → match decision. **Predates** the RFQ-fit step (spec 023) and correction by supersession (ADR-022) | `73deb00` |
| [Basket split flow](basket-split-flow.html) | Optimise job → RQ → optimiser worker (attempt-fenced, CP-SAT) → result; stuck jobs failed on poll. **Predates** RFQ-scoped splits that prepare a request group (spec 024, ADR-023) | `73deb00` |
| [Purchase order and three-way match](purchase-order-three-way-match.html) | PO, confirmation and receipt evidence + accounting bills → match result → discrepancies. **Predates** withdraw and close, and savings recorded on submit and reversed on cancel or withdraw (ADR-029) | `73deb00` |
| [Round 1 flow, end to end](round-1-flow.html) | RFQ → supplier replies → review and match (spec 023) → compare → one request or a split group (spec 024) → approval → purchase order → savings, with the guardrail and the W2 gap (W2 since decided, not built: ADR-019 amendment, PPS-148). **Predates** savings recorded on submit (ADR-029) and the upload-and-link path (spec 026) | — (drawn from the round-1 record, no source lines; see [`flow-review-2026-10-28`](../gtm/gcc/rounds/flow-review-2026-10-28/README.md)) |

The diagrams are snapshots and drift as the code changes. Rows marked **Predates** were checked on 2026-12-03 and
show older behaviour in the parts named; the ADRs are current. Redrawing them is PPS-263. To redraw one, edit its `.json` source (re-check the cited
line ranges against the current code and update `meta.repository.revision`), then run Archify's `finalize` from the
repository root:

```bash
node <archify>/bin/archify.mjs finalize workflow docs/architecture/rfq-sourcing-flow.workflow.json docs/architecture/rfq-sourcing-flow.html --repo-root . --quality showcase --out-dir .archify/rfq-review
```

Use the subcommand that matches the file's suffix: `workflow`, `lifecycle`, `architecture` or `sequence`. `--out-dir` moves the browser-check and finalize
receipts into the ignored `.archify/` folder; the `*.delivery.json` receipt is still written next to the HTML, so
delete it rather than commit it.
