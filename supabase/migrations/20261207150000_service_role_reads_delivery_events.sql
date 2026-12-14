-- 20261207150000_service_role_reads_delivery_events.sql — the guardrail worker reads RFQ delivery
-- events (PPS-244).
--
-- A guardrail now waits for every supplier the RFQ was sent to (ADR-019, amended for PPS-244), but
-- not for one whose email bounced: they can't reply. The email-ingestion worker evaluates guardrails
-- as service_role, which 20261207100000 left with no right on rfq_recipient_delivery_event. It gets
-- SELECT only; rows are still written only by record_rfq_delivery_event (privilege check 14).

grant select on rfq_recipient_delivery_event to service_role;
