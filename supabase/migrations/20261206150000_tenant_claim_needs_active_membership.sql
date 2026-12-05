-- 20261206150000_tenant_claim_needs_active_membership.sql — PPS-278
--
-- A tenant claim counts only while the caller is an active member of that workspace.
-- current_tenant_id() read the token's `tenant_id` claim alone, so a member an owner removed kept
-- reading the workspace through the database API, and passed every policy that checks only the
-- tenant, until the access token expired (about an hour). The API itself already refuses them
-- (deps.py looks the active membership up on every request); this closes the database path.
--
-- 1. current_tenant_id() returns the claim's workspace only for a worker session (no `sub`: the
--    sync, ingestion, digest and export workers set a tenant claim without a member) or a caller
--    with an active membership there; otherwise NULL, so every policy that calls it denies. It is
--    security definer so it can read membership without recursing through membership's own
--    policy, which calls it.
-- 2. claimed_tenant_id() is the claim as before, never for a policy. record_audit_event reads it:
--    the API audits an owner's removal of themselves after it commits, with their token. That
--    event's actor is still bound to the caller's own membership (PPS-259).
-- 3. assert_caller_tenant pins any session holding a tenant claim, as before, against the
--    membership-checked workspace.
-- 4. Every policy calls it as (select current_tenant_id()), so the membership lookup runs once per
--    statement, not once per row (at the end of this file).

create or replace function claimed_tenant_id()
returns uuid
language sql
stable
as $$
  select nullif(
    nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'tenant_id',
    ''
  )::uuid;
$$;

comment on function claimed_tenant_id() is
  'The tenant_id claim from the verified JWT, or NULL, whether or not the caller is still a member. '
  'For record_audit_event and assert_caller_tenant; policies use current_tenant_id().';

create or replace function current_tenant_id()
returns uuid
language sql
stable
security definer
set search_path = pg_catalog, public
as $$
  select c.tenant_id
  from (
    select
      nullif(claims ->> 'tenant_id', '')::uuid as tenant_id,
      nullif(claims ->> 'sub', '')::uuid as user_id
    from (select nullif(current_setting('request.jwt.claims', true), '')::jsonb as claims) s
  ) c
  where c.user_id is null
     or exists (
       select 1 from public.membership m
       where m.tenant_id = c.tenant_id and m.user_id = c.user_id and m.status = 'active'
     );
$$;

comment on function current_tenant_id() is
  'The tenant_id claim from the verified JWT when the caller is a worker session (no sub) or an '
  'active member of that workspace; otherwise NULL, so RLS denies. Call it as '
  '(select current_tenant_id()) in a policy, so it runs once per statement (PPS-278).';

-- assert_caller_tenant as in 20261018000004, except that holding a tenant claim at all (the raw
-- claim) is what pins a call: a session in the API's own roles carrying a removed member's claims
-- would otherwise get NULL from current_tenant_id() and skip the pin as if it were a server.
create or replace function assert_caller_tenant(p_tenant_id uuid)
returns void
language plpgsql
stable
set search_path = pg_catalog, public
as $$
begin
  if coalesce(current_setting('role', true), 'none') in ('anon', 'authenticated')
     or claimed_tenant_id() is not null then
    if p_tenant_id is null or p_tenant_id is distinct from current_tenant_id() then
      raise exception 'tenant-pinned call for a workspace other than the caller''s'
        using errcode = 'insufficient_privilege';
    end if;
  end if;
end;
$$;

-- record_audit_event as in 20261206100000 (PPS-259), reading claimed_tenant_id().
create or replace function record_audit_event(
  p_action              text,
  p_outcome             audit_outcome,
  p_tenant_id           uuid  default null,
  p_actor_membership_id uuid  default null,
  p_actor_email         text  default null,
  p_target              jsonb default null,
  p_trace_id            text  default null
)
returns bigint
language plpgsql
security definer
set search_path = public
as $$
declare
  claims jsonb := nullif(current_setting('request.jwt.claims', true), '')::jsonb;
  -- The claim as issued, not current_tenant_id(): an owner's removal of themselves is audited after
  -- it commits, with their token (PPS-278). The actor is still bound to the caller below.
  claim_tenant uuid := claimed_tenant_id();
  caller_user uuid := nullif(claims ->> 'sub', '')::uuid;
  event_tenant uuid;
  actor_membership uuid := p_actor_membership_id;
  actor_email text := p_actor_email;
  new_id bigint;
begin
  -- A caller holding a tenant claim may only write events for THAT tenant. Passing NULL is
  -- allowed and means a system or pre-authentication event. Anything else is an attempt to
  -- write into another workspace's history and is refused outright.
  if p_tenant_id is not null and claim_tenant is not null and p_tenant_id <> claim_tenant then
    raise exception 'cannot record an audit event for another workspace'
      using errcode = 'insufficient_privilege';
  end if;

  -- An anon or authenticated caller with no tenant claim cannot name a workspace either: that
  -- is the public anon key, and it must not be able to file events under any tenant id.
  if p_tenant_id is not null and claim_tenant is null
     and coalesce(current_setting('role', true), 'none') in ('anon', 'authenticated') then
    raise exception 'cannot record an audit event for a workspace without its claim'
      using errcode = 'insufficient_privilege';
  end if;

  event_tenant := coalesce(p_tenant_id, claim_tenant);

  -- A member's session records events as that member (PPS-259).
  if caller_user is not null then
    if p_actor_membership_id is not null then
      select m.id, m.email into actor_membership, actor_email
      from membership m
      where m.id = p_actor_membership_id
        and m.user_id = caller_user
        and m.tenant_id is not distinct from event_tenant;
      if not found then
        raise exception 'an audit event''s actor must be the member recording it'
          using errcode = 'insufficient_privilege';
      end if;
    else
      select m.id, m.email into actor_membership, actor_email
      from membership m
      where m.user_id = caller_user and m.tenant_id is not distinct from event_tenant
      order by (m.status = 'active') desc, m.id
      limit 1;
      if not found then
        actor_membership := null;
        actor_email := nullif(claims ->> 'email', '');
      end if;
    end if;
  end if;

  insert into audit_event (
    tenant_id, actor_membership_id, actor_email, action, target, outcome, trace_id
  )
  values (
    event_tenant,
    actor_membership,
    actor_email,
    p_action,
    p_target,
    p_outcome,
    p_trace_id
  )
  returning id into new_id;

  return new_id;
