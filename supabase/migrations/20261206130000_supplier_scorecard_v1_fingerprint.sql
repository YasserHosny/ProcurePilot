-- 20261206130000_supplier_scorecard_v1_fingerprint.sql — PPS-276
--
-- A Supplier IQ v1 scorecard is computed on every view, with its window ending today, and saved as
-- a snapshot. v1 snapshots were unique per supplier, window and rule version
-- (supplier_scorecard_snapshot_legacy_window_key, 20260920000009), so only a day's first scorecard
-- was saved: a receipt or an outcome recorded later that day changed what the scorecard showed, but
-- offer comparison kept reading the first snapshot's risk until the next day.
--
-- The API now saves v1 snapshots with `source_fingerprint`, a hash of the computed scorecard (rule,
-- supplier, window, every metric with its value and source ids, the risk score and source counts;
-- not when it was computed), and appends one whenever its fingerprint differs from the latest
-- snapshot of the same supplier, window and rule, under a per-supplier advisory lock. A fingerprint
-- can recur (a score that changes and changes back is saved again), so v1 rows are not unique by
-- it: the v2 fingerprint index is narrowed to v2 rows, and the window key to rows without a
-- fingerprint. Snapshots are still never updated: negotiation briefs and the analyst cite them by
-- id.
--
-- Rows without a fingerprint stay valid, so an API still running during the rollout keeps saving
-- the day's first snapshot as before. Existing rows are not changed.

drop index supplier_scorecard_snapshot_legacy_window_key;

create unique index supplier_scorecard_snapshot_legacy_window_key
  on supplier_scorecard_snapshot (tenant_id, supplier_id, window_start, window_end, rule_version)
  where rule_version <> 'supplier-scorecard-v2' and source_fingerprint is null;

drop index supplier_scorecard_snapshot_v2_fingerprint_key;

create unique index supplier_scorecard_snapshot_v2_fingerprint_key
  on supplier_scorecard_snapshot (tenant_id, source_fingerprint)
  where rule_version = 'supplier-scorecard-v2' and source_fingerprint is not null;
