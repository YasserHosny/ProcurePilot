-- 20261207170000_guardrail_split_hold_threshold.sql — a guardrail holds when a split is cheaper
-- (PPS-148, ADR-019 amended 2026-12-03).
--
-- A guardrail converted the RFQ on its best single reply, and a converted RFQ can't be split
-- (spec 024), so on a workspace with a guardrail the split's saving was lost. Before firing, the
-- guardrail now compares the best single reply's landed total with a split that takes each RFQ line
-- at its lowest landed cost across the settled replies; if the split saves more than this share of
-- the single total, it holds and the buyer decides. NULL turns the hold off. Existing guardrails get
-- the proposed default, 1% (owner decision), so the hold applies to them at once.
--
-- Stored as a fraction, like max_price_variance_pct (0.0100 = 1%). The table's RLS and table-level
-- grants cover the new column.

alter table auto_preparation_guardrail
  add column split_hold_threshold_pct numeric(5, 4) default 0.0100
    constraint auto_preparation_guardrail_split_hold_threshold_check
      check (split_hold_threshold_pct is null or split_hold_threshold_pct between 0 and 1);
