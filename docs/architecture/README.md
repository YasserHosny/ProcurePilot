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
| [RFQ sourcing flow](rfq-sourcing-flow.html) | Draft RFQ → Mailgun → supplier reply by email thread, or an uploaded quote linked to its RFQ (spec 026, ADR-028) → compare (expired quotes left out) → one draft request or an RFQ split into a request group, manually or by guarded auto-preparation; expiry, cancel and reminders (ADR-026) | `6b176fb` |
| [Purchase request approval lifecycle](purchase-request-approval-lifecycle.html) | Draft → submitted → approved → ordered (first live PO; back to approved when the last is cancelled, ADR-025) → delivered; reject and withdraw exits; request groups decided as one (ADR-023); no self-approval except a sole owner (ADR-024) | `6b176fb` |
| [System architecture](system-architecture.html) | bunny.net production and workers apps (incl. the feedback worker), Redis, Supabase (Postgres, Auth, Storage), Mailgun, Bedrock / Azure DI; platform operators (ADR-027); the API's two database paths (PostgREST with the member's JWT, direct SQL) and its API-only roles | `6b176fb` |
| [Authenticated request and tenant isolation](auth-tenant-isolation-sequence.html) | Token hook adds tenant_id → JWT verification → row-level security → cross-tenant reads return 404 | `73deb00` |
| [Quotation status lifecycle](quotation-status-lifecycle.html) | Pending → extracting → extracted → reviewed, with in review and refused branches | `6f3382c` |
| [Product matching flow](product-matching-flow.html) | RFQ fit for a reply to an RFQ (spec 023) → exact lookup → similarity search → auto-accept or review queue → current decision; alias sweep; correction by supersession (ADR-022) | `6b176fb` |
| [Basket split flow](basket-split-flow.html) | Standalone or RFQ-scoped split (spec 024) → RQ → optimiser worker (attempt-fenced, CP-SAT) → result valid until the first offer expires → prepare a request group (ADR-023); stuck jobs failed on poll | `6b176fb` |
| [Purchase order and three-way match](purchase-order-three-way-match.html) | Approved request → PO → submit (records pending savings, ADR-029) → confirmation and receipt evidence + accounting bills → match result → discrepancies; withdraw, cancel (savings reversed) and close | `6b176fb` |
| [Round 1 flow, end to end](round-1-flow.html) | RFQ → supplier replies, by email or uploaded and linked → review and match (spec 023) → compare → one request or a split group (spec 024) → approval → purchase order → savings recorded on submit (ADR-029), with the guardrail and the W2 gap (built 2026-12-07 as the guardrail's split hold, PPS-148; the diagram still shows it as decided) | `6b176fb` (changed steps cite source; drawn from the round-1 record, see [`flow-review-2026-10-28`](../gtm/gcc/rounds/flow-review-2026-10-28/README.md)) |

The diagrams are snapshots and drift as the code changes; all ten were checked against `main` on 2026-12-03. To redraw one, edit its `.json` source (re-check the cited
line ranges against the current code and update `meta.repository.revision`), then run Archify's `finalize` from the
repository root:

```bash
node <archify>/bin/archify.mjs finalize workflow docs/architecture/rfq-sourcing-flow.workflow.json docs/architecture/rfq-sourcing-flow.html --repo-root . --quality showcase --out-dir .archify/rfq-review
```

Use the subcommand that matches the file's suffix: `workflow`, `lifecycle`, `architecture` or `sequence`. `--out-dir` moves the browser-check and finalize
receipts into the ignored `.archify/` folder; the `*.delivery.json` receipt is still written next to the HTML, so
delete it rather than commit it.
