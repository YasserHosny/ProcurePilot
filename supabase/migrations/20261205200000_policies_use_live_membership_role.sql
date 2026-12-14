-- 20261205200000_policies_use_live_membership_role.sql — PPS-260
--
-- Authorization follows the live membership, never the token's `member_role` claim.
-- `current_member_role()` reads the claim the auth hook minted at sign-in or refresh, so a member an
-- owner demotes or removes kept the old role's database powers until the access token expired
-- (about an hour). Its own comment (20260822000037) says it must not be the source of truth for
-- authorization; newer policies already use `current_membership_role()`, which looks up the caller's
-- active membership in the workspace.
--
-- This alters the 66 policies that authorized with the claim, replacing each
-- `current_member_role()` with `(select current_membership_role())` (evaluated once per statement)
-- and leaving every other part of each predicate, and each policy's command and roles, unchanged.
-- The statements were generated from pg_policies on a database built from the migrations and
-- checked against hosted before applying. Hosted differed in one: approval_step_scoped_visibility
-- also let buyers see every approval step, a change made outside the migrations. This restores the
-- rule spec 008 (FR-007) and its tests set: owners see every step, others only their own (owner
-- decision 2026-12-05, PPS-260).
--
-- Not changed: the 8 worker policies keyed on `current_member_role() IS NULL` (a member token always
-- carries the claim, so they stay unreachable by members), the trigger function
-- prevent_member_r3_3_discrepancy_evidence_mutation (it only tells worker from member), and reads
-- that check the tenant alone (a removed member's still-valid token: PPS-278).

alter policy accounting_connection_owner_insert on public.accounting_connection
  with check (((tenant_id = current_tenant_id()) AND (connected_by = current_membership_id()) AND ((select current_membership_role()) = 'owner'::text)));

alter policy accounting_connection_owner_update on public.accounting_connection
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = 'owner'::text)))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = 'owner'::text)));

alter policy analyst_conversation_select on public.analyst_conversation
  using (((tenant_id = current_tenant_id()) AND ((creating_member_id = current_membership_id()) OR ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text])))));

alter policy analyst_turn_select on public.analyst_turn
  using (((tenant_id = current_tenant_id()) AND ((creating_member_id = current_membership_id()) OR ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text])))));

alter policy analyst_turn_citation_select on public.analyst_turn_citation
  using (((tenant_id = current_tenant_id()) AND (EXISTS ( SELECT 1
   FROM analyst_turn t
  WHERE ((t.tenant_id = analyst_turn_citation.tenant_id) AND (t.id = analyst_turn_citation.turn_id) AND ((t.creating_member_id = current_membership_id()) OR ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))))));

alter policy approval_step_scoped_visibility on public.approval_step
  using (((tenant_id = current_tenant_id()) AND (((select current_membership_role()) = 'owner'::text) OR (assigned_membership_id = current_membership_id()) OR (EXISTS ( SELECT 1
   FROM purchase_request
  WHERE ((purchase_request.tenant_id = approval_step.tenant_id) AND (purchase_request.id = approval_step.purchase_request_id) AND (purchase_request.requested_by_membership_id = current_membership_id())))))));

alter policy basket_split_job_owner_buyer_delete on public.basket_split_job
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy basket_split_job_owner_buyer_insert on public.basket_split_job
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy basket_split_job_owner_buyer_update on public.basket_split_job
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy branch_scoped_visibility on public.branch
  using (((tenant_id = current_tenant_id()) AND (((select current_membership_role()) = 'owner'::text) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = branch.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = branch.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = branch.id)))))));

alter policy branch_role_assignment_visibility on public.branch_role_assignment
  using (((tenant_id = current_tenant_id()) AND (((select current_membership_role()) = 'owner'::text) OR (membership_id = current_membership_id()))));

alter policy budget_scoped_visibility on public.budget
  using (((tenant_id = current_tenant_id()) AND ((scope = 'organisation'::budget_scope) OR ((select current_membership_role()) = 'owner'::text) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = budget.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR ((scope = 'branch'::budget_scope) AND (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = budget.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = budget.branch_id))))) OR ((scope = 'cost_centre'::budget_scope) AND (EXISTS ( SELECT 1
   FROM cost_centre
  WHERE ((cost_centre.tenant_id = budget.tenant_id) AND (cost_centre.id = budget.cost_centre_id) AND ((cost_centre.branch_id IS NULL) OR (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = cost_centre.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = cost_centre.branch_id))))))))))));

alter policy catalogue_imports_owner_buyer_insert on public.catalogue_imports
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy catalogue_imports_owner_buyer_update on public.catalogue_imports
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy catalogue_refresh_review_owner_buyer_update on public.catalogue_refresh_review
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (((status = 'processing'::text) AND (reviewed_by IS NULL) AND (reviewed_at IS NULL)) OR ((status = ANY (ARRAY['approved'::text, 'rejected'::text])) AND (reviewed_by = current_membership_id()) AND (reviewed_at IS NOT NULL)))));