end;
$$;

-- 4. Every policy calls current_tenant_id() once per statement: each of its 289 calls in the 213
--    policies below becomes (select current_tenant_id()); each predicate, command and role list is
--    otherwise unchanged. Generated from pg_policies on a database built from the migrations;
--    hosted had the same 213 policies, word for word, on 2026-12-06. check_privileges.py
--    check 13 keeps new policies to this form.

alter policy accounting_connection_owner_insert on public.accounting_connection
  with check (((tenant_id = (select current_tenant_id())) AND (connected_by = current_membership_id()) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)));

alter policy accounting_connection_owner_update on public.accounting_connection
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)));

alter policy accounting_connection_tenant_select on public.accounting_connection
  using ((tenant_id = (select current_tenant_id())));

alter policy accounting_connection_worker_update on public.accounting_connection
  using (((tenant_id = (select current_tenant_id())) AND (current_member_role() IS NULL)))
  with check (((tenant_id = (select current_tenant_id())) AND (current_member_role() IS NULL)));

alter policy tenant_isolation on public.alert_dismissal
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy analyst_conversation_insert on public.analyst_conversation
  with check (((tenant_id = (select current_tenant_id())) AND (creating_member_id = current_membership_id())));

alter policy analyst_conversation_select on public.analyst_conversation
  using (((tenant_id = (select current_tenant_id())) AND ((creating_member_id = current_membership_id()) OR (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text])))));

alter policy analyst_turn_insert on public.analyst_turn
  with check (((tenant_id = (select current_tenant_id())) AND (creating_member_id = current_membership_id())));

alter policy analyst_turn_select on public.analyst_turn
  using (((tenant_id = (select current_tenant_id())) AND ((creating_member_id = current_membership_id()) OR (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text])))));

alter policy analyst_turn_citation_insert on public.analyst_turn_citation
  with check (((tenant_id = (select current_tenant_id())) AND (EXISTS ( SELECT 1
   FROM analyst_turn t
  WHERE ((t.tenant_id = analyst_turn_citation.tenant_id) AND (t.id = analyst_turn_citation.turn_id) AND (t.creating_member_id = current_membership_id()))))));

alter policy analyst_turn_citation_select on public.analyst_turn_citation
  using (((tenant_id = (select current_tenant_id())) AND (EXISTS ( SELECT 1
   FROM analyst_turn t
  WHERE ((t.tenant_id = analyst_turn_citation.tenant_id) AND (t.id = analyst_turn_citation.turn_id) AND ((t.creating_member_id = current_membership_id()) OR (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))))));

alter policy approval_delegation_tenant_isolation on public.approval_delegation
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy approval_step_scoped_visibility on public.approval_step
  using (((tenant_id = (select current_tenant_id())) AND ((( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (assigned_membership_id = current_membership_id()) OR (EXISTS ( SELECT 1
   FROM purchase_request
  WHERE ((purchase_request.tenant_id = approval_step.tenant_id) AND (purchase_request.id = approval_step.purchase_request_id) AND (purchase_request.requested_by_membership_id = current_membership_id())))))));

alter policy approval_step_tenant_isolation on public.approval_step
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy audit_event_append on public.audit_event
  with check ((tenant_id = (select current_tenant_id())));

alter policy audit_event_read on public.audit_event
  using ((tenant_id = (select current_tenant_id())));

alter policy event_insert on public.auto_preparation_event
  with check ((tenant_id = (select current_tenant_id())));

alter policy event_select on public.auto_preparation_event
  using (((tenant_id = (select current_tenant_id())) AND ((current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) OR (EXISTS ( SELECT 1
   FROM auto_preparation_guardrail g
  WHERE ((g.tenant_id = auto_preparation_event.tenant_id) AND (g.id = auto_preparation_event.guardrail_id) AND (g.created_by_membership_id = current_membership_id())))) OR (EXISTS ( SELECT 1
   FROM purchase_request pr
  WHERE ((pr.tenant_id = auto_preparation_event.tenant_id) AND (pr.id = auto_preparation_event.purchase_request_id)))))));

alter policy guardrail_delete on public.auto_preparation_guardrail
  using (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = 'owner'::text)));

alter policy guardrail_insert on public.auto_preparation_guardrail
  with check (((tenant_id = (select current_tenant_id())) AND (created_by_membership_id = current_membership_id()) AND (current_membership_role() = 'owner'::text)));

alter policy guardrail_select on public.auto_preparation_guardrail
  using (((tenant_id = (select current_tenant_id())) AND ((created_by_membership_id = current_membership_id()) OR (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])))));

