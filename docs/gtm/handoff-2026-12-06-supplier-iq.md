# Handoff 2026-12-06: Supplier IQ scored from receipts, same-day snapshots, incident attribution, database clock, comparison risk (PPS-251, 276, 277, 280, 282, 283)

**For:** the next session picking up Supplier IQ, offer comparison or the supplier alerts.

**State:** `main` at `21da67ce` (#705), Jira PPS on 2026-12-07; an earlier version of this note stopped at #697. When this
file disagrees with Jira, `git log` or the files it points to, those win.

**All six tickets are merged and Done. No Supplier IQ work from this session is open.**

Related notes:
- The [2026-12-05 handoff](handoff-2026-12-05.md) covers the other session's work on the same days: accounting,
  security, the analyst.
- The [PPS-276 handoff](handoff-2026-12-06-pps-276.md) is the starting note for that ticket; this file supersedes it.

This file is in a **public repo**: it names no people, passwords or addresses.

## 1. What shipped

| Ticket | What | PRs | Hosted |
|---|---|---|---|
| PPS-251 | Supplier IQ scores delivery from **delivery receipts**, not «Record outcome»: see "PPS-251's scoring rule" below the table. Rule `supplier-scorecard-v1.1`; ADR-029 amendment of 2026-12-05. | #683, live check #685 | Checked live: 50.0% → 58.3% after a full receipt → 57.1% after a short one. |
| PPS-276 | A scorecard that changes during the day is **saved as a new snapshot**, so offer comparison weighs the current risk: see "PPS-276's snapshot rules" below the table. | #691, live check #692; handoff #688 | Migration `20261206130000` applied before the merge. Checked live: a same-day receipt wrote a new snapshot, and comparison moved to risk 0.2135. |
| PPS-277 | A delivery incident counts against the supplier **that fulfilled the request**, not the one whose quote priced it: see "PPS-277's attribution rule" below the table. | #694, live check #695 | Checked live on request `d4c061f1`: الذهبي للتموين's quality went 100% → 85.7%, and الوفرة للمواد الغذائية's stayed at 100%. |
| PPS-280 | The scorecard window ends on the **database's UTC date**, read under the lock, for v1 views and v2 recomputes. v2 `computed_at` also comes from the database clock. | #697 | Closed on tests: a host clock can't be skewed on hosted. |
| PPS-282 | Offer comparison weighs the **v1 scorecard's risk only** (owner decision 2026-12-06): `latest_supplier_risks` reads `supplier-scorecard-v1*` snapshots. A v2 recompute, with or without a total, no longer replaces it; a supplier without one is weighed at a neutral 0.5. | #701 | Closed on tests: «مطاعم رواق» has no v2 snapshots that could compete. |
| PPS-283 | Negotiation briefs keep their **stricter incident rule on purpose** (owner decision 2026-12-06), and one rule now decides which orders count: see "Incident attribution after PPS-283" below the table. | #704 | Closed on tests (no behaviour change worth a live run). |

**PPS-251's scoring rule**
- An order earns the share of each line received by its expected date, averaged over its lines, each line capped
  at 1. A late receipt counts as not received; a receipt dated after the window end doesn't count yet.
- An order is scored once it is due or fully received.
- Kept from before: purchases recorded by hand outside an order keep their outcome, and orders with no receipts fall
  back to the outcomes recorded on their lines.
- The fulfilment rate, the quality sample and the dispute alert all count this one set. Disputes count once per
  delivery.
- Code: `offers/delivery_scoring.py`.

**PPS-276's snapshot rules**
- A v1 snapshot carries a fingerprint of the computed scorecard. One is appended whenever its fingerprint differs
  from the latest fingerprinted snapshot of the same supplier, window and rule.
- Refreshes of one supplier are serialized by an advisory lock.
- All evidence is read in one statement, timed by the database clock.
- Offer comparison goes through `latest_supplier_risks` and prefers a fingerprinted row within a window.

**PPS-277's attribution rule**
- The incident counts against the supplier of the order placed from the request (`source_request_id`, any order not
  draft or cancelled).
- It counts against none for a split request, or for a request with no order.
- Supplier IQ v1 and the quality alert share one query (`offers/quality_attribution.py`).

**Incident attribution after PPS-283**
- The ticket's premise was wrong: the **v2 risk score counts no incidents**. The stricter rule lived only in negotiation
  briefs' service-risk rate (`load_service_risk_evidence`): incidents on received or closed orders ÷ those orders,
  both windowed by order date. It stays, because counting incidents on open orders would divide them by orders that
  don't include them. The brief now reads both sets in one statement.
- **Which orders count** is one SQL rule, `quality_attribution.order_counts`, used for the scorecard, the quality alert
  and the brief, both for naming the supplier and for detecting a split request. An order counts unless it is a
  draft, or cancelled with nothing received on it by today. So an order cancelled after a partial delivery still
  counts, and one cancelled with nothing delivered (or only a later-dated receipt) doesn't make a request split.

## 2. Open work

None from this session. PPS-282 and PPS-283, filed from this note's first version, are done (see §1), and plan rows
P-249 to P-256 are all done. For the rest of the backlog, see the [2026-12-05 handoff](handoff-2026-12-05.md) and Jira.

## 3. Things that bit this session

- **Migration versions collide across sessions.** `20261206100000` was taken on main *and* hosted by PPS-259
  while PPS-276 was in review; hosted silently skips a duplicate version. Before applying a migration, check
  `origin/main`, every remote branch and hosted's `schema_migrations`. PPS-276 moved to `20261206130000`.
- **A repo-wide find-and-replace touched another session's plan row** (the version rename). Diff the plan file
  word by word after any bulk edit.
- **`ruff format` on all of `src/` reformats about twenty unrelated files.** Format only the files you changed.
- **Codex hit its usage limit**: the review prints nothing but exits non-zero, and the relay's `events.jsonl` says
  so. Re-run with `--main claude --debate claude`. Claude's review output sometimes fails the tool's schema (a missing
  `findings` array, or a finding without `file`); read `final.txt` under the run directory.
- **Review rounds narrow into edge cases.** The owner's stop rule: after round N, fix what the branch introduced
  (with tests), file tickets for anything older, and open the PR without another round.
- **A quality issue can only be reported on a request confirmed delivered** (`409 not_delivered`). The web app has no
  form for either; the mobile app uses `POST /requests/{id}/confirm-delivery` and `/quality-issues`.
- **Live checks near UTC midnight:** the scorecard window ends on the UTC date, so keep same-day comparisons inside
  one UTC day.
- **Read the code before trusting a ticket's premise.** PPS-283 said v2 counted incidents; it didn't. The rule was in
  negotiation briefs. A short `git grep` before asking the owner saved a wrong change.
- **Test fixtures that turn triggers off:** use `set local session_replication_role = replica`, never the session
  form. A pooled backend could keep triggers off for later writes. The PPS-251 and PPS-276 tests had the session
  form; #704 fixed them.
- **Merged worktrees can vanish on their own.** The PPS-251 and PPS-283 worktrees were gone after their merges.
  Commit and push before leaving a worktree, and don't chain a cleanup on `git worktree remove` succeeding.
- **A `debate-review` run can exit non-zero with no review body** when a reviewer's JSON breaks the schema (a missing
  `findings` array, or an `axis` outside its list). Read `final.txt` under the run directory: the findings are
  usually there.

## 4. Demo data this session changed («مطاعم رواق»)

- PO-000022 and PO-000023 (الذهبي للتموين, 2 packs of basmati rice each, placed 2026-12-02, due 2026-12-03):
  - PO-000022 was received in full (GRN-PPS251-A);
  - PO-000023 was received short (GRN-PPS251-B), then completed (GRN-PPS276-C).
- Request `d4c061f1` was confirmed delivered and carries one quality issue (`15e414b6`). It now lowers
  الذهبي للتموين's Quality Score.
- Supplier scorecard snapshots for الذهبي للتموين: several fingerprinted rows on 2026-12-05.

The walkthroughs are under `docs/gtm/gcc/rounds/flow-review-2026-10-28/fixes-pps-251/`, `fixes-pps-276/` and
`fixes-pps-277/`.