alter policy cost_centre_scoped_visibility on public.cost_centre
  using (((tenant_id = current_tenant_id()) AND ((branch_id IS NULL) OR ((select current_membership_role()) = 'owner'::text) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = cost_centre.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = cost_centre.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = cost_centre.branch_id)))))));

alter policy delivery_quality_issue_scoped_visibility on public.delivery_quality_issue
  using (((tenant_id = current_tenant_id()) AND (EXISTS ( SELECT 1
   FROM purchase_request
  WHERE ((purchase_request.tenant_id = delivery_quality_issue.tenant_id) AND (purchase_request.id = delivery_quality_issue.purchase_request_id) AND (((select current_membership_role()) = 'owner'::text) OR (purchase_request.requested_by_membership_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = purchase_request.branch_id))))))))));

alter policy delivery_quality_issue_photo_scoped_visibility on public.delivery_quality_issue_photo
  using (((tenant_id = current_tenant_id()) AND (EXISTS ( SELECT 1
   FROM (delivery_quality_issue
     JOIN purchase_request ON (((purchase_request.tenant_id = delivery_quality_issue.tenant_id) AND (purchase_request.id = delivery_quality_issue.purchase_request_id))))
  WHERE ((delivery_quality_issue.tenant_id = delivery_quality_issue_photo.tenant_id) AND (delivery_quality_issue.id = delivery_quality_issue_photo.delivery_quality_issue_id) AND (((select current_membership_role()) = 'owner'::text) OR (purchase_request.requested_by_membership_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = purchase_request.branch_id))))))))));

alter policy delivery_receipt_owner_buyer_insert on public.delivery_receipt
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy delivery_receipt_line_owner_buyer_insert on public.delivery_receipt_line
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy demand_forecast_owner_buyer_insert on public.demand_forecast
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy digest_subscription_member_select on public.digest_subscription
  using (((tenant_id = current_tenant_id()) AND ((membership_id = current_membership_id()) OR ((select current_membership_role()) = 'owner'::text))));

alter policy low_stock_report_scoped_visibility on public.low_stock_report
  using (((tenant_id = current_tenant_id()) AND (((select current_membership_role()) = 'owner'::text) OR (member_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = low_stock_report.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = low_stock_report.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = low_stock_report.branch_id)))))));

alter policy negotiation_brief_owner_buyer_insert on public.negotiation_brief
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy negotiation_brief_action_owner_buyer_insert on public.negotiation_brief_action
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy negotiation_brief_item_owner_buyer_insert on public.negotiation_brief_item
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy negotiation_brief_item_evidence_owner_buyer_insert on public.negotiation_brief_item_evidence
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy offer_refresh_schedule_owner_buyer_insert on public.offer_refresh_schedule
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy offer_refresh_schedule_owner_buyer_update on public.offer_refresh_schedule
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy pos_connection_owner_insert on public.pos_connection
  with check (((tenant_id = current_tenant_id()) AND (connected_by = current_membership_id()) AND ((select current_membership_role()) = 'owner'::text)));

alter policy pos_connection_owner_update on public.pos_connection
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = 'owner'::text)))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = 'owner'::text)));

alter policy pos_product_match_owner_buyer_delete on public.pos_product_match
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy pos_product_match_owner_buyer_insert on public.pos_product_match
  with check (((tenant_id = current_tenant_id()) AND (match_method = 'manual'::match_method) AND (matched_by = current_membership_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_bill_match_owner_buyer_delete on public.purchase_bill_match
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_bill_match_owner_buyer_insert on public.purchase_bill_match
  with check (((tenant_id = current_tenant_id()) AND (match_method = 'manual'::match_method) AND (matched_by = current_membership_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_order_owner_buyer_insert on public.purchase_order
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (status = 'draft'::purchase_order_status)));

alter policy purchase_order_owner_buyer_update on public.purchase_order
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_order_edit_idempotency_owner_buyer_insert on public.purchase_order_edit_idempotency
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_order_edit_idempotency_owner_buyer_select on public.purchase_order_edit_idempotency
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_order_line_owner_buyer_delete on public.purchase_order_line
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM purchase_order po
  WHERE ((po.tenant_id = purchase_order_line.tenant_id) AND (po.id = purchase_order_line.purchase_order_id) AND (po.status = 'draft'::purchase_order_status))))));

alter policy purchase_order_line_owner_buyer_insert on public.purchase_order_line
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM purchase_order po
  WHERE ((po.tenant_id = purchase_order_line.tenant_id) AND (po.id = purchase_order_line.purchase_order_id) AND (po.status = 'draft'::purchase_order_status))))));