alter policy guardrail_update on public.auto_preparation_guardrail
  using (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = 'owner'::text)))
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = 'owner'::text)));

alter policy basket_split_job_member_select on public.basket_split_job
  using ((tenant_id = (select current_tenant_id())));

alter policy basket_split_job_owner_buyer_delete on public.basket_split_job
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy basket_split_job_owner_buyer_insert on public.basket_split_job
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy basket_split_job_owner_buyer_update on public.basket_split_job
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy tenant_isolation on public.billing_account
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy branch_scoped_visibility on public.branch
  using (((tenant_id = (select current_tenant_id())) AND ((( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = branch.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = branch.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = branch.id)))))));

alter policy branch_tenant_isolation on public.branch
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy branch_role_assignment_tenant_isolation on public.branch_role_assignment
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy branch_role_assignment_visibility on public.branch_role_assignment
  using (((tenant_id = (select current_tenant_id())) AND ((( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (membership_id = current_membership_id()))));

alter policy budget_scoped_visibility on public.budget
  using (((tenant_id = (select current_tenant_id())) AND ((scope = 'organisation'::budget_scope) OR (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = budget.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR ((scope = 'branch'::budget_scope) AND (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = budget.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = budget.branch_id))))) OR ((scope = 'cost_centre'::budget_scope) AND (EXISTS ( SELECT 1
   FROM cost_centre
  WHERE ((cost_centre.tenant_id = budget.tenant_id) AND (cost_centre.id = budget.cost_centre_id) AND ((cost_centre.branch_id IS NULL) OR (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = cost_centre.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = cost_centre.branch_id))))))))))));

alter policy budget_tenant_isolation on public.budget
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy catalogue_imports_owner_buyer_insert on public.catalogue_imports
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy catalogue_imports_owner_buyer_update on public.catalogue_imports
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy catalogue_imports_tenant_select on public.catalogue_imports
  using ((tenant_id = (select current_tenant_id())));

alter policy catalogue_refresh_review_owner_buyer_update on public.catalogue_refresh_review
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (((status = 'processing'::text) AND (reviewed_by IS NULL) AND (reviewed_at IS NULL)) OR ((status = ANY (ARRAY['approved'::text, 'rejected'::text])) AND (reviewed_by = current_membership_id()) AND (reviewed_at IS NOT NULL)))));

alter policy catalogue_refresh_review_tenant_select on public.catalogue_refresh_review
  using ((tenant_id = (select current_tenant_id())));

alter policy cost_centre_scoped_visibility on public.cost_centre
  using (((tenant_id = (select current_tenant_id())) AND ((branch_id IS NULL) OR (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = cost_centre.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = cost_centre.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = cost_centre.branch_id)))))));

alter policy cost_centre_tenant_isolation on public.cost_centre
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy delivery_quality_issue_scoped_visibility on public.delivery_quality_issue
  using (((tenant_id = (select current_tenant_id())) AND (EXISTS ( SELECT 1
   FROM purchase_request
  WHERE ((purchase_request.tenant_id = delivery_quality_issue.tenant_id) AND (purchase_request.id = delivery_quality_issue.purchase_request_id) AND ((( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (purchase_request.requested_by_membership_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = purchase_request.branch_id))))))))));

alter policy delivery_quality_issue_tenant_isolation on public.delivery_quality_issue
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy delivery_quality_issue_photo_scoped_visibility on public.delivery_quality_issue_photo
  using (((tenant_id = (select current_tenant_id())) AND (EXISTS ( SELECT 1
   FROM (delivery_quality_issue
     JOIN purchase_request ON (((purchase_request.tenant_id = delivery_quality_issue.tenant_id) AND (purchase_request.id = delivery_quality_issue.purchase_request_id))))
  WHERE ((delivery_quality_issue.tenant_id = delivery_quality_issue_photo.tenant_id) AND (delivery_quality_issue.id = delivery_quality_issue_photo.delivery_quality_issue_id) AND ((( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (purchase_request.requested_by_membership_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = purchase_request.branch_id))))))))));

alter policy delivery_quality_issue_photo_tenant_isolation on public.delivery_quality_issue_photo
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy delivery_receipt_owner_buyer_insert on public.delivery_receipt
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy delivery_receipt_tenant_select on public.delivery_receipt
  using ((tenant_id = (select current_tenant_id())));

alter policy delivery_receipt_line_owner_buyer_insert on public.delivery_receipt_line
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy delivery_receipt_line_tenant_select on public.delivery_receipt_line
  using ((tenant_id = (select current_tenant_id())));

alter policy demand_forecast_owner_buyer_insert on public.demand_forecast
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy demand_forecast_tenant_select on public.demand_forecast
  using ((tenant_id = (select current_tenant_id())));

alter policy device_registration_tenant_isolation on public.device_registration
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy digest_subscription_member_delete on public.digest_subscription
  using (((tenant_id = (select current_tenant_id())) AND (membership_id = current_membership_id())));

alter policy digest_subscription_member_insert on public.digest_subscription
  with check (((tenant_id = (select current_tenant_id())) AND (membership_id = current_membership_id())));

alter policy digest_subscription_member_select on public.digest_subscription
  using (((tenant_id = (select current_tenant_id())) AND ((membership_id = current_membership_id()) OR (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text))));

alter policy digest_subscription_member_update on public.digest_subscription
  using (((tenant_id = (select current_tenant_id())) AND (membership_id = current_membership_id())))
  with check (((tenant_id = (select current_tenant_id())) AND (membership_id = current_membership_id())));

