-- 20261206100000_supplier_scorecard_v1_fingerprint.sql — PPS-276
--
-- A Supplier IQ v1 scorecard is computed on every view, with its window ending today, and saved as
-- a snapshot with `on conflict do nothing`. v1 snapshots were unique per supplier, window and rule
-- version (supplier_scorecard_snapshot_legacy_window_key, 20260920000009), so only a day's first
-- scorecard was saved: a receipt or an outcome recorded later that day changed what the scorecard
-- showed, but offer comparison kept reading the first snapshot's risk until the next day.
--
-- v1 snapshots now carry `source_fingerprint`, a hash of the computed scorecard (rule, supplier,
-- window, every metric with its value and source ids, the risk score and source counts; not when it
-- was computed). The existing (tenant_id, source_fingerprint) index, from v2, makes them unique by
-- it: an unchanged view writes nothing, a changed one writes a new row. Snapshots are still never
-- updated: negotiation briefs and the analyst cite them by id.
--
-- Existing rows keep no fingerprint and are left as they are; the window key now covers only rows
-- without one. Every new snapshot except the legacy `supplier-scorecard-v1` rule must carry one
-- (NOT VALID: existing `supplier-scorecard-v1.1` rows have none).

drop index supplier_scorecard_snapshot_legacy_window_key;

create unique index supplier_scorecard_snapshot_legacy_window_key
  on supplier_scorecard_snapshot (tenant_id, supplier_id, window_start, window_end, rule_version)
  where rule_version <> 'supplier-scorecard-v2' and source_fingerprint is null;

alter table supplier_scorecard_snapshot
  add constraint supplier_scorecard_snapshot_fingerprint_required
    check (rule_version = 'supplier-scorecard-v1' or source_fingerprint is not null) not valid;