alter policy purchase_order_line_owner_buyer_update on public.purchase_order_line
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM purchase_order po
  WHERE ((po.tenant_id = purchase_order_line.tenant_id) AND (po.id = purchase_order_line.purchase_order_id) AND (po.status = 'draft'::purchase_order_status))))))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM purchase_order po
  WHERE ((po.tenant_id = purchase_order_line.tenant_id) AND (po.id = purchase_order_line.purchase_order_id) AND (po.status = 'draft'::purchase_order_status))))));

alter policy purchase_request_scoped_visibility on public.purchase_request
  using (((tenant_id = current_tenant_id()) AND (((select current_membership_role()) = 'owner'::text) OR (requested_by_membership_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = purchase_request.branch_id)))))));

alter policy purchase_request_group_scoped_visibility on public.purchase_request_group
  using (((tenant_id = current_tenant_id()) AND (((select current_membership_role()) = 'owner'::text) OR (created_by_membership_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = purchase_request_group.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = purchase_request_group.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = purchase_request_group.branch_id)))))));

alter policy purchase_request_line_scoped_visibility on public.purchase_request_line
  using (((tenant_id = current_tenant_id()) AND (EXISTS ( SELECT 1
   FROM purchase_request
  WHERE ((purchase_request.tenant_id = purchase_request_line.tenant_id) AND (purchase_request.id = purchase_request_line.purchase_request_id) AND (((select current_membership_role()) = 'owner'::text) OR (purchase_request.requested_by_membership_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = purchase_request.branch_id))))))))));

alter policy reconciliation_discrepancy_owner_buyer_update on public.reconciliation_discrepancy
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy reorder_proposal_owner_buyer_insert on public.reorder_proposal
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy reorder_proposal_owner_buyer_update on public.reorder_proposal
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy report_schedule_owner_buyer_delete on public.report_schedule
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy report_schedule_owner_buyer_insert on public.report_schedule
  with check (((tenant_id = current_tenant_id()) AND (created_by_membership_id = current_membership_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy report_schedule_owner_buyer_update on public.report_schedule
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy rfq_select on public.rfq
  using (((tenant_id = current_tenant_id()) AND ((created_by_membership_id = current_membership_id()) OR ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text])))));

alter policy rfq_line_select on public.rfq_line
  using (((tenant_id = current_tenant_id()) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_line.tenant_id) AND (r.id = rfq_line.rfq_id) AND ((r.created_by_membership_id = current_membership_id()) OR ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))))));

alter policy rfq_recipient_select on public.rfq_recipient
  using (((tenant_id = current_tenant_id()) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_recipient.tenant_id) AND (r.id = rfq_recipient.rfq_id) AND ((r.created_by_membership_id = current_membership_id()) OR ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))))));

alter policy rfq_response_select on public.rfq_response
  using (((tenant_id = current_tenant_id()) AND (EXISTS ( SELECT 1
   FROM (rfq_recipient rr
     JOIN rfq r ON (((r.tenant_id = rr.tenant_id) AND (r.id = rr.rfq_id))))
  WHERE ((rr.tenant_id = rfq_response.tenant_id) AND (rr.id = rfq_response.rfq_recipient_id) AND ((r.created_by_membership_id = current_membership_id()) OR ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))))))));

alter policy supplier_commercial_term_owner_buyer_insert on public.supplier_commercial_term
  with check (((tenant_id = current_tenant_id()) AND (created_by_membership_id = current_membership_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_confirmation_owner_buyer_insert on public.supplier_confirmation
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_confirmation_line_owner_buyer_insert on public.supplier_confirmation_line
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_iq_recompute_idempotency_owner_buyer_insert on public.supplier_iq_recompute_idempotency
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_scorecard_evidence_owner_buyer_insert on public.supplier_scorecard_evidence
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_scorecard_metric_owner_buyer_insert on public.supplier_scorecard_metric
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_scorecard_snapshot_owner_buyer_insert on public.supplier_scorecard_snapshot
  with check (((tenant_id = current_tenant_id()) AND ((computed_by_membership_id IS NULL) OR (computed_by_membership_id = current_membership_id())) AND ((select current_membership_role()) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy tenant_email_config_owner_delete on public.tenant_email_config
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = 'owner'::text)));

alter policy tenant_email_config_owner_update on public.tenant_email_config
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = 'owner'::text)))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = 'owner'::text)));

alter policy webhook_subscription_owner_insert on public.webhook_subscription
  with check (((tenant_id = current_tenant_id()) AND (created_by = current_membership_id()) AND ((select current_membership_role()) = 'owner'::text)));

alter policy webhook_subscription_owner_update on public.webhook_subscription
  using (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = 'owner'::text)))
  with check (((tenant_id = current_tenant_id()) AND ((select current_membership_role()) = 'owner'::text)));