alter policy tenant_isolation on public.document
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.export_job
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.extraction_job
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy feedback_attachment_insert on public.feedback_attachment
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() IS NOT NULL) AND (EXISTS ( SELECT 1
   FROM feedback_submission s
  WHERE ((s.id = feedback_attachment.submission_id) AND (s.tenant_id = feedback_attachment.tenant_id) AND (s.submitter_user_id = current_user_id()))))));

alter policy feedback_attachment_select on public.feedback_attachment
  using ((((tenant_id = (select current_tenant_id())) AND (EXISTS ( SELECT 1
   FROM feedback_submission s
  WHERE ((s.id = feedback_attachment.submission_id) AND (s.tenant_id = feedback_attachment.tenant_id))))) OR is_platform_operator()));

alter policy feedback_delete_own_new on public.feedback_submission
  using (((tenant_id = (select current_tenant_id())) AND (current_membership_role() IS NOT NULL) AND (submitter_user_id = current_user_id()) AND (status = 'new'::feedback_status)));

alter policy feedback_insert_member on public.feedback_submission
  with check (((tenant_id = (select current_tenant_id())) AND (submitter_user_id = current_user_id()) AND (current_membership_role() IS NOT NULL) AND (member_role = current_membership_role()) AND (is_demo = ( SELECT t.is_demo
   FROM tenant t
  WHERE (t.id = feedback_submission.tenant_id))) AND (status = 'new'::feedback_status) AND (labels = '{}'::text[]) AND (status_changed_at IS NULL) AND (status_changed_by IS NULL)));

alter policy feedback_select_own_or_owner on public.feedback_submission
  using (((tenant_id = (select current_tenant_id())) AND (current_membership_role() IS NOT NULL) AND ((submitter_user_id = current_user_id()) OR (current_membership_role() = 'owner'::text))));

alter policy tenant_isolation on public.field_extraction
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.import_job
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy ingestion_email_log_tenant_isolation on public.ingestion_email_log
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy ingestion_jobs_tenant_isolation on public.ingestion_jobs
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy landed_cost_append on public.landed_cost
  with check ((tenant_id = (select current_tenant_id())));

alter policy landed_cost_read on public.landed_cost
  using ((tenant_id = (select current_tenant_id())));

alter policy low_stock_report_scoped_visibility on public.low_stock_report
  using (((tenant_id = (select current_tenant_id())) AND ((( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (member_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = low_stock_report.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = low_stock_report.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = low_stock_report.branch_id)))))));

alter policy low_stock_report_tenant_isolation on public.low_stock_report
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy match_bulk_confirmation_append on public.match_bulk_confirmation
  with check ((tenant_id = (select current_tenant_id())));

alter policy match_bulk_confirmation_read on public.match_bulk_confirmation
  using ((tenant_id = (select current_tenant_id())));

alter policy match_candidate_append on public.match_candidate
  with check ((tenant_id = (select current_tenant_id())));

alter policy match_candidate_read on public.match_candidate
  using ((tenant_id = (select current_tenant_id())));

alter policy match_decision_append on public.match_decision
  with check ((tenant_id = (select current_tenant_id())));

alter policy match_decision_read on public.match_decision
  using ((tenant_id = (select current_tenant_id())));

alter policy match_resolution_idempotency_append on public.match_resolution_idempotency
  with check ((tenant_id = (select current_tenant_id())));

alter policy match_resolution_idempotency_read on public.match_resolution_idempotency
  using ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.match_task
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy member_invitation_owner_insert on public.member_invitation
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = 'owner'::text) AND (invited_by = current_membership_id()) AND (status = 'pending'::member_invitation_status)));

alter policy member_invitation_owner_select on public.member_invitation
  using (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = 'owner'::text)));

alter policy member_invitation_owner_update on public.member_invitation
  using (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = 'owner'::text)))
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = 'owner'::text) AND (status = ANY (ARRAY['pending'::member_invitation_status, 'revoked'::member_invitation_status]))));

alter policy membership_select on public.membership
  using ((tenant_id = (select current_tenant_id())));

alter policy membership_update on public.membership
  using (((tenant_id = (select current_tenant_id())) AND ((user_id = current_user_id()) OR (current_membership_role() = 'owner'::text))))
  with check ((tenant_id = (select current_tenant_id())));

alter policy negotiation_brief_owner_buyer_insert on public.negotiation_brief
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy negotiation_brief_tenant_select on public.negotiation_brief
  using ((tenant_id = (select current_tenant_id())));

alter policy negotiation_brief_action_owner_buyer_insert on public.negotiation_brief_action
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy negotiation_brief_action_tenant_select on public.negotiation_brief_action
  using ((tenant_id = (select current_tenant_id())));

alter policy negotiation_brief_item_owner_buyer_insert on public.negotiation_brief_item
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy negotiation_brief_item_tenant_select on public.negotiation_brief_item
  using ((tenant_id = (select current_tenant_id())));

alter policy negotiation_brief_item_evidence_owner_buyer_insert on public.negotiation_brief_item_evidence
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy negotiation_brief_item_evidence_tenant_select on public.negotiation_brief_item_evidence
  using ((tenant_id = (select current_tenant_id())));

alter policy offer_refresh_schedule_owner_buyer_insert on public.offer_refresh_schedule
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy offer_refresh_schedule_owner_buyer_update on public.offer_refresh_schedule
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy offer_refresh_schedule_tenant_select on public.offer_refresh_schedule
  using ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.pack_definition
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy pos_connection_owner_insert on public.pos_connection
  with check (((tenant_id = (select current_tenant_id())) AND (connected_by = current_membership_id()) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)));

alter policy pos_connection_owner_update on public.pos_connection
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)));

alter policy pos_connection_tenant_select on public.pos_connection
  using ((tenant_id = (select current_tenant_id())));

alter policy pos_connection_worker_update on public.pos_connection
  using (((tenant_id = (select current_tenant_id())) AND (current_member_role() IS NULL)))
  with check (((tenant_id = (select current_tenant_id())) AND (current_member_role() IS NULL)));

alter policy pos_product_match_automatic_delete on public.pos_product_match
  using (((tenant_id = (select current_tenant_id())) AND (match_method = 'automatic'::match_method)));

alter policy pos_product_match_automatic_insert on public.pos_product_match
  with check (((tenant_id = (select current_tenant_id())) AND (match_method = 'automatic'::match_method) AND (matched_by IS NULL)));

alter policy pos_product_match_owner_buyer_delete on public.pos_product_match
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy pos_product_match_owner_buyer_insert on public.pos_product_match
  with check (((tenant_id = (select current_tenant_id())) AND (match_method = 'manual'::match_method) AND (matched_by = current_membership_id()) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy pos_product_match_tenant_select on public.pos_product_match
  using ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.product_alias
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.product_substitute
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy purchase_bill_match_automatic_delete on public.purchase_bill_match
  using (((tenant_id = (select current_tenant_id())) AND (match_method = 'automatic'::match_method) AND (current_member_role() IS NULL)));

alter policy purchase_bill_match_automatic_insert on public.purchase_bill_match
  with check (((tenant_id = (select current_tenant_id())) AND (match_method = 'automatic'::match_method) AND (matched_by IS NULL) AND (current_member_role() IS NULL)));

alter policy purchase_bill_match_owner_buyer_delete on public.purchase_bill_match
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_bill_match_owner_buyer_insert on public.purchase_bill_match
  with check (((tenant_id = (select current_tenant_id())) AND (match_method = 'manual'::match_method) AND (matched_by = current_membership_id()) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_bill_match_tenant_select on public.purchase_bill_match
  using ((tenant_id = (select current_tenant_id())));

alter policy purchase_order_owner_buyer_insert on public.purchase_order
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (status = 'draft'::purchase_order_status)));

alter policy purchase_order_owner_buyer_update on public.purchase_order
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_order_tenant_select on public.purchase_order
  using ((tenant_id = (select current_tenant_id())));

alter policy purchase_order_edit_idempotency_owner_buyer_insert on public.purchase_order_edit_idempotency
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_order_edit_idempotency_owner_buyer_select on public.purchase_order_edit_idempotency
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_order_line_owner_buyer_delete on public.purchase_order_line
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM purchase_order po
  WHERE ((po.tenant_id = purchase_order_line.tenant_id) AND (po.id = purchase_order_line.purchase_order_id) AND (po.status = 'draft'::purchase_order_status))))));

alter policy purchase_order_line_owner_buyer_insert on public.purchase_order_line
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM purchase_order po
  WHERE ((po.tenant_id = purchase_order_line.tenant_id) AND (po.id = purchase_order_line.purchase_order_id) AND (po.status = 'draft'::purchase_order_status))))));

alter policy purchase_order_line_owner_buyer_update on public.purchase_order_line
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM purchase_order po
  WHERE ((po.tenant_id = purchase_order_line.tenant_id) AND (po.id = purchase_order_line.purchase_order_id) AND (po.status = 'draft'::purchase_order_status))))))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM purchase_order po
  WHERE ((po.tenant_id = purchase_order_line.tenant_id) AND (po.id = purchase_order_line.purchase_order_id) AND (po.status = 'draft'::purchase_order_status))))));

alter policy purchase_order_line_tenant_select on public.purchase_order_line
  using ((tenant_id = (select current_tenant_id())));

alter policy purchase_record_insert on public.purchase_record
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (recorded_by = current_membership_id()) AND ((purchase_order_line_id IS NULL) OR (EXISTS ( SELECT 1
   FROM (purchase_order_line pol
     JOIN purchase_order po ON (((po.tenant_id = pol.tenant_id) AND (po.id = pol.purchase_order_id))))
  WHERE ((pol.tenant_id = purchase_record.tenant_id) AND (pol.id = purchase_record.purchase_order_line_id) AND (po.status = ANY (ARRAY['submitted'::purchase_order_status, 'confirmed'::purchase_order_status, 'partially_received'::purchase_order_status, 'received'::purchase_order_status, 'closed'::purchase_order_status]))))))));

alter policy purchase_record_select on public.purchase_record
  using ((tenant_id = (select current_tenant_id())));

alter policy purchase_request_scoped_visibility on public.purchase_request
  using (((tenant_id = (select current_tenant_id())) AND ((( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (requested_by_membership_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = purchase_request.branch_id)))))));

alter policy purchase_request_tenant_isolation on public.purchase_request
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy purchase_request_group_insert on public.purchase_request_group
  with check (((tenant_id = (select current_tenant_id())) AND (created_by_membership_id = current_membership_id()) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy purchase_request_group_scoped_visibility on public.purchase_request_group
  using (((tenant_id = (select current_tenant_id())) AND ((( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (created_by_membership_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = purchase_request_group.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
   FROM branch_role_assignment
  WHERE ((branch_role_assignment.tenant_id = purchase_request_group.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = purchase_request_group.branch_id)))))));

alter policy purchase_request_group_select on public.purchase_request_group
  using ((tenant_id = (select current_tenant_id())));

alter policy purchase_request_line_scoped_visibility on public.purchase_request_line
  using (((tenant_id = (select current_tenant_id())) AND (EXISTS ( SELECT 1
   FROM purchase_request
  WHERE ((purchase_request.tenant_id = purchase_request_line.tenant_id) AND (purchase_request.id = purchase_request_line.purchase_request_id) AND ((( SELECT current_membership_role() AS current_membership_role) = 'owner'::text) OR (purchase_request.requested_by_membership_id = current_membership_id()) OR (NOT (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()))))) OR (EXISTS ( SELECT 1
           FROM branch_role_assignment
          WHERE ((branch_role_assignment.tenant_id = purchase_request.tenant_id) AND (branch_role_assignment.membership_id = current_membership_id()) AND (branch_role_assignment.branch_id = purchase_request.branch_id))))))))));

alter policy purchase_request_line_tenant_isolation on public.purchase_request_line
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy push_notification_tenant_isolation on public.push_notification
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.quotation
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.quotation_line
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy reconciliation_discrepancy_owner_buyer_update on public.reconciliation_discrepancy
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy reconciliation_discrepancy_tenant_select on public.reconciliation_discrepancy
  using ((tenant_id = (select current_tenant_id())));

alter policy reconciliation_discrepancy_worker_insert on public.reconciliation_discrepancy
  with check (((tenant_id = (select current_tenant_id())) AND (current_member_role() IS NULL)));

alter policy reconciliation_discrepancy_worker_update on public.reconciliation_discrepancy
  using (((tenant_id = (select current_tenant_id())) AND (current_member_role() IS NULL)))
  with check (((tenant_id = (select current_tenant_id())) AND (current_member_role() IS NULL)));

alter policy reorder_proposal_owner_buyer_insert on public.reorder_proposal
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy reorder_proposal_owner_buyer_update on public.reorder_proposal
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy reorder_proposal_tenant_select on public.reorder_proposal
  using ((tenant_id = (select current_tenant_id())));

alter policy report_schedule_owner_buyer_delete on public.report_schedule
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy report_schedule_owner_buyer_insert on public.report_schedule
  with check (((tenant_id = (select current_tenant_id())) AND (created_by_membership_id = current_membership_id()) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy report_schedule_owner_buyer_update on public.report_schedule
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy report_schedule_tenant_select on public.report_schedule
  using ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.review_task
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy rfq_delete on public.rfq
  using (((tenant_id = (select current_tenant_id())) AND (created_by_membership_id = current_membership_id()) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy rfq_insert on public.rfq
  with check (((tenant_id = (select current_tenant_id())) AND (created_by_membership_id = current_membership_id()) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy rfq_select on public.rfq
  using (((tenant_id = (select current_tenant_id())) AND ((created_by_membership_id = current_membership_id()) OR (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text])))));

alter policy rfq_update on public.rfq
  using (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND ((created_by_membership_id = current_membership_id()) OR (current_membership_role() = 'owner'::text))))
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND ((created_by_membership_id = current_membership_id()) OR (current_membership_role() = 'owner'::text))));

alter policy rfq_line_delete on public.rfq_line
  using (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_line.tenant_id) AND (r.id = rfq_line.rfq_id) AND (r.created_by_membership_id = current_membership_id()))))));

alter policy rfq_line_insert on public.rfq_line
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_line.tenant_id) AND (r.id = rfq_line.rfq_id) AND (r.created_by_membership_id = current_membership_id()))))));

alter policy rfq_line_select on public.rfq_line
  using (((tenant_id = (select current_tenant_id())) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_line.tenant_id) AND (r.id = rfq_line.rfq_id) AND ((r.created_by_membership_id = current_membership_id()) OR (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))))));

alter policy rfq_line_update on public.rfq_line
  using (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_line.tenant_id) AND (r.id = rfq_line.rfq_id) AND (r.created_by_membership_id = current_membership_id()))))))
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_line.tenant_id) AND (r.id = rfq_line.rfq_id) AND (r.created_by_membership_id = current_membership_id()))))));

alter policy rfq_link_request_tenant on public.rfq_link_request
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy rfq_recipient_delete on public.rfq_recipient
  using (((tenant_id = (select current_tenant_id())) AND (status <> 'manual'::text) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_recipient.tenant_id) AND (r.id = rfq_recipient.rfq_id) AND (r.created_by_membership_id = current_membership_id()))))));

alter policy rfq_recipient_insert on public.rfq_recipient
  with check (((tenant_id = (select current_tenant_id())) AND (status <> 'manual'::text) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_recipient.tenant_id) AND (r.id = rfq_recipient.rfq_id) AND (r.created_by_membership_id = current_membership_id()))))));

alter policy rfq_recipient_select on public.rfq_recipient
  using (((tenant_id = (select current_tenant_id())) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_recipient.tenant_id) AND (r.id = rfq_recipient.rfq_id) AND ((r.created_by_membership_id = current_membership_id()) OR (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))))));

alter policy rfq_recipient_update on public.rfq_recipient
  using (((tenant_id = (select current_tenant_id())) AND (status <> 'manual'::text) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_recipient.tenant_id) AND (r.id = rfq_recipient.rfq_id) AND ((r.created_by_membership_id = current_membership_id()) OR (current_membership_role() = 'owner'::text)))))))
  with check (((tenant_id = (select current_tenant_id())) AND (status <> 'manual'::text) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (EXISTS ( SELECT 1
   FROM rfq r
  WHERE ((r.tenant_id = rfq_recipient.tenant_id) AND (r.id = rfq_recipient.rfq_id) AND ((r.created_by_membership_id = current_membership_id()) OR (current_membership_role() = 'owner'::text)))))));

alter policy rfq_response_select on public.rfq_response
  using (((tenant_id = (select current_tenant_id())) AND (EXISTS ( SELECT 1
   FROM (rfq_recipient rr
     JOIN rfq r ON (((r.tenant_id = rr.tenant_id) AND (r.id = rr.rfq_id))))
  WHERE ((rr.tenant_id = rfq_response.tenant_id) AND (rr.id = rfq_response.rfq_recipient_id) AND ((r.created_by_membership_id = current_membership_id()) OR (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))))))));

alter policy saving_record_insert on public.saving_record
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (status = 'pending'::saving_record_status) AND (verified_by IS NULL) AND (verified_at IS NULL)));

alter policy saving_record_select on public.saving_record
  using ((tenant_id = (select current_tenant_id())));

alter policy saving_record_update on public.saving_record
  using (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (status = 'pending'::saving_record_status)))
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (status = 'verified'::saving_record_status) AND (verified_by = current_membership_id()) AND (verified_at IS NOT NULL)));

alter policy saving_reversal_insert on public.saving_reversal
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = ANY (ARRAY['owner'::text, 'buyer'::text])) AND (reversed_by = current_membership_id()) AND (EXISTS ( SELECT 1
   FROM (((saving_record sr
     JOIN purchase_record pr ON (((pr.tenant_id = sr.tenant_id) AND (pr.id = sr.purchase_record_id))))
     JOIN purchase_order_line pol ON (((pol.tenant_id = pr.tenant_id) AND (pol.id = pr.purchase_order_line_id))))
     JOIN purchase_order po ON (((po.tenant_id = pol.tenant_id) AND (po.id = pol.purchase_order_id))))
  WHERE ((sr.tenant_id = saving_reversal.tenant_id) AND (sr.id = saving_reversal.saving_record_id) AND (po.id = saving_reversal.purchase_order_id) AND (((po.status = 'cancelled'::purchase_order_status) AND (saving_reversal.reason = 'order_cancelled'::text)) OR ((po.status = 'draft'::purchase_order_status) AND (saving_reversal.reason = 'order_withdrawn'::text) AND (pr.recording_source = 'order_submitted'::text) AND (sr.status = 'pending'::saving_record_status)) OR ((po.status = ANY (ARRAY['submitted'::purchase_order_status, 'confirmed'::purchase_order_status, 'partially_received'::purchase_order_status, 'received'::purchase_order_status, 'closed'::purchase_order_status])) AND (saving_reversal.reason = 'corrected'::text) AND (pr.recording_source = 'order_submitted'::text) AND (sr.status = 'pending'::saving_record_status))))))));

alter policy saving_reversal_select on public.saving_reversal
  using ((tenant_id = (select current_tenant_id())));

alter policy tenant_isolation on public.supplier
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy supplier_commercial_term_owner_buyer_insert on public.supplier_commercial_term
  with check (((tenant_id = (select current_tenant_id())) AND (created_by_membership_id = current_membership_id()) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_commercial_term_tenant_select on public.supplier_commercial_term
  using ((tenant_id = (select current_tenant_id())));

alter policy supplier_confirmation_owner_buyer_insert on public.supplier_confirmation
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_confirmation_tenant_select on public.supplier_confirmation
  using ((tenant_id = (select current_tenant_id())));

alter policy supplier_confirmation_line_owner_buyer_insert on public.supplier_confirmation_line
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_confirmation_line_tenant_select on public.supplier_confirmation_line
  using ((tenant_id = (select current_tenant_id())));

alter policy supplier_iq_recompute_idempotency_owner_buyer_insert on public.supplier_iq_recompute_idempotency
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_iq_recompute_idempotency_tenant_select on public.supplier_iq_recompute_idempotency
  using ((tenant_id = (select current_tenant_id())));

alter policy supplier_scorecard_evidence_owner_buyer_insert on public.supplier_scorecard_evidence
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_scorecard_evidence_tenant_select on public.supplier_scorecard_evidence
  using ((tenant_id = (select current_tenant_id())));

alter policy supplier_scorecard_metric_owner_buyer_insert on public.supplier_scorecard_metric
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_scorecard_metric_tenant_select on public.supplier_scorecard_metric
  using ((tenant_id = (select current_tenant_id())));

alter policy supplier_scorecard_snapshot_owner_buyer_insert on public.supplier_scorecard_snapshot
  with check (((tenant_id = (select current_tenant_id())) AND ((computed_by_membership_id IS NULL) OR (computed_by_membership_id = current_membership_id())) AND (( SELECT current_membership_role() AS current_membership_role) = ANY (ARRAY['owner'::text, 'buyer'::text]))));

alter policy supplier_scorecard_snapshot_tenant_select on public.supplier_scorecard_snapshot
  using ((tenant_id = (select current_tenant_id())));

alter policy synced_bill_tenant_insert on public.synced_bill
  with check ((tenant_id = (select current_tenant_id())));

alter policy synced_bill_tenant_select on public.synced_bill
  using ((tenant_id = (select current_tenant_id())));

alter policy synced_bill_tenant_update on public.synced_bill
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy synced_bill_line_tenant_delete on public.synced_bill_line
  using ((tenant_id = (select current_tenant_id())));

alter policy synced_bill_line_tenant_insert on public.synced_bill_line
  with check ((tenant_id = (select current_tenant_id())));

alter policy synced_bill_line_tenant_select on public.synced_bill_line
  using ((tenant_id = (select current_tenant_id())));

alter policy synced_bill_line_tenant_update on public.synced_bill_line
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy synced_product_signal_tenant_insert on public.synced_product_signal
  with check ((tenant_id = (select current_tenant_id())));

alter policy synced_product_signal_tenant_select on public.synced_product_signal
  using ((tenant_id = (select current_tenant_id())));

alter policy synced_product_signal_tenant_update on public.synced_product_signal
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy synced_vendor_tenant_insert on public.synced_vendor
  with check ((tenant_id = (select current_tenant_id())));

alter policy synced_vendor_tenant_select on public.synced_vendor
  using ((tenant_id = (select current_tenant_id())));

alter policy synced_vendor_tenant_update on public.synced_vendor
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy tenant_select on public.tenant
  using ((id = (select current_tenant_id())));

alter policy tenant_update on public.tenant
  using (((id = (select current_tenant_id())) AND (current_membership_role() = 'owner'::text)))
  with check (((id = (select current_tenant_id())) AND (current_membership_role() = 'owner'::text)));

alter policy tenant_email_config_owner_delete on public.tenant_email_config
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)));

alter policy tenant_email_config_owner_insert on public.tenant_email_config
  with check (((tenant_id = (select current_tenant_id())) AND (current_membership_role() = 'owner'::text) AND (created_by = current_membership_id()) AND (split_part(forwarding_address, '@'::text, 1) = ( SELECT t.slug
   FROM tenant t
  WHERE (t.id = tenant_email_config.tenant_id)))));

alter policy tenant_email_config_owner_update on public.tenant_email_config
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)));

alter policy tenant_email_config_tenant_select on public.tenant_email_config
  using ((tenant_id = (select current_tenant_id())));

alter policy three_way_match_tenant_select on public.three_way_match
  using ((tenant_id = (select current_tenant_id())));

alter policy three_way_match_worker_insert on public.three_way_match
  with check (((tenant_id = (select current_tenant_id())) AND (current_member_role() IS NULL)));

alter policy three_way_match_worker_update on public.three_way_match
  using (((tenant_id = (select current_tenant_id())) AND (current_member_role() IS NULL)))
  with check (((tenant_id = (select current_tenant_id())) AND (current_member_role() IS NULL)));

alter policy threshold_rule_tenant_isolation on public.threshold_rule
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy webhook_delivery_owner_select on public.webhook_delivery
  using ((tenant_id = (select current_tenant_id())));

alter policy webhook_subscription_owner_insert on public.webhook_subscription
  with check (((tenant_id = (select current_tenant_id())) AND (created_by = current_membership_id()) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)));

alter policy webhook_subscription_owner_select on public.webhook_subscription
  using ((tenant_id = (select current_tenant_id())));

alter policy webhook_subscription_owner_update on public.webhook_subscription
  using (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)))
  with check (((tenant_id = (select current_tenant_id())) AND (( SELECT current_membership_role() AS current_membership_role) = 'owner'::text)));

alter policy tenant_isolation on public.workspace_product
  using ((tenant_id = (select current_tenant_id())))
  with check ((tenant_id = (select current_tenant_id())));

alter policy exports_tenant_isolation on storage.objects
  using (((bucket_id = 'exports'::text) AND ((select current_tenant_id()) IS NOT NULL) AND ((storage.foldername(name))[1] = ((select current_tenant_id()))::text)))
  with check (((bucket_id = 'exports'::text) AND ((select current_tenant_id()) IS NOT NULL) AND ((storage.foldername(name))[1] = ((select current_tenant_id()))::text)));

alter policy feedback_attachments_tenant_insert on storage.objects
  with check (((bucket_id = 'feedback-attachments'::text) AND ((select current_tenant_id()) IS NOT NULL) AND ((storage.foldername(name))[2] = ((select current_tenant_id()))::text)));

alter policy ingestion_raw_tenant_isolation on storage.objects
  using (((bucket_id = 'ingestion-raw'::text) AND ((select current_tenant_id()) IS NOT NULL) AND ((storage.foldername(name))[1] = ((select current_tenant_id()))::text)))
  with check (((bucket_id = 'ingestion-raw'::text) AND ((select current_tenant_id()) IS NOT NULL) AND ((storage.foldername(name))[1] = ((select current_tenant_id()))::text)));

alter policy quality_issue_photos_tenant_isolation on storage.objects
  using (((bucket_id = 'quality-issue-photos'::text) AND ((select current_tenant_id()) IS NOT NULL) AND ((storage.foldername(name))[2] = ((select current_tenant_id()))::text)))
  with check (((bucket_id = 'quality-issue-photos'::text) AND ((select current_tenant_id()) IS NOT NULL) AND ((storage.foldername(name))[2] = ((select current_tenant_id()))::text)));

alter policy quotation_documents_tenant_isolation on storage.objects
  using (((bucket_id = 'quotation-documents'::text) AND ((select current_tenant_id()) IS NOT NULL) AND ((storage.foldername(name))[2] = ((select current_tenant_id()))::text)))
  with check (((bucket_id = 'quotation-documents'::text) AND ((select current_tenant_id()) IS NOT NULL) AND ((storage.foldername(name))[2] = ((select current_tenant_id()))::text)));
