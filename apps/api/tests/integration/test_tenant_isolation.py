"""Cross-workspace isolation — task T036. THE test this chunk exists to make possible.

Constitution Principle V: isolation is enforced by the database, so that a forgotten
`where tenant_id = ...` in application code cannot leak another business's commercial data.
Testing that against a mock would prove nothing — these run against a real Postgres with the
real migrations, as the real `authenticated` role, carrying a real JWT claim.

FR-030 requires this to run on every proposed change. It is wired into CI as its own named check
so that its failure is never mistaken for an unrelated test failure.

Set TEST_DATABASE_URL to a database with migrations 0001-0035 applied — extended for
002-catalogue-suppliers (T038) to cover workspace_product, pack_definition, supplier,
product_alias and import_job, plus the canonical_product exception; extended again for
003-quotation-inbox-extraction (T063) to cover document, quotation, quotation_line,
field_extraction, extraction_job, review_task, and the Supabase Storage object policy; extended
again for 004-matching-normalisation (T052) to cover match_candidate, match_task, match_decision
and landed_cost, plus the tenant-scoped and shared embedding columns added to workspace_product
and canonical_product respectively; extended again for 005-smart-compare-intelligence to cover
basket_split_job and alert_dismissal — the only two real tables that chunk adds, since offers,
recommendations, price history, and live alert conditions are computed at request time from
already-isolated rows and add no new storage surface; extended again for
006-value-proof-launch to cover purchase_record, saving_record and billing_account, plus the
shared plan exception (mirroring canonical_product — see research.md R5) and the two
Principle-critical immutability triggers a verified saving_record depends on; extended again for
007-organisation-model (T008) to cover branch, cost_centre, budget and branch_role_assignment —
cross-tenant isolation only, since the within-tenant branch-scoped visibility these tables also
enforce (research.md R1) has its own dedicated proof in test_branch_scoped_visibility.py (T036);
extended again for 008-requests-approvals (T008) to cover purchase_request,
purchase_request_line, approval_step, threshold_rule and approval_delegation — cross-tenant
isolation only, same split as R2.0; extended again for 009-mobile-app-mvp (T007) to cover
device_registration, low_stock_report and push_notification — cross-tenant isolation only, same
split as every prior chunk; device_registration's own-row-only visibility (no owner read-all) and
low_stock_report's branch-scoped visibility have their within-tenant proof in
test_branch_scoped_visibility.py, not here; extended again for 011-optimisation-supplier-iq to
cover supplier_commercial_term and supplier_scorecard_snapshot; extended again for
013-automated-ingestion (T034) to cover tenant_email_config, ingestion_email_log,
ingestion_jobs and catalogue_imports — cross-tenant isolation only, matching the split
established for prior chunks (each of these already grants ordinary authenticated-role CRUD
per its own RBAC, proven separately in tests/integration/test_ingestion_*.py; this file's job is
only "another tenant's row is invisible/unwritable-into", not the full RBAC matrix); extended
again for 014-accounting-integration to cover accounting_connection, synced_vendor, synced_bill,
purchase_bill_match and reconciliation_discrepancy; extended again for
015-pos-inventory-integration (T035) to cover pos_connection, synced_product_signal and
pos_product_match — cross-tenant isolation only, same split as every prior chunk.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import nullcontext
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from procurepilot_api.deps import CurrentMember
from procurepilot_api.modules.auth.jwt import MemberRole
from procurepilot_api.modules.offers import basket_service
from procurepilot_api.modules.orders.service import OrdersService

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; needs a Postgres with the migrations applied",
)


class Workspace:
    """One tenant, its owner, and a marker row only that tenant should ever see."""

    def __init__(
        self,
        tenant_id: UUID,
        user_id: UUID,
        membership_id: UUID,
        name: str,
        canonical_product_id: UUID,
        workspace_product_id: UUID,
        supplier_id: UUID,
        document_id: UUID,
        quotation_id: UUID,
        storage_path: str,
        quotation_line_id: UUID,
        basket_split_job_id: UUID,
        alert_dismissal_id: UUID,
        purchase_record_id: UUID,
        saving_record_id: UUID,
        billing_account_id: UUID,
        export_job_id: UUID,
        branch_id: UUID,
        cost_centre_id: UUID,
        budget_id: UUID,
        branch_role_assignment_id: UUID,
        purchase_request_id: UUID,
        purchase_request_line_id: UUID,
        approval_step_id: UUID,
        threshold_rule_id: UUID,
        approval_delegation_id: UUID,
        device_registration_id: UUID,
        low_stock_report_id: UUID,
        push_notification_id: UUID,
        supplier_commercial_term_id: UUID,
        supplier_scorecard_snapshot_id: UUID,
        tenant_email_config_id: UUID,
        ingestion_email_log_id: UUID,
        ingestion_jobs_id: UUID,
        catalogue_import_id: UUID,
        accounting_connection_id: UUID,
        synced_vendor_id: UUID,
        synced_bill_id: UUID,
        purchase_bill_match_id: UUID,
        reconciliation_discrepancy_id: UUID,
        pos_connection_id: UUID,
        synced_product_signal_id: UUID,
        pos_product_match_id: UUID,
        feedback_submission_id: UUID,
        feedback_attachment_id: UUID,
        feedback_storage_path: str,
    ) -> None:
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.membership_id = membership_id
        self.name = name
        self.canonical_product_id = canonical_product_id
        self.workspace_product_id = workspace_product_id
        self.supplier_id = supplier_id
        self.document_id = document_id
        self.quotation_id = quotation_id
        self.storage_path = storage_path
        self.quotation_line_id = quotation_line_id
        self.basket_split_job_id = basket_split_job_id
        self.alert_dismissal_id = alert_dismissal_id
        self.purchase_record_id = purchase_record_id
        self.saving_record_id = saving_record_id
        self.billing_account_id = billing_account_id
        self.export_job_id = export_job_id
        self.branch_id = branch_id
        self.cost_centre_id = cost_centre_id
        self.budget_id = budget_id
        self.branch_role_assignment_id = branch_role_assignment_id
        self.purchase_request_id = purchase_request_id
        self.purchase_request_line_id = purchase_request_line_id
        self.approval_step_id = approval_step_id
        self.threshold_rule_id = threshold_rule_id
        self.approval_delegation_id = approval_delegation_id
        self.device_registration_id = device_registration_id
        self.low_stock_report_id = low_stock_report_id
        self.push_notification_id = push_notification_id
        self.supplier_commercial_term_id = supplier_commercial_term_id
        self.supplier_scorecard_snapshot_id = supplier_scorecard_snapshot_id
        self.tenant_email_config_id = tenant_email_config_id
        self.ingestion_email_log_id = ingestion_email_log_id
        self.ingestion_jobs_id = ingestion_jobs_id
        self.catalogue_import_id = catalogue_import_id
        self.accounting_connection_id = accounting_connection_id
        self.synced_vendor_id = synced_vendor_id
        self.synced_bill_id = synced_bill_id
        self.purchase_bill_match_id = purchase_bill_match_id
        self.reconciliation_discrepancy_id = reconciliation_discrepancy_id
        self.pos_connection_id = pos_connection_id
        self.synced_product_signal_id = synced_product_signal_id
        self.pos_product_match_id = pos_product_match_id
        self.feedback_submission_id = feedback_submission_id
        self.feedback_attachment_id = feedback_attachment_id
        self.feedback_storage_path = feedback_storage_path

    def claims(self) -> str:
        return (
            f'{{"sub":"{self.user_id}","tenant_id":"{self.tenant_id}",'
            f'"role":"authenticated","member_role":"owner"}}'
        )

    def owner(self) -> CurrentMember:
        return CurrentMember(
            tenant_id=self.tenant_id,
            membership_id=self.membership_id,
            user_id=self.user_id,
            email=f"{self.user_id}@example.test",
            role=MemberRole.owner,
        )


def make_workspace(cur: psycopg.Cursor, label: str) -> Workspace:
    tenant_id, user_id, membership_id, invitation_id = uuid4(), uuid4(), uuid4(), uuid4()

    cur.execute(
        "insert into supported_region (code,label_en,label_ar) values ('GB','UK','ب') "
        "on conflict do nothing"
    )
    cur.execute(
        "insert into supported_currency (code,label_en,label_ar) values ('GBP','Pound','ج') "
        "on conflict do nothing"
    )
    cur.execute(
        "insert into supported_tax_model (code,label_en,label_ar,region_code) "
        "values ('uk_vat','UK VAT','ض','GB') on conflict do nothing"
    )
    cur.execute(
        "insert into auth.users (id,email) values (%s,%s)", (user_id, f"{label}@example.test")
    )
    cur.execute(
        "insert into platform_invitation (id,email,token_hash,expires_at) "
        "values (%s,%s,%s, now() + interval '7 days')",
        (invitation_id, f"{label}@example.test", f"hash-{label}"),
    )
    cur.execute(
        "insert into tenant (id,name,slug,region,currency,tax_model,platform_invitation_id) "
        "values (%s,%s,%s,'GB','GBP','uk_vat',%s)",
        (tenant_id, f"{label} Ltd", f"{label}-{tenant_id.hex[:8]}", invitation_id),
    )
    cur.execute(
        "insert into membership (id,tenant_id,user_id,email,role,is_active_workspace) "
        "values (%s,%s,%s,%s,'owner',true)",
        (membership_id, tenant_id, user_id, f"{label}@example.test"),
    )
    # The marker: a private commercial fact belonging to exactly one workspace.
    cur.execute(
        "insert into audit_event (tenant_id,action,outcome,target) values (%s,%s,'success',%s)",
        (tenant_id, f"{label}.secret", f'{{"secret":"{label}-confidential"}}'),
    )

    # Catalogue and supplier data — chunk 4.2 (002-catalogue-suppliers), T038.
    canonical_product_id, workspace_product_id, supplier_id = uuid4(), uuid4(), uuid4()
    cur.execute(
        "insert into supported_base_unit (code,label_en,label_ar,dimension,is_enabled) "
        "values ('each','Each','قطعة','count',true) on conflict do nothing"
    )
    cur.execute(
        "insert into canonical_product (id,name,base_unit) values (%s,%s,'each')",
        (canonical_product_id, f"{label} widget"),
    )
    cur.execute(
        "insert into workspace_product (id,tenant_id,canonical_product_id,tenant_name) "
        "values (%s,%s,%s,%s)",
        (workspace_product_id, tenant_id, canonical_product_id, f"{label} widget"),
    )
    cur.execute(
        "insert into pack_definition (tenant_id,workspace_product_id,pack_count,unit_size) "
        "values (%s,%s,6,5)",
        (tenant_id, workspace_product_id),
    )
    cur.execute(
        "insert into supplier (id,tenant_id,name) values (%s,%s,%s)",
        (supplier_id, tenant_id, f"{label} Supplier Co"),
    )
    cur.execute(
        "insert into product_alias (tenant_id,workspace_product_id,supplier_id,alias_text) "
        "values (%s,%s,%s,%s)",
        (tenant_id, workspace_product_id, supplier_id, f"{label}-supplier-wording"),
    )
    cur.execute(
        "insert into import_job (tenant_id,kind,filename) values (%s,'products',%s)",
        (tenant_id, f"{label}.csv"),
    )

    # Quotation inbox and extraction — chunk 4.3 (003-quotation-inbox-extraction), T063.
    document_id, quotation_id, quotation_line_id = uuid4(), uuid4(), uuid4()
    field_extraction_id, extraction_job_id, review_task_id = uuid4(), uuid4(), uuid4()
    storage_path = f"tenants/{tenant_id}/quotations/{document_id}/{label}.pdf"
    cur.execute(
        "insert into document "
        "(id,tenant_id,storage_bucket,storage_path,mime_type,created_by) "
        "values (%s,%s,'quotation-documents',%s,'application/pdf',%s)",
        (document_id, tenant_id, storage_path, membership_id),
    )
    cur.execute(
        "insert into quotation (id,tenant_id,document_id) values (%s,%s,%s)",
        (quotation_id, tenant_id, document_id),
    )
    cur.execute(
        "insert into quotation_line (id,tenant_id,quotation_id,line_number,original_text) "
        "values (%s,%s,%s,1,%s)",
        (quotation_line_id, tenant_id, quotation_id, f"{label} line item"),
    )
    cur.execute(
        "insert into field_extraction "
        "(id,tenant_id,quotation_id,entity_type,entity_id,field_name,extracted_value,"
        "confidence,extraction_method,model_version) "
        "values (%s,%s,%s,'quotation',%s,'currency','\"GBP\"'::jsonb,0.9,"
        "'structured_parse','test-fixture-v1')",
        (field_extraction_id, tenant_id, quotation_id, quotation_id),
    )
    cur.execute(
        "insert into extraction_job (id,tenant_id,quotation_id) values (%s,%s,%s)",
        (extraction_job_id, tenant_id, quotation_id),
    )
    cur.execute(
        "insert into review_task (id,tenant_id,quotation_id,reason) "
        "values (%s,%s,%s,'low_confidence')",
        (review_task_id, tenant_id, quotation_id),
    )
    cur.execute(
        "insert into storage.objects (bucket_id,name,owner) values ('quotation-documents',%s,%s)",
        (storage_path, user_id),
    )

    # Matching and normalisation — chunk 4.4 (004-matching-normalisation), T052.
    match_candidate_id, match_task_id, match_decision_id, landed_cost_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    cur.execute(
        "insert into match_candidate "
        "(id,tenant_id,quotation_line_id,candidate_workspace_product_id,confidence,reasons,"
        "rank,scoring_version) "
        "values (%s,%s,%s,%s,0.5,'{}'::jsonb,1,'test-fixture-v1')",
        (match_candidate_id, tenant_id, quotation_line_id, workspace_product_id),
    )
    cur.execute(
        "insert into match_task (id,tenant_id,quotation_line_id,reason) "
        "values (%s,%s,%s,'low_confidence')",
        (match_task_id, tenant_id, quotation_line_id),
    )
    cur.execute(
        "insert into match_decision "
        "(id,tenant_id,quotation_line_id,matched_workspace_product_id,"
        "selected_match_candidate_id,outcome,is_automatic,confidence) "
        "values (%s,%s,%s,%s,%s,'same_product',true,0.5)",
        (
            match_decision_id,
            tenant_id,
            quotation_line_id,
            workspace_product_id,
            match_candidate_id,
        ),
    )
    cur.execute(
        "insert into landed_cost "
        "(id,tenant_id,quotation_line_id,match_decision_id,quantity,normalised_base_quantity,"
        "base_unit,unit_price_amount,unit_price_currency,vat_amount,vat_currency,"
        "delivery_fee_amount,delivery_fee_currency,discount_amount,discount_currency,"
        "other_charges_amount,other_charges_currency,total_amount,total_currency,raw_inputs,"
        "rule_version,valid_from) "
        "values (%s,%s,%s,%s,10,10,'each',10,'GBP',2,'GBP',0,'GBP',0,'GBP',0,'GBP',12,'GBP',"
        "'{}'::jsonb,'landed-cost-v1',now())",
        (landed_cost_id, tenant_id, quotation_line_id, match_decision_id),
    )

    # Smart Compare + Intelligence — chunk 4.5 (005-smart-compare-intelligence). Offers,
    # recommendations, price history and live alert conditions add no storage of their own; only
    # these two tables are real.
    second_supplier_id, basket_split_job_id, alert_dismissal_id = uuid4(), uuid4(), uuid4()
    cur.execute(
        "insert into supplier (id,tenant_id,name) values (%s,%s,%s)",
        (second_supplier_id, tenant_id, f"{label} Second Supplier Co"),
    )
    cur.execute(
        "insert into basket_split_job "
        "(id,tenant_id,requested_by,supplier_ids,items,status) "
        "values (%s,%s,%s,%s,%s,'queued')",
        (
            basket_split_job_id,
            tenant_id,
            membership_id,
            [supplier_id, second_supplier_id],
            Jsonb([{"workspace_product_id": str(workspace_product_id), "quantity": "10.000000"}]),
        ),
    )
    cur.execute(
        "insert into alert_dismissal "
        "(id,tenant_id,alert_fingerprint,kind,workspace_product_id,dismissed_by) "
        "values (%s,%s,%s,'recommended_price_expiring',%s,%s)",
        (
            alert_dismissal_id,
            tenant_id,
            f"{label}-fingerprint",
            workspace_product_id,
            membership_id,
        ),
    )

    # Value Proof + Launch Readiness — chunk 4.6 (006-value-proof-launch). purchase_record and
    # saving_record are the product's second append-only entity; kept pending (not verified) here
    # so cleanup can rely on the ordinary cascade rather than the immutability trigger.
    purchase_record_id, saving_record_id, billing_account_id = uuid4(), uuid4(), uuid4()
    cur.execute(
        "insert into purchase_record "
        "(id,tenant_id,workspace_product_id,recorded_by,quantity,base_unit,"
        "unit_price_amount,unit_price_currency,total_paid_amount,total_paid_currency,"
        "delivery_result) "
        "values (%s,%s,%s,%s,10,'each',5,'GBP',50,'GBP','delivered')",
        (purchase_record_id, tenant_id, workspace_product_id, membership_id),
    )
    cur.execute(
        "insert into saving_record "
        "(id,tenant_id,purchase_record_id,workspace_product_id,baseline_policy,"
        "actual_value_amount,actual_value_currency,calculation_version,calculation_inputs,"
        "recorded_by) "
        "values (%s,%s,%s,%s,'none_available',50,'GBP','test-fixture-v1','{}'::jsonb,%s)",
        (saving_record_id, tenant_id, purchase_record_id, workspace_product_id, membership_id),
    )
    cur.execute(
        "insert into billing_account "
        "(id,tenant_id,plan_code,provider_customer_id) "
        "values (%s,%s,'starter',%s)",
        (billing_account_id, tenant_id, f"stub_customer:{tenant_id}"),
    )
    export_job_id = uuid4()
    cur.execute(
        "insert into export_job (id,tenant_id,requested_by,format,filters) "
        "values (%s,%s,%s,'xlsx','{}'::jsonb)",
        (export_job_id, tenant_id, membership_id),
    )

    # Organisation Model — chunk R2.0 (007-organisation-model), T008.
    branch_id, cost_centre_id, budget_id, branch_role_assignment_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    cur.execute(
        "insert into branch (id,tenant_id,name,region) values (%s,%s,%s,'GB')",
        (branch_id, tenant_id, f"{label} Branch"),
    )
    cur.execute(
        "insert into cost_centre (id,tenant_id,name,code,branch_id) values (%s,%s,%s,%s,%s)",
        (cost_centre_id, tenant_id, f"{label} Cost Centre", f"{label}-cc", branch_id),
    )
    cur.execute(
        "insert into budget "
        "(id,tenant_id,amount,currency,period,period_start,scope,branch_id,created_by) "
        "values (%s,%s,1000,'GBP','monthly',date_trunc('month', now()),'branch',%s,%s)",
        (budget_id, tenant_id, branch_id, membership_id),
    )
    cur.execute(
        "insert into branch_role_assignment (id,tenant_id,membership_id,branch_id) "
        "values (%s,%s,%s,%s)",
        (branch_role_assignment_id, tenant_id, membership_id, branch_id),
    )

    # Requests + Approvals — chunk R2.1 (008-requests-approvals), T008.
    (
        purchase_request_id,
        purchase_request_line_id,
        approval_step_id,
        threshold_rule_id,
        approval_delegation_id,
        delegate_user_id,
        delegate_membership_id,
    ) = (uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4())
    cur.execute(
        "insert into purchase_request "
        "(id,tenant_id,branch_id,cost_centre_id,requested_by_membership_id,required_by_date) "
        "values (%s,%s,%s,%s,%s, current_date + interval '7 days')",
        (purchase_request_id, tenant_id, branch_id, cost_centre_id, membership_id),
    )
    cur.execute(
        "insert into purchase_request_line "
        "(id,tenant_id,purchase_request_id,workspace_product_id,quantity,"
        "estimated_unit_price_amount,estimated_unit_price_currency,"
        "estimated_unit_price_source_landed_cost_id) "
        "values (%s,%s,%s,%s,10,10,'GBP',%s)",
        (
            purchase_request_line_id,
            tenant_id,
            purchase_request_id,
            workspace_product_id,
            landed_cost_id,
        ),
    )
    cur.execute(
        "insert into approval_step "
        "(id,tenant_id,purchase_request_id,assigned_membership_id,source,status) "
        "values (%s,%s,%s,%s,'owner_fallback','pending')",
        (approval_step_id, tenant_id, purchase_request_id, membership_id),
    )
    cur.execute(
        "insert into threshold_rule "
        "(id,tenant_id,branch_id,min_amount,currency,approver_membership_id,created_by) "
        "values (%s,%s,%s,0,'GBP',%s,%s)",
        (threshold_rule_id, tenant_id, branch_id, membership_id, membership_id),
    )
    cur.execute(
        "insert into auth.users (id,email) values (%s,%s)",
        (delegate_user_id, f"{label}-delegate@example.test"),
    )
    cur.execute(
        "insert into membership (id,tenant_id,user_id,email,role,is_active_workspace) "
        "values (%s,%s,%s,%s,'approver',false)",
        (delegate_membership_id, tenant_id, delegate_user_id, f"{label}-delegate@example.test"),
    )
    cur.execute(
        "insert into approval_delegation "
        "(id,tenant_id,delegator_membership_id,delegate_membership_id,starts_on,ends_on) "
        "values (%s,%s,%s,%s,current_date,current_date + interval '7 days')",
        (approval_delegation_id, tenant_id, membership_id, delegate_membership_id),
    )

    # Mobile MVP — chunk R2.2 (009-mobile-app-mvp), T007.
    device_registration_id, low_stock_report_id, push_notification_id = (uuid4(), uuid4(), uuid4())
    cur.execute(
        "insert into device_registration (id,tenant_id,member_id,platform,push_token) "
        "values (%s,%s,%s,'ios',%s)",
        (device_registration_id, tenant_id, membership_id, f"{label}-push-token"),
    )
    cur.execute(
        "insert into low_stock_report (id,tenant_id,branch_id,member_id,workspace_product_id) "
        "values (%s,%s,%s,%s,%s)",
        (low_stock_report_id, tenant_id, branch_id, membership_id, workspace_product_id),
    )
    cur.execute(
        "insert into push_notification (id,tenant_id,purchase_request_id,member_id) "
        "values (%s,%s,%s,%s)",
        (push_notification_id, tenant_id, purchase_request_id, membership_id),
    )

    # Optimisation + Supplier IQ - chunk R2.4 (011-optimisation-supplier-iq).
    supplier_commercial_term_id, supplier_scorecard_snapshot_id = uuid4(), uuid4()
    cur.execute(
        "insert into supplier_commercial_term "
        "(id,tenant_id,supplier_id,minimum_order_value_amount,minimum_order_value_currency,"
        "delivery_fee_amount,delivery_fee_currency,free_delivery_threshold_amount,"
        "free_delivery_threshold_currency,quantity_tiers,created_by_membership_id) "
        "values (%s,%s,%s,100,'GBP',10,'GBP',250,'GBP',%s,%s)",
        (
            supplier_commercial_term_id,
            tenant_id,
            supplier_id,
            Jsonb([]),
            membership_id,
        ),
    )
    cur.execute(
        "insert into supplier_scorecard_snapshot "
        "(id,tenant_id,supplier_id,window_start,window_end,rule_version,metrics,risk_score,"
        "source_counts,computed_by_membership_id) "
        "values (%s,%s,%s,current_date - interval '30 days',current_date,"
        "'supplier-iq-v1',%s,%s,%s,%s)",
        (
            supplier_scorecard_snapshot_id,
            tenant_id,
            supplier_id,
            Jsonb({"quality": {"sample_count": 1, "score": "0.900"}}),
            Jsonb({"overall": "0.120", "confidence": "medium"}),
            Jsonb({"delivery_quality_issue": 1}),
            membership_id,
        ),
    )

    # Automated ingestion - chunk R3.0 (013-automated-ingestion).
    tenant_email_config_id, ingestion_email_log_id = uuid4(), uuid4()
    ingestion_jobs_id, catalogue_import_id = uuid4(), uuid4()
    cur.execute(
        "insert into tenant_email_config "
        "(id,tenant_id,forwarding_address,daily_limit,created_by) "
        "values (%s,%s,%s,100,%s)",
        (
            tenant_email_config_id,
            tenant_id,
            f"{label}-{tenant_id.hex[:8]}@ingest.procurepilot.test",
            membership_id,
        ),
    )
    cur.execute(
        "insert into ingestion_email_log "
        "(id,tenant_id,message_id,from_address,from_domain) "
        "values (%s,%s,%s,%s,%s)",
        (
            ingestion_email_log_id,
            tenant_id,
            f"<{label}-{ingestion_email_log_id.hex[:8]}@example.test>",
            f"supplier@{label}.example.test",
            f"{label}.example.test",
        ),
    )
    cur.execute(
        "insert into ingestion_jobs (id,tenant_id,job_type,payload) "
        "values (%s,%s,'email_ingest',%s)",
        (ingestion_jobs_id, tenant_id, Jsonb({"raw_email_path": f"{label}/raw.eml"})),
    )
    cur.execute(
        "insert into catalogue_imports "
        "(id,tenant_id,supplier_id,file_name,file_path,file_size_bytes,file_format,created_by) "
        "values (%s,%s,%s,%s,%s,1024,'csv',%s)",
        (
            catalogue_import_id,
            tenant_id,
            supplier_id,
            f"{label}-catalogue.csv",
            f"{label}/catalogue-imports/{catalogue_import_id}.csv",
            membership_id,
        ),
    )

    # Accounting integration & reconciliation - chunk R3.1 (014-accounting-integration).
    accounting_connection_id = uuid4()
    cur.execute(
        "insert into accounting_connection "
        "(id,tenant_id,provider,realm_id,display_name,access_token,refresh_token,"
        "status,connected_by) "
        "values (%s,%s,'quickbooks',%s,%s,'access-token','refresh-token','active',%s)",
        (
            accounting_connection_id,
            tenant_id,
            f"realm-{label}-{tenant_id.hex[:8]}",
            f"{label} QuickBooks",
            membership_id,
        ),
    )
    synced_vendor_id = uuid4()
    cur.execute(
        "insert into synced_vendor "
        "(id,tenant_id,connection_id,provider_vendor_id,display_name,matched_supplier_id) "
        "values (%s,%s,%s,%s,%s,%s)",
        (
            synced_vendor_id,
            tenant_id,
            accounting_connection_id,
            f"vendor-{label}-{synced_vendor_id.hex[:8]}",
            f"{label} Vendor",
            supplier_id,
        ),
    )
    synced_bill_id = uuid4()
    cur.execute(
        "insert into synced_bill "
        "(id,tenant_id,connection_id,provider_bill_id,vendor_id,matched_supplier_id,"
        "amount,currency,bill_date,provider_status) "
        "values (%s,%s,%s,%s,%s,%s,100,'GBP',current_date,'open')",
        (
            synced_bill_id,
            tenant_id,
            accounting_connection_id,
            f"bill-{label}-{synced_bill_id.hex[:8]}",
            synced_vendor_id,
            supplier_id,
        ),
    )
    purchase_bill_match_id = uuid4()
    cur.execute(
        "insert into purchase_bill_match "
        "(id,tenant_id,synced_bill_id,purchase_record_id,match_method) "
        "values (%s,%s,%s,%s,'automatic')",
        (
            purchase_bill_match_id,
            tenant_id,
            synced_bill_id,
            purchase_record_id,
        ),
    )
    reconciliation_discrepancy_id = uuid4()
    cur.execute(
        "insert into reconciliation_discrepancy "
        "(id,tenant_id,discrepancy_type,synced_bill_id,status) "
        "values (%s,%s,'unmatched_bill',%s,'open')",
        (
            reconciliation_discrepancy_id,
            tenant_id,
            synced_bill_id,
        ),
    )

    # POS & inventory integration - chunk R3.2 (015-pos-inventory-integration).
    pos_connection_id = uuid4()
    cur.execute(
        "insert into pos_connection "
        "(id,tenant_id,provider,external_account_id,external_account_name,"
        "access_token,refresh_token,status,connected_by) "
        "values (%s,%s,'square',%s,%s,'access-token','refresh-token','active',%s)",
        (
            pos_connection_id,
            tenant_id,
            f"merchant-{label}-{pos_connection_id.hex[:8]}",
            f"{label} Square",
            membership_id,
        ),
    )
    synced_product_signal_id = uuid4()
    cur.execute(
        "insert into synced_product_signal "
        "(id,tenant_id,pos_connection_id,external_item_id,external_item_name) "
        "values (%s,%s,%s,%s,%s)",
        (
            synced_product_signal_id,
            tenant_id,
            pos_connection_id,
            f"item-{label}-{synced_product_signal_id.hex[:8]}",
            f"{label} Signal Item",
        ),
    )
    pos_product_match_id = uuid4()
    cur.execute(
        "insert into pos_product_match "
        "(id,tenant_id,synced_product_signal_id,workspace_product_id,match_method) "
        "values (%s,%s,%s,%s,'automatic')",
        (
            pos_product_match_id,
            tenant_id,
            synced_product_signal_id,
            workspace_product_id,
        ),
    )

    # In-app feedback — 025-user-feedback (T006): a submission, an attachment row and a stored
    # object, all under this workspace's own prefix.
    feedback_submission_id, feedback_attachment_id = uuid4(), uuid4()
    feedback_storage_path = f"tenants/{tenant_id}/feedback/{feedback_submission_id}/{label}.png"
    cur.execute(
        "insert into feedback_submission "
        "(id,tenant_id,submitter_user_id,submitter_membership_id,submitter_name,"
        "submitter_email,member_role,text_content,page_path,app_version,locale,is_demo,"
        "idempotency_key) "
        "values (%s,%s,%s,%s,%s,%s,'owner',%s,'/home','test','en',false,%s)",
        (
            feedback_submission_id,
            tenant_id,
            user_id,
            membership_id,
            f"{label} Owner",
            f"{label}@example.test",
            f"{label} private feedback",
            uuid4(),
        ),
    )
    cur.execute(
        "insert into feedback_attachment "
        "(id,tenant_id,submission_id,kind,storage_path,content_type,size_bytes,display_order) "
        "values (%s,%s,%s,'image',%s,'image/png',1024,0)",
        (feedback_attachment_id, tenant_id, feedback_submission_id, feedback_storage_path),
    )
    cur.execute(
        "insert into storage.objects (bucket_id,name,owner) values ('feedback-attachments',%s,%s)",
        (feedback_storage_path, user_id),
    )

    return Workspace(
        tenant_id,
        user_id,
        membership_id,
        f"{label} Ltd",
        canonical_product_id,
        workspace_product_id,
        supplier_id,
        document_id,
        quotation_id,
        storage_path,
        quotation_line_id,
        basket_split_job_id,
        alert_dismissal_id,
        purchase_record_id,
        saving_record_id,
        billing_account_id,
        export_job_id,
        branch_id,
        cost_centre_id,
        budget_id,
        branch_role_assignment_id,
        purchase_request_id,
        purchase_request_line_id,
        approval_step_id,
        threshold_rule_id,
        approval_delegation_id,
        device_registration_id,
        low_stock_report_id,
        push_notification_id,
        supplier_commercial_term_id,
        supplier_scorecard_snapshot_id,
        tenant_email_config_id,
        ingestion_email_log_id,
        ingestion_jobs_id,
        catalogue_import_id,
        accounting_connection_id,
        synced_vendor_id,
        synced_bill_id,
        purchase_bill_match_id,
        reconciliation_discrepancy_id,
        pos_connection_id,
        synced_product_signal_id,
        pos_product_match_id,
        feedback_submission_id,
        feedback_attachment_id,
        feedback_storage_path,
    )


@pytest.fixture
def workspaces() -> Iterator[tuple[psycopg.Connection, Workspace, Workspace]]:
    """Two unrelated businesses on one database — the situation isolation must survive."""
    with psycopg.connect(TEST_DATABASE_URL or "") as conn:
        # make_workspace reads nothing back, so its ~120 inserts can share one round trip.
        with conn.pipeline(), conn.cursor() as cur:
            alpha = make_workspace(cur, "alpha")
            beta = make_workspace(cur, "beta")
        yield conn, alpha, beta
        conn.rollback()


def act_as(cur: psycopg.Cursor, workspace: Workspace) -> None:
    """Become a member of `workspace`, exactly as a real request arrives."""
    cur.execute("set local role authenticated")
    cur.execute("select set_config('request.jwt.claims', %s, true)", (workspace.claims(),))


def act_as_feedback_app(cur: psycopg.Cursor, workspace: Workspace) -> None:
    """Become a member of `workspace` as the API does for the feedback tables (`feedback_app`).

    PostgREST requests arrive as `authenticated` (`act_as`), which has no feedback-table access
    (migration 20261120000100); only the API's own connection can become `feedback_app`.
    """
    cur.execute("set local role feedback_app")
    cur.execute("select set_config('request.jwt.claims', %s, true)", (workspace.claims(),))


def _act_as_tenant_sync(
    conn_or_cur: psycopg.Connection | psycopg.Cursor,
    tenant_id: UUID,
) -> None:
    """Simulate a worker session scoped to `tenant_id` without a member role."""
    if isinstance(conn_or_cur, psycopg.Connection):
        cur = conn_or_cur.cursor()
    else:
        cur = conn_or_cur
    cur.execute("set local role authenticated")
    cur.execute(
        "select set_config('request.jwt.claims', %s, true)",
        (json.dumps({"tenant_id": str(tenant_id), "role": "authenticated"}),),
    )


# --- reads ------------------------------------------------------------------


def test_a_member_sees_only_their_own_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select id from tenant")
        rows = cur.fetchall()
    assert [r[0] for r in rows] == [alpha.tenant_id]


def test_fetching_another_workspace_by_id_looks_like_it_does_not_exist(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """FR-005: never reveal that a record exists but is forbidden."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select id from tenant where id = %s", (beta.tenant_id,))
        assert cur.fetchall() == []


def test_another_workspaces_members_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select count(*) from membership where tenant_id = %s", (beta.tenant_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_audit_history_is_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select action from audit_event")
        actions = {r[0] for r in cur.fetchall()}
    assert "beta.secret" not in actions
    assert "alpha.secret" in actions


def test_a_member_cannot_enumerate_other_workspaces(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Counting must not leak existence either."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select count(*) from tenant")
        row = cur.fetchone()
    assert row is not None and row[0] == 1


# --- writes -----------------------------------------------------------------


def test_a_member_cannot_write_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """WITH CHECK. A USING-only policy would allow this write-then-cannot-read corruption."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into member_invitation "
                "(tenant_id,email,role,token_hash,invited_by,expires_at) "
                "values (%s,'intruder@evil.test','owner','h',%s, now() + interval '7 days')",
                (beta.tenant_id, alpha.membership_id),
            )


def test_a_cross_workspace_update_changes_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Scoped by id, not tenant_id: beta now carries two membership rows (owner + the
    approval-delegation delegate added for 008-requests-approvals, T008), so a tenant_id-only
    filter no longer identifies a single row to assert against."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("update membership set role = 'viewer' where tenant_id = %s", (beta.tenant_id,))
        assert cur.rowcount == 0
        cur.execute("reset role")
        cur.execute("select role from membership where id = %s", (beta.membership_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == "owner"


def test_a_cross_workspace_delete_removes_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """beta carries two membership rows (owner + delegate, T008) — both must survive.

    Since 20261018000010 `authenticated` holds no DELETE on membership at all, so the attempt is
    refused outright rather than matching no rows.
    """
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("savepoint cross_workspace_delete")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute("delete from membership where tenant_id = %s", (beta.tenant_id,))
        cur.execute("rollback to savepoint cross_workspace_delete")
        cur.execute("reset role")
        cur.execute("select count(*) from membership where tenant_id = %s", (beta.tenant_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 2


# --- absent or forged claims ------------------------------------------------


def test_no_tenant_claim_sees_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """A request that resolves to no workspace must be served nothing, not everything."""
    conn, _alpha, _beta = workspaces
    with conn.cursor() as cur:
        cur.execute("set local role authenticated")
        cur.execute("select set_config('request.jwt.claims', '{}', true)")
        cur.execute("select count(*) from tenant")
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_a_malformed_tenant_claim_sees_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, _alpha, _beta = workspaces
    with conn.cursor() as cur:
        cur.execute("set local role authenticated")
        cur.execute("select set_config('request.jwt.claims', '{\"tenant_id\":\"\"}', true)")
        cur.execute("select count(*) from tenant")
        row = cur.fetchone()
    assert row is not None and row[0] == 0


# --- catalogue and suppliers (002-catalogue-suppliers, T038) ----------------


def test_another_workspaces_products_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select id from workspace_product where id = %s", (beta.workspace_product_id,))
        assert cur.fetchall() == []


def test_another_workspaces_pack_definitions_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from pack_definition where workspace_product_id = %s",
            (beta.workspace_product_id,),
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_suppliers_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select id from supplier where id = %s", (beta.supplier_id,))
        assert cur.fetchall() == []


def test_another_workspaces_aliases_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """FR-027: an alias resolves only for the workspace that recorded it."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from product_alias where workspace_product_id = %s",
            (beta.workspace_product_id,),
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_import_jobs_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select count(*) from import_job where tenant_id = %s", (beta.tenant_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_canonical_product_is_shared_across_workspaces_by_design(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The ONE deliberate exception (research.md R5) — must stay an exception, not a leak.

    canonical_product carries no workspace-identifying data, so both workspaces may read both
    rows. If this ever starts failing, it means someone added a workspace-identifying column
    to canonical_product without moving it to workspace_product — check that first.
    """
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from canonical_product where id = any(%s)",
            ([alpha.canonical_product_id, beta.canonical_product_id],),
        )
        seen = {r[0] for r in cur.fetchall()}
    assert seen == {alpha.canonical_product_id, beta.canonical_product_id}


def test_a_member_cannot_write_a_supplier_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into supplier (tenant_id,name) values (%s,'intruder co')",
                (beta.tenant_id,),
            )


def test_a_cross_workspace_supplier_update_changes_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("update supplier set name = 'renamed' where id = %s", (beta.supplier_id,))
        assert cur.rowcount == 0
        cur.execute("reset role")
        cur.execute("select name from supplier where id = %s", (beta.supplier_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == "beta Supplier Co"


# --- quotation inbox and extraction (003-quotation-inbox-extraction, T063) --


def test_another_workspaces_documents_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select id from document where id = %s", (beta.document_id,))
        assert cur.fetchall() == []


def test_another_workspaces_quotations_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select id from quotation where id = %s", (beta.quotation_id,))
        assert cur.fetchall() == []


def test_another_workspaces_quotation_lines_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from quotation_line where quotation_id = %s", (beta.quotation_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_field_extractions_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Constitution Principle I's evidence record is exactly as tenant-private as anything else."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from field_extraction where quotation_id = %s", (beta.quotation_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_extraction_jobs_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from extraction_job where quotation_id = %s", (beta.quotation_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_review_tasks_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """FR-019: the review queue is standalone, but still tenant-private."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from review_task where quotation_id = %s", (beta.quotation_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_a_member_cannot_write_a_quotation_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into quotation (tenant_id,document_id) values (%s,%s)",
                (beta.tenant_id, beta.document_id),
            )


def test_a_cross_workspace_quotation_update_changes_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("update quotation set status = 'refused' where id = %s", (beta.quotation_id,))
        assert cur.rowcount == 0
        cur.execute("reset role")
        cur.execute("select status from quotation where id = %s", (beta.quotation_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == "pending"


def test_storage_object_from_another_workspace_is_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The second isolation boundary (research.md R8): table RLS is not the only guarantee.

    A member of alpha must not be able to read beta's quotation-document object even knowing
    (or guessing) its exact storage path.
    """
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select name from storage.objects where bucket_id = 'quotation-documents' "
            "and name = %s",
            (beta.storage_path,),
        )
        assert cur.fetchall() == []
        cur.execute(
            "select name from storage.objects where bucket_id = 'quotation-documents' "
            "and name = %s",
            (alpha.storage_path,),
        )
        assert cur.fetchall() == [(alpha.storage_path,)]


# --- matching and normalisation (004-matching-normalisation, T052) ---------


def test_another_workspaces_match_candidates_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from match_candidate where quotation_line_id = %s",
            (beta.quotation_line_id,),
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_match_tasks_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """FR-011: the match-resolution queue is standalone, but still tenant-private."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from match_task where quotation_line_id = %s",
            (beta.quotation_line_id,),
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_match_decisions_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from match_decision where quotation_line_id = %s",
            (beta.quotation_line_id,),
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_current_match_decisions_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Spec 023 R5: the view is security_invoker, so match_decision's RLS applies through it."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from current_match_decision where quotation_line_id = %s",
            (beta.quotation_line_id,),
        )
        hidden = cur.fetchone()
        act_as(cur, beta)
        cur.execute(
            "select count(*) from current_match_decision where quotation_line_id = %s",
            (beta.quotation_line_id,),
        )
        own = cur.fetchone()
    assert hidden is not None and hidden[0] == 0
    assert own is not None and own[0] == 1


def test_a_member_cannot_supersede_another_workspaces_match_decision(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, beta)
        cur.execute(
            "select id, matched_workspace_product_id, selected_match_candidate_id "
            "from match_decision where quotation_line_id = %s",
            (beta.quotation_line_id,),
        )
        row = cur.fetchone()
        assert row is not None
        beta_decision_id, beta_product_id, beta_candidate_id = row
        act_as(cur, alpha)
        with pytest.raises((psycopg.errors.CheckViolation, psycopg.errors.ForeignKeyViolation)):
            with conn.transaction():
                cur.execute(
                    "insert into match_decision "
                    "(tenant_id,quotation_line_id,matched_workspace_product_id,"
                    "selected_match_candidate_id,outcome,is_automatic,confidence,"
                    "supersedes_decision_id) "
                    "values (%s,%s,%s,%s,'same_product',true,0.9,%s)",
                    (
                        alpha.tenant_id,
                        beta.quotation_line_id,
                        beta_product_id,
                        beta_candidate_id,
                        beta_decision_id,
                    ),
                )


def test_another_workspaces_request_groups_are_invisible_and_unwritable(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Spec 024: a split's request group is tenant-private and cannot be filed under another
    workspace or against another workspace's RFQ."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        cur.execute("reset role")
        branch_id, rfq_id, job_id, group_id = uuid4(), uuid4(), uuid4(), uuid4()
        cur.execute(
            "insert into branch (id,tenant_id,name) values (%s,%s,'Beta branch')",
            (branch_id, beta.tenant_id),
        )
        cur.execute("select id from membership where tenant_id = %s limit 1", (beta.tenant_id,))
        beta_member = cur.fetchone()[0]
        cur.execute(
            "insert into rfq (id,tenant_id,created_by_membership_id,status,needed_by_date,"
            "idempotency_key) values (%s,%s,%s,'responded',current_date+7,%s)",
            (rfq_id, beta.tenant_id, beta_member, uuid4()),
        )
        cur.execute(
            "insert into basket_split_job (id,tenant_id,requested_by,supplier_ids,items,status) "
            "values (%s,%s,%s,array[gen_random_uuid(),gen_random_uuid()],'[]'::jsonb,'queued')",
            (job_id, beta.tenant_id, beta_member),
        )
        cur.execute(
            "insert into purchase_request_group (id,tenant_id,rfq_id,basket_split_job_id,"
            "branch_id,combined_total_amount,combined_total_currency,idempotency_key,"
            "created_by_membership_id) values (%s,%s,%s,%s,%s,10,'GBP',%s,%s)",
            (group_id, beta.tenant_id, rfq_id, job_id, branch_id, uuid4(), beta_member),
        )
        act_as(cur, alpha)
        cur.execute("select count(*) from purchase_request_group where id = %s", (group_id,))
        visible = cur.fetchone()[0]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                cur.execute(
                    "insert into purchase_request_group (tenant_id,rfq_id,basket_split_job_id,"
                    "branch_id,combined_total_amount,combined_total_currency,idempotency_key,"
                    "created_by_membership_id) values (%s,%s,%s,%s,10,'GBP',%s,%s)",
                    (beta.tenant_id, rfq_id, job_id, branch_id, uuid4(), beta_member),
                )
    assert visible == 0


def test_live_request_lookup_never_answers_for_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Spec 023 FR-005: match_decision_live_request is SECURITY DEFINER but pinned to the caller's
    tenant, so beta's decision id answers null to alpha, as a decision with no request does."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, beta)
        cur.execute(
            "select id from match_decision where quotation_line_id = %s",
            (beta.quotation_line_id,),
        )
        row = cur.fetchone()
        assert row is not None
        beta_decision = row[0]
        branch_id, request_id = uuid4(), uuid4()
        cur.execute("reset role")
        cur.execute(
            "insert into branch (id,tenant_id,name) values (%s,%s,'Beta branch')",
            (branch_id, beta.tenant_id),
        )
        cur.execute("select id from membership where tenant_id = %s limit 1", (beta.tenant_id,))
        requester = cur.fetchone()[0]
        cur.execute(
            "insert into purchase_request (id,tenant_id,branch_id,requested_by_membership_id,"
            "required_by_date,status) values (%s,%s,%s,%s,current_date+7,'submitted')",
            (request_id, beta.tenant_id, branch_id, requester),
        )
        cur.execute(
            "insert into purchase_request_line (tenant_id,purchase_request_id,"
            "workspace_product_id,quantity,estimated_unit_price_source_landed_cost_id) "
            "select tenant_id, %s, (select matched_workspace_product_id from match_decision "
            "where id = %s), 1, id from landed_cost where match_decision_id = %s",
            (request_id, beta_decision, beta_decision),
        )
        act_as(cur, beta)
        cur.execute("select match_decision_live_request(%s)", (beta_decision,))
        own = cur.fetchone()[0]
        act_as(cur, alpha)
        cur.execute("select match_decision_live_request(%s)", (beta_decision,))
        foreign = cur.fetchone()[0]
    assert own is not None  # beta sees a live request (ours, or the fixture's own)
    assert foreign is None


def test_another_workspaces_landed_costs_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from landed_cost where quotation_line_id = %s",
            (beta.quotation_line_id,),
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_a_member_cannot_write_a_match_decision_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into match_decision "
                "(tenant_id,quotation_line_id,matched_workspace_product_id,outcome,"
                "is_automatic,confidence) "
                "values (%s,%s,%s,'no_match_new_product',true,0.9)",
                (beta.tenant_id, beta.quotation_line_id, beta.workspace_product_id),
            )


@pytest.mark.parametrize(
    ("table", "id_column", "set_clause"),
    [
        ("match_candidate", "id", "confidence = 0.6"),
        ("match_decision", "id", "confidence = 0.6"),
        ("landed_cost", "id", "total_amount = 13"),
    ],
)
def test_match_history_tables_are_append_only_for_authenticated_members(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
    table: str,
    id_column: str,
    set_clause: str,
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            f"select {id_column} from {table} where quotation_line_id = %s",  # noqa: S608
            (alpha.quotation_line_id,),
        )
        row = cur.fetchone()
        assert row is not None
        row_id = row[0]

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                f"update {table} set {set_clause} where {id_column} = %s",  # noqa: S608
                (row_id,),
            )
        conn.rollback()
        act_as(cur, alpha)

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                f"delete from {table} where {id_column} = %s",  # noqa: S608
                (row_id,),
            )


def test_workspace_products_tenant_name_embedding_stays_tenant_scoped(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The tenant-scoped half of research.md R4's two-embedding design: no new policy needed,
    since tenant_name_embedding is just another column on the already tenant-isolated
    workspace_product table — this confirms that, rather than assuming it."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        dummy_vector = "[" + ",".join("0.1" for _ in range(256)) + "]"
        cur.execute(
            "update workspace_product set tenant_name_embedding = %s where id = %s",
            (dummy_vector, beta.workspace_product_id),
        )
        assert cur.rowcount == 0
        cur.execute("select id from workspace_product where id = %s", (beta.workspace_product_id,))
        assert cur.fetchall() == []


def test_canonical_products_embedding_is_shared_by_design_not_a_leak(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The shared half of research.md R4's two-embedding design: canonical_embedding lives on
    canonical_product, which is deliberately shared across workspaces (chunk 4.2), because it is
    derived only from brand/name/variant — fields canonical_product already legitimately holds.
    Both workspaces' canonical products must remain readable, same as the plain canonical_product
    exception test above; this must stay an exception, not a leak of anything workspace-specific."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from canonical_product where id = any(%s)",
            ([alpha.canonical_product_id, beta.canonical_product_id],),
        )
        seen = {r[0] for r in cur.fetchall()}
    assert seen == {alpha.canonical_product_id, beta.canonical_product_id}


def test_another_workspaces_basket_split_jobs_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from basket_split_job where id = %s", (beta.basket_split_job_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0
    monkeypatch.setattr(basket_service, "_authenticated_db", lambda *_: nullcontext(conn))
    monkeypatch.setattr(basket_service, "optimiser_worker_alive", lambda _: True)
    page = basket_service.BasketService().list_jobs(member=alpha.owner())
    assert [job.id for job in page.items] == [alpha.basket_split_job_id]
    assert page.total == 1  # Beta's job was also seeded by the fixture.


def test_another_workspaces_alert_dismissals_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from alert_dismissal where id = %s", (beta.alert_dismissal_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_a_member_cannot_write_a_basket_split_job_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """FR-018 restricts submission to owner/buyer, but tenant isolation is the database's job
    regardless of role — a cross-tenant insert must fail even carrying a valid membership id."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into basket_split_job (tenant_id,requested_by,supplier_ids,items) "
                "values (%s,%s,%s,%s)",
                (
                    beta.tenant_id,
                    beta.membership_id,
                    [beta.supplier_id, alpha.supplier_id],
                    Jsonb(
                        [{"workspace_product_id": str(beta.workspace_product_id), "quantity": "1"}]
                    ),
                ),
            )


# --- value proof and launch readiness (006-value-proof-launch) ------------


def test_another_workspaces_purchase_records_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from purchase_record where id = %s", (beta.purchase_record_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_saving_records_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select count(*) from saving_record where id = %s", (beta.saving_record_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_billing_account_is_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from billing_account where id = %s", (beta.billing_account_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_export_jobs_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select count(*) from export_job where id = %s", (beta.export_job_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_a_member_cannot_write_a_saving_record_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into saving_record "
                "(tenant_id,purchase_record_id,workspace_product_id,baseline_policy,"
                "actual_value_amount,actual_value_currency,calculation_version,"
                "calculation_inputs,recorded_by) "
                "values (%s,%s,%s,'none_available',1,'GBP','test-fixture-v1','{}'::jsonb,%s)",
                (
                    beta.tenant_id,
                    beta.purchase_record_id,
                    beta.workspace_product_id,
                    beta.membership_id,
                ),
            )


def test_plan_is_a_shared_read_only_reference_table(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The shared exception (research.md R5): both workspaces must see the same plan rows —
    this must stay an exception, not a leak of anything workspace-specific — and neither may
    write to it directly."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select code from plan order by code")
        codes = {row[0] for row in cur.fetchall()}
        assert codes == {"starter", "growth"}
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into plan (code,name,monthly_price_amount,monthly_price_currency,limits) "
                "values ('rogue','Rogue',0,'GBP','{}'::jsonb)"
            )


def test_verified_saving_record_is_immutable_to_every_role(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """FR-004 / research.md R7: once verified, no role — not even the recording buyer, not even
    a service-role connection — may update or delete the row.

    Two independent layers now guard this (PR2 follow-up finding 5,
    20260927000000_saving_record_rls_hardening.sql): the `authenticated` role's own RLS policy
    only ever matches a saving_record for UPDATE while it is still 'pending', so a verified row is
    invisible to this UPDATE and silently affects zero rows — checked first. The immutability
    TRIGGER is the second, RLS-independent layer and is what `service_role` (which carries
    `bypassrls`, so RLS plays no part in this second check) is used to prove directly."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        cur.execute(
            "update saving_record set status='verified', verified_at=now(), verified_by=%s "
            "where id = %s",
            (alpha.membership_id, alpha.saving_record_id),
        )

        # Layer 1: RLS itself no longer matches a verified row for UPDATE at all.
        cur.execute(
            "update saving_record set actual_value_amount = 999 where id = %s",
            (alpha.saving_record_id,),
        )
        assert cur.rowcount == 0

        # Layer 2: bypass RLS entirely and prove the trigger's own guarantee independently.
        cur.execute("set local role service_role")
        with pytest.raises(psycopg.errors.RestrictViolation, match="immutable"):
            cur.execute(
                "update saving_record set actual_value_amount = 999 where id = %s",
                (alpha.saving_record_id,),
            )
        conn.rollback()


# The ledger tables (purchase_order, purchase_order_line, purchase_record, saving_record,
# saving_reversal) are written only by the API, as `ledger_app`, a role no client can become
# (PPS-252, the 20261120000100 pattern; 20261203170000, 20261203180000). A token used directly
# against PostgREST gets `authenticated`, which can read them and nothing else, so it can't change
# an order's status without the savings, request and audit effects the API applies with it.


def act_as_ledger_app(cur: psycopg.Cursor, workspace: Workspace) -> None:
    """Become a member of `workspace` as the API does to write orders and savings."""
    cur.execute("set local role ledger_app")
    cur.execute("select set_config('request.jwt.claims', %s, true)", (workspace.claims(),))


def _order_with_saving(
    cur: psycopg.Cursor,
    workspace: Workspace,
    *,
    status: str,
    recording_source: str = "order_submitted",
    with_saving: bool = True,
) -> tuple[UUID, UUID]:
    """A purchase order in `status` whose one line carries a pending saving (ADR-029).

    Written as the table owner, as a fixture; returns (order id, saving id), or (order id, line id)
    without a saving."""
    order_id, line_id, purchase_id, saving_id = uuid4(), uuid4(), uuid4(), uuid4()
    cur.execute("reset role")
    cur.execute(
        "insert into purchase_order (id,tenant_id,order_number,supplier_id,status,"
        "order_date,total_amount,total_currency,tax_amount,tax_currency,"
        "source_reference,created_by) "
        "values (%s,%s,%s,%s,'submitted',current_date,10,'GBP',0,'GBP','pps-247',%s)",
        (
            order_id,
            workspace.tenant_id,
            f"PO-247-{uuid4().hex[:8]}",
            workspace.supplier_id,
            workspace.membership_id,
        ),
    )
    cur.execute(
        "insert into purchase_order_line (id,tenant_id,purchase_order_id,line_number,"
        "workspace_product_id,description,ordered_quantity,base_unit,unit_price_amount,"
        "unit_price_currency,tax_amount,tax_currency,line_total_amount,line_total_currency) "
        "values (%s,%s,%s,1,%s,'line',1,'each',10,'GBP',0,'GBP',10,'GBP')",
        (line_id, workspace.tenant_id, order_id, workspace.workspace_product_id),
    )
    if not with_saving:
        cur.execute("update purchase_order set status = %s where id = %s", (status, order_id))
        return order_id, line_id
    cur.execute(
        "insert into purchase_record (id,tenant_id,workspace_product_id,recorded_by,quantity,"
        "base_unit,unit_price_amount,unit_price_currency,total_paid_amount,total_paid_currency,"
        "delivery_result,purchase_order_line_id,recording_source) "
        "values (%s,%s,%s,%s,1,'each',10,'GBP',10,'GBP','ordered',%s,%s)",
        (
            purchase_id,
            workspace.tenant_id,
            workspace.workspace_product_id,
            workspace.membership_id,
            line_id,
            recording_source,
        ),
    )
    cur.execute(
        "insert into saving_record (id,tenant_id,purchase_record_id,workspace_product_id,"
        "baseline_policy,actual_value_amount,actual_value_currency,calculation_version,"
        "calculation_inputs,recorded_by) "
        "values (%s,%s,%s,%s,'none_available',10,'GBP','test-fixture-v1','{}'::jsonb,%s)",
        (
            saving_id,
            workspace.tenant_id,
            purchase_id,
            workspace.workspace_product_id,
            workspace.membership_id,
        ),
    )
    if status != "submitted":
        # A fixture state, not a transition under test: skip the lifecycle guard for this write.
        cur.execute("set local session_replication_role = replica")
        cur.execute("update purchase_order set status = %s where id = %s", (status, order_id))
        cur.execute("set local session_replication_role = default")
    return order_id, saving_id


def _reverse(
    cur: psycopg.Cursor,
    workspace: Workspace,
    order_id: UUID,
    saving_id: UUID,
    reason: str = "order_cancelled",
) -> None:
    cur.execute(
        "insert into saving_reversal (tenant_id,saving_record_id,purchase_order_id,reason,"
        "reversed_by) values (%s,%s,%s,%s,%s)",
        (workspace.tenant_id, saving_id, order_id, reason, workspace.membership_id),
    )


_LEDGER_WRITES = {
    "order status": "update purchase_order set status = 'cancelled' where id = %(order)s",
    "order insert": (
        "insert into purchase_order (tenant_id,order_number,supplier_id,status,order_date,"
        "total_amount,total_currency,tax_amount,tax_currency,source_reference,created_by) "
        "values (%(tenant)s,'PO-DIRECT',%(supplier)s,'draft',current_date,1,'GBP',0,'GBP',"
        "'direct',%(member)s)"
    ),
    "order line insert": (
        "insert into purchase_order_line (tenant_id,purchase_order_id,line_number,"
        "description,ordered_quantity,base_unit,unit_price_amount,unit_price_currency,"
        "tax_amount,tax_currency,line_total_amount,line_total_currency) "
        "values (%(tenant)s,%(draft)s,2,'direct',1,'each',1,'GBP',0,'GBP',1,'GBP')"
    ),
    "order line update": (
        "update purchase_order_line set description = 'direct' where purchase_order_id = %(draft)s"
    ),
    "order line delete": "delete from purchase_order_line where purchase_order_id = %(draft)s",
    "purchase record insert": (
        "insert into purchase_record (tenant_id,workspace_product_id,recorded_by,quantity,"
        "base_unit,unit_price_amount,unit_price_currency,total_paid_amount,total_paid_currency,"
        "delivery_result) values (%(tenant)s,%(product)s,%(member)s,1,'each',1,'GBP',1,'GBP',"
        "'delivered')"
    ),
    "saving insert": (
        "insert into saving_record (tenant_id,purchase_record_id,workspace_product_id,"
        "baseline_policy,actual_value_amount,actual_value_currency,calculation_version,"
        "calculation_inputs,recorded_by) values (%(tenant)s,%(purchase)s,%(product)s,"
        "'none_available',1,'GBP','direct','{}'::jsonb,%(member)s)"
    ),
    "saving verify": (
        "update saving_record set status='verified', verified_at=now(), verified_by=%(member)s "
        "where id = %(saving)s"
    ),
    "reversal insert": (
        "insert into saving_reversal (tenant_id,saving_record_id,purchase_order_id,reason,"
        "reversed_by) values (%(tenant)s,%(saving)s,%(order)s,'order_cancelled',%(member)s)"
    ),
}


@pytest.mark.parametrize("write", sorted(_LEDGER_WRITES))
def test_a_member_token_cannot_write_the_ledger_tables(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace], write: str
) -> None:
    """PostgREST with an owner's own token: reads work, every write is refused (PPS-252)."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        order_id, saving_id = _order_with_saving(cur, alpha, status="submitted")
        draft_id, _line = _order_with_saving(cur, alpha, status="draft", with_saving=False)
        params = {
            "tenant": alpha.tenant_id,
            "member": alpha.membership_id,
            "supplier": alpha.supplier_id,
            "product": alpha.workspace_product_id,
            # A purchase record with no saving yet, written as the table owner.
            "purchase": _insert_extra_purchase_record(cur, alpha),
            "order": order_id,
            "draft": draft_id,
            "saving": saving_id,
        }
        act_as(cur, alpha)
        cur.execute("select count(*) from purchase_order where id = %s", (order_id,))
        assert cur.fetchone()[0] == 1

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(_LEDGER_WRITES[write], params)


def test_no_client_role_can_become_the_ledger_role(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, _alpha, _beta = workspaces
    with conn.cursor() as cur:
        # `authenticator` is PostgREST's login role on Supabase; CI's stand-in has no such role.
        cur.execute(
            "select r.rolname from pg_roles r "
            "where r.rolname in ('anon', 'authenticated', 'service_role', 'authenticator') "
            "and pg_has_role(r.oid, 'ledger_app', 'MEMBER')"
        )
        assert cur.fetchall() == []


def test_the_ledger_role_still_obeys_tenant_and_role_policies(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        beta_order, _ = _order_with_saving(cur, beta, status="submitted")
        viewer_user_id, _ = _insert_second_member(cur, alpha, role="viewer", label="viewer252")

        act_as_ledger_app(cur, alpha)
        cur.execute("update purchase_order set status = 'cancelled' where id = %s", (beta_order,))
        assert cur.rowcount == 0

        cur.execute("set local role ledger_app")
        cur.execute(
            "select set_config('request.jwt.claims', %s, true)",
            (
                json.dumps(
                    {
                        "sub": str(viewer_user_id),
                        "tenant_id": str(alpha.tenant_id),
                        "role": "authenticated",
                        "member_role": "viewer",
                    }
                ),
            ),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into purchase_record (tenant_id,workspace_product_id,recorded_by,"
                "quantity,base_unit,unit_price_amount,unit_price_currency,total_paid_amount,"
                "total_paid_currency,delivery_result) values (%s,%s,%s,1,'each',1,'GBP',1,'GBP',"
                "'delivered')",
                (alpha.tenant_id, alpha.workspace_product_id, alpha.membership_id),
            )


def test_saving_reversals_are_append_only_to_every_role(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """ADR-029: a reversal is outcome history (Constitution II): no role may change or remove it."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        order_id, saving_id = _order_with_saving(cur, alpha, status="cancelled")
        act_as_ledger_app(cur, alpha)
        _reverse(cur, alpha, order_id, saving_id)
        cur.execute("select count(*) from current_saving_record where id = %s", (saving_id,))
        assert cur.fetchone()[0] == 0

        for statement in (
            "update saving_reversal set reason = 'order_withdrawn' where saving_record_id = %s",
            "delete from saving_reversal where saving_record_id = %s",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                act_as_ledger_app(cur, alpha)
                cur.execute(statement, (saving_id,))
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                cur.execute("set local role service_role")
                cur.execute(statement, (saving_id,))
            # The table owner holds every privilege; the trigger still refuses it.
            with pytest.raises(psycopg.errors.RestrictViolation, match="append-only"):
                with conn.transaction():
                    cur.execute("reset role")
                    cur.execute(statement, (saving_id,))
        with pytest.raises(psycopg.errors.RestrictViolation, match="append-only"):
            with conn.transaction():
                cur.execute("reset role")
                cur.execute("truncate saving_reversal")

        # A reversed saving is final: not even its verification may change it.
        with pytest.raises(psycopg.errors.RestrictViolation, match="reversed"):
            with conn.transaction():
                cur.execute("set local role service_role")
                cur.execute(
                    "update saving_record set status='verified', verified_at=now(), "
                    "verified_by=%s where id = %s",
                    (alpha.membership_id, saving_id),
                )


def test_a_saving_is_reversed_only_by_its_orders_cancellation_or_withdrawal(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """A member can't take a saving off the ledger without the order transition that does it."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        submitted, submitted_saving = _order_with_saving(cur, alpha, status="submitted")
        manual_draft, manual_saving = _order_with_saving(
            cur, alpha, status="draft", recording_source="manual"
        )
        cancelled, cancelled_saving = _order_with_saving(cur, alpha, status="cancelled")
        refused = (
            # The fixture's standalone saving: no order at all.
            (submitted, alpha.saving_record_id, "order_cancelled"),
            (submitted, submitted_saving, "order_cancelled"),
            (manual_draft, manual_saving, "order_withdrawn"),
            # The right saving, but naming another order.
            (submitted, cancelled_saving, "order_cancelled"),
            (cancelled, cancelled_saving, "order_withdrawn"),
        )
        for order_id, saving_id, reason in refused:
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                act_as_ledger_app(cur, alpha)
                _reverse(cur, alpha, order_id, saving_id, reason)

        act_as_ledger_app(cur, alpha)
        _reverse(cur, alpha, cancelled, cancelled_saving)


def test_a_correction_reverses_only_an_automatic_pending_saving_on_a_live_order(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """«Record outcome» replaces an automatic saving while it is pending (PPS-250). A manual or
    verified saving, or one whose order is a draft or cancelled, can't be taken off this way."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        submitted, submitted_saving = _order_with_saving(cur, alpha, status="submitted")
        received, received_saving = _order_with_saving(cur, alpha, status="received")
        manual, manual_saving = _order_with_saving(
            cur, alpha, status="submitted", recording_source="manual"
        )
        verified, verified_saving = _order_with_saving(cur, alpha, status="submitted")
        cur.execute(
            "update saving_record set status = 'verified', verified_at = now(), verified_by = %s "
            "where id = %s",
            (alpha.membership_id, verified_saving),
        )
        draft, draft_saving = _order_with_saving(cur, alpha, status="draft")
        cancelled, cancelled_saving = _order_with_saving(cur, alpha, status="cancelled")
        refused = (
            (manual, manual_saving),
            (verified, verified_saving),
            (draft, draft_saving),
            (cancelled, cancelled_saving),
            # The right saving, but naming another order.
            (submitted, received_saving),
        )
        for order_id, saving_id in refused:
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                act_as_ledger_app(cur, alpha)
                _reverse(cur, alpha, order_id, saving_id, "corrected")

        act_as_ledger_app(cur, alpha)
        _reverse(cur, alpha, submitted, submitted_saving, "corrected")
        _reverse(cur, alpha, received, received_saving, "corrected")


def test_cancelling_or_withdrawing_an_order_reverses_its_savings_on_any_write_path(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The reversal is part of the status change itself (ADR-029), so an order cancelled or
    withdrawn through the database API, not the app, can't leave its savings counting."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        withdrawn, withdrawn_saving = _order_with_saving(cur, alpha, status="submitted")
        cancelled, cancelled_saving = _order_with_saving(cur, alpha, status="submitted")
        act_as_ledger_app(cur, alpha)
        cur.execute("update purchase_order set status = 'draft' where id = %s", (withdrawn,))
        cur.execute("update purchase_order set status = 'cancelled' where id = %s", (cancelled,))

        cur.execute(
            "select saving_record_id, purchase_order_id, reason, reversed_by from saving_reversal "
            "where saving_record_id in (%s, %s) order by reason",
            (withdrawn_saving, cancelled_saving),
        )
        assert cur.fetchall() == [
            (cancelled_saving, cancelled, "order_cancelled", alpha.membership_id),
            (withdrawn_saving, withdrawn, "order_withdrawn", alpha.membership_id),
        ]


def test_another_workspaces_saving_reversals_are_invisible_and_unwritable(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        beta_order, beta_saving = _order_with_saving(cur, beta, status="cancelled")
        cur.execute("reset role")
        _reverse(cur, beta, beta_order, beta_saving)

        act_as(cur, alpha)
        cur.execute(
            "select count(*) from saving_reversal where saving_record_id = %s", (beta_saving,)
        )
        assert cur.fetchone()[0] == 0

        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            act_as(cur, alpha)
            _reverse(cur, beta, beta_order, beta_saving)
        # Alpha's own tenant with Beta's saving and order: refused before any key is checked, so
        # the error says nothing about whether they exist.
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            act_as(cur, alpha)
            cur.execute(
                "insert into saving_reversal (tenant_id,saving_record_id,purchase_order_id,"
                "reason,reversed_by) values (%s,%s,%s,'order_cancelled',%s)",
                (alpha.tenant_id, beta_saving, beta_order, alpha.membership_id),
            )


def test_purchase_records_are_written_only_by_owner_or_buyer_for_submitted_orders(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Nothing may sit on a draft's line and block its submission, and a written record is never
    changed or removed by a client (ADR-029)."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _draft_order, draft_line = _order_with_saving(cur, alpha, status="draft", with_saving=False)
        viewer_user_id, _ = _insert_second_member(cur, alpha, role="viewer", label="viewer247")
        record = (
            "insert into purchase_record (tenant_id,workspace_product_id,recorded_by,quantity,"
            "base_unit,unit_price_amount,unit_price_currency,total_paid_amount,"
            "total_paid_currency,delivery_result,purchase_order_line_id) "
            "values (%s,%s,%s,1,'each',1,'GBP',1,'GBP','ordered',%s)"
        )

        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            act_as(cur, alpha)
            cur.execute(
                record,
                (alpha.tenant_id, alpha.workspace_product_id, alpha.membership_id, draft_line),
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            _act_as_role(cur, alpha, viewer_user_id, "viewer")
            cur.execute(
                record, (alpha.tenant_id, alpha.workspace_product_id, alpha.membership_id, None)
            )
        for statement in (
            "update purchase_record set total_paid_amount = 1 where id = %s",
            "delete from purchase_record where id = %s",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                act_as(cur, alpha)
                cur.execute(statement, (alpha.purchase_record_id,))


def test_platform_invitations_are_unreadable_by_members(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """They gate entry to the pilot; a member must not be able to mint or read one."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute("select count(*) from platform_invitation")


# --- organisation model (007-organisation-model, T008) ---------------------


def test_another_workspaces_branches_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select id from branch where id = %s", (beta.branch_id,))
        assert cur.fetchall() == []


def test_another_workspaces_cost_centres_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select count(*) from cost_centre where id = %s", (beta.cost_centre_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_budgets_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select count(*) from budget where id = %s", (beta.budget_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_branch_role_assignments_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from branch_role_assignment where id = %s",
            (beta.branch_role_assignment_id,),
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_a_member_cannot_write_a_branch_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """WITH CHECK on branch_tenant_isolation, not just the scoped-visibility RESTRICTIVE policy."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into branch (tenant_id,name) values (%s,'intruder branch')",
                (beta.tenant_id,),
            )


def test_a_cross_workspace_budget_update_changes_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("update budget set amount = 1 where id = %s", (beta.budget_id,))
        assert cur.rowcount == 0
        cur.execute("reset role")
        cur.execute("select amount from budget where id = %s", (beta.budget_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 1000


def test_a_cross_workspace_branch_delete_removes_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("delete from branch where id = %s", (beta.branch_id,))
        assert cur.rowcount == 0
        cur.execute("reset role")
        cur.execute("select count(*) from branch where id = %s", (beta.branch_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 1


# --- requests + approvals (008-requests-approvals, T008) --------------------


def test_another_workspaces_purchase_requests_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from purchase_request where id = %s", (beta.purchase_request_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_purchase_request_lines_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from purchase_request_line where id = %s",
            (beta.purchase_request_line_id,),
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_approval_steps_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select count(*) from approval_step where id = %s", (beta.approval_step_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_threshold_rules_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select count(*) from threshold_rule where id = %s", (beta.threshold_rule_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_another_workspaces_approval_delegations_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select count(*) from approval_delegation where id = %s",
            (beta.approval_delegation_id,),
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_a_member_cannot_write_a_purchase_request_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """WITH CHECK on purchase_request_tenant_isolation, not just the scoped-visibility policy."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into purchase_request "
                "(tenant_id,branch_id,requested_by_membership_id,required_by_date) "
                "values (%s,%s,%s, current_date)",
                (beta.tenant_id, beta.branch_id, alpha.membership_id),
            )


def test_a_cross_workspace_threshold_rule_update_changes_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "update threshold_rule set min_amount = 999 where id = %s",
            (beta.threshold_rule_id,),
        )
        assert cur.rowcount == 0
        cur.execute("reset role")
        cur.execute(
            "select min_amount from threshold_rule where id = %s", (beta.threshold_rule_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 0


def test_a_cross_workspace_approval_step_delete_removes_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("delete from approval_step where id = %s", (beta.approval_step_id,))
        assert cur.rowcount == 0
        cur.execute("reset role")
        cur.execute("select count(*) from approval_step where id = %s", (beta.approval_step_id,))
        row = cur.fetchone()
    assert row is not None and row[0] == 1


# --- 009-mobile-app-mvp (T007): device_registration, low_stock_report, push_notification -------


def test_another_workspaces_device_registrations_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from device_registration where id = %s", (beta.device_registration_id,)
        )
        assert cur.fetchall() == []


def test_a_cross_workspace_device_registration_delete_removes_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("delete from device_registration where id = %s", (beta.device_registration_id,))
        assert cur.rowcount == 0
        cur.execute("reset role")
        cur.execute(
            "select count(*) from device_registration where id = %s",
            (beta.device_registration_id,),
        )
        row = cur.fetchone()
    assert row is not None and row[0] == 1


def test_another_workspaces_low_stock_reports_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute("select id from low_stock_report where id = %s", (beta.low_stock_report_id,))
        assert cur.fetchall() == []


def test_authenticated_has_no_delete_or_update_privilege_on_low_stock_report(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """low_stock_report is insert-only (FR-006) — `authenticated` never had a legitimate DELETE or
    UPDATE to attempt in the first place (20260912000004_low_stock_report_review_fixes.sql, fixing
    an original over-broad grant found in PR review). This is a stronger guarantee than "RLS blocks
    a cross-tenant delete": the privilege itself doesn't exist, for ANY row regardless of tenant,
    so the statement fails before RLS is even evaluated. This replaces the old
    test_a_cross_workspace_low_stock_report_delete_removes_nothing, which assumed DELETE was a
    valid (if RLS-blocked) operation for this role — it no longer is.
    """
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)

        cur.execute("savepoint no_delete_privilege")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute("delete from low_stock_report where id = %s", (beta.low_stock_report_id,))
        cur.execute("rollback to savepoint no_delete_privilege")

        cur.execute("savepoint no_update_privilege")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "update low_stock_report set count_remaining = 1 where id = %s",
                (beta.low_stock_report_id,),
            )
        cur.execute("rollback to savepoint no_update_privilege")


def test_authenticated_has_no_access_to_push_notification_at_all(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """push_notification is service-role only (no client-facing read this release — data-model.md).

    `service_role` carries `bypassrls`, by design (it is this project's trusted backend role, the
    same as every other internal-only write path in this codebase) — testing tenant isolation
    against it the way the tests above test it for `authenticated` would test something that
    cannot be true by construction, not a real leak. The actual guarantee for this table is
    narrower and different: no user-facing role can reach it at all, so tenant filtering for it is
    the calling Python code's own responsibility, exactly like every other service-role-only write
    in this codebase (e.g. audit_event).
    """
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "select id from push_notification where id = %s", (beta.push_notification_id,)
            )


# --- 011-optimisation-supplier-iq: supplier terms and scorecard snapshots ---


def test_another_workspaces_supplier_commercial_terms_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from supplier_commercial_term where id = %s",
            (beta.supplier_commercial_term_id,),
        )
        assert cur.fetchone() is None


def test_a_member_cannot_write_supplier_commercial_term_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into supplier_commercial_term "
                "(tenant_id,supplier_id,minimum_order_value_amount,"
                "minimum_order_value_currency,created_by_membership_id) "
                "values (%s,%s,50,'GBP',%s)",
                (beta.tenant_id, beta.supplier_id, alpha.membership_id),
            )


def test_authenticated_has_no_delete_or_update_privilege_on_supplier_commercial_term(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)

        cur.execute("savepoint no_delete_privilege")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "delete from supplier_commercial_term where id = %s",
                (alpha.supplier_commercial_term_id,),
            )
        cur.execute("rollback to savepoint no_delete_privilege")

        cur.execute("savepoint no_update_privilege")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "update supplier_commercial_term set rule_version = 'tampered' where id = %s",
                (alpha.supplier_commercial_term_id,),
            )
        cur.execute("rollback to savepoint no_update_privilege")


def test_another_workspaces_supplier_scorecard_snapshots_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from supplier_scorecard_snapshot where id = %s",
            (beta.supplier_scorecard_snapshot_id,),
        )
        assert cur.fetchone() is None


def test_a_member_cannot_write_supplier_scorecard_snapshot_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into supplier_scorecard_snapshot "
                "(tenant_id,supplier_id,window_start,window_end,rule_version,metrics,"
                "risk_score,source_counts,computed_by_membership_id) "
                "values (%s,%s,current_date - interval '30 days',current_date,"
                "'supplier-iq-v1','{}'::jsonb,'{}'::jsonb,'{}'::jsonb,%s)",
                (beta.tenant_id, beta.supplier_id, alpha.membership_id),
            )


def test_authenticated_has_no_delete_or_update_privilege_on_supplier_scorecard_snapshot(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)

        cur.execute("savepoint no_delete_privilege")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "delete from supplier_scorecard_snapshot where id = %s",
                (alpha.supplier_scorecard_snapshot_id,),
            )
        cur.execute("rollback to savepoint no_delete_privilege")

        cur.execute("savepoint no_update_privilege")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "update supplier_scorecard_snapshot set rule_version = 'tampered' where id = %s",
                (alpha.supplier_scorecard_snapshot_id,),
            )
        cur.execute("rollback to savepoint no_update_privilege")


# --- 013-automated-ingestion: email config, email log, jobs, catalogue imports ---


def test_another_workspaces_tenant_email_config_is_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from tenant_email_config where id = %s",
            (beta.tenant_email_config_id,),
        )
        assert cur.fetchone() is None


def test_a_member_cannot_write_tenant_email_config_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into tenant_email_config "
                "(tenant_id,forwarding_address,daily_limit,created_by) "
                "values (%s,%s,100,%s)",
                (
                    beta.tenant_id,
                    f"hijack-{uuid4().hex[:8]}@ingest.procurepilot.test",
                    alpha.membership_id,
                ),
            )


# tenant_email_config.forwarding_address is server-managed (migration 20261203120000): the API
# mints it from the workspace slug and inserts the row as `ingestion_app`, a role no client can
# become. `authenticated` (what a token used directly against PostgREST gets) can neither insert
# the row nor change the address afterwards.


def act_as_ingestion_app(cur: psycopg.Cursor, workspace: Workspace) -> None:
    """Become a member of `workspace` as the API does to insert into tenant_email_config."""
    cur.execute("set local role ingestion_app")
    cur.execute("select set_config('request.jwt.claims', %s, true)", (workspace.claims(),))


_API_EMAIL_CONFIG_INSERT = (
    # The exact statement the API runs (modules/ingestion/service.py, _upsert).
    "insert into tenant_email_config "
    "(tenant_id,forwarding_address,enabled,domain_allowlist,daily_limit,"
    "spf_dkim_required,created_by) "
    "values (%s,%s,true,null,100,false,%s) returning forwarding_address"
)


def _without_email_config(cur: psycopg.Cursor, workspace: Workspace) -> str:
    """Remove the workspace's config row (as the database owner) and return its minted address."""
    cur.execute("delete from tenant_email_config where tenant_id = %s", (workspace.tenant_id,))
    cur.execute("select slug from tenant where id = %s", (workspace.tenant_id,))
    return f"{cur.fetchone()[0]}@ingest.procurepilot.test"


def _add_colleague(cur: psycopg.Cursor, workspace: Workspace, *, role: str) -> UUID:
    """Add a second active member to the workspace (as the database owner)."""
    user_id, membership_id = uuid4(), uuid4()
    email = f"colleague-{user_id.hex[:8]}@example.test"
    cur.execute("insert into auth.users (id,email) values (%s,%s)", (user_id, email))
    cur.execute(
        "insert into membership (id,tenant_id,user_id,email,role) values (%s,%s,%s,%s,%s)",
        (membership_id, workspace.tenant_id, user_id, email, role),
    )
    return membership_id


@pytest.mark.parametrize(
    "assignment",
    [
        "forwarding_address = 'changed-' || forwarding_address",
        "forwarding_address = upper(forwarding_address)",
        "tenant_id = tenant_id",
        "created_by = created_by",
        "daily_count = 0",
        "daily_count_date = current_date - 1",
        "created_at = now()",
    ],
)
@pytest.mark.parametrize("role", ["authenticated", "ingestion_app"])
def test_an_owner_cannot_update_server_managed_email_config_columns(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
    role: str,
    assignment: str,
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        if role == "authenticated":
            act_as(cur, alpha)
        else:
            act_as_ingestion_app(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                f"update tenant_email_config set {assignment} where id = %s",
                (alpha.tenant_email_config_id,),
            )


def test_an_owner_can_still_update_their_email_config_settings(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "update tenant_email_config set enabled = false, "
            "domain_allowlist = array['supplier.example'], daily_limit = 250, "
            "spf_dkim_required = true, updated_at = now() where id = %s "
            "returning forwarding_address",
            (alpha.tenant_email_config_id,),
        )
        assert cur.rowcount == 1


def test_a_client_role_cannot_insert_email_config_even_with_its_own_address(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        minted = _without_email_config(cur, alpha)
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(_API_EMAIL_CONFIG_INSERT, (alpha.tenant_id, minted, alpha.membership_id))


def test_no_client_role_can_become_the_email_config_insert_role(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, _alpha, _beta = workspaces
    with conn.cursor() as cur:
        # `authenticator` is PostgREST's login role on Supabase; CI's stand-in has no such role.
        cur.execute(
            "select r.rolname from pg_roles r "
            "where r.rolname in ('anon', 'authenticated', 'service_role', 'authenticator') "
            "and pg_has_role(r.oid, 'ingestion_app', 'MEMBER')"
        )
        assert cur.fetchall() == []


def test_the_api_role_can_insert_the_workspaces_own_forwarding_address(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        minted = _without_email_config(cur, alpha)
        act_as_ingestion_app(cur, alpha)
        cur.execute(_API_EMAIL_CONFIG_INSERT, (alpha.tenant_id, minted, alpha.membership_id))
        assert cur.fetchone() == (minted,)


@pytest.mark.parametrize("address", ["another", "another_workspaces", "own_upper_case"])
def test_the_api_role_cannot_insert_a_forwarding_address_that_is_not_the_workspaces(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
    address: str,
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        minted = _without_email_config(cur, alpha)
        cur.execute(
            "select forwarding_address from tenant_email_config where tenant_id = %s",
            (beta.tenant_id,),
        )
        betas_address = str(cur.fetchone()[0])
        forwarding_address = {
            "another": f"other-{uuid4().hex[:8]}@ingest.procurepilot.test",
            "another_workspaces": betas_address.upper(),
            "own_upper_case": minted.upper(),
        }[address]
        act_as_ingestion_app(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                _API_EMAIL_CONFIG_INSERT,
                (alpha.tenant_id, forwarding_address, alpha.membership_id),
            )


def test_the_api_role_cannot_insert_email_config_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        betas_minted = _without_email_config(cur, beta)
        act_as_ingestion_app(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                _API_EMAIL_CONFIG_INSERT, (beta.tenant_id, betas_minted, beta.membership_id)
            )


def test_the_api_role_cannot_insert_email_config_for_a_member_who_is_no_longer_owner(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        minted = _without_email_config(cur, alpha)
        # The token still says owner; the live membership no longer does. (A workspace must
        # keep one owner, so a colleague takes over first.)
        _add_colleague(cur, alpha, role="owner")
        cur.execute("update membership set role = 'buyer' where id = %s", (alpha.membership_id,))
        act_as_ingestion_app(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(_API_EMAIL_CONFIG_INSERT, (alpha.tenant_id, minted, alpha.membership_id))


def test_the_api_role_cannot_insert_email_config_created_by_another_member(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        minted = _without_email_config(cur, alpha)
        colleague_membership_id = _add_colleague(cur, alpha, role="buyer")
        act_as_ingestion_app(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                _API_EMAIL_CONFIG_INSERT, (alpha.tenant_id, minted, colleague_membership_id)
            )


@pytest.mark.parametrize(
    ("column", "value"),
    [("daily_count", "0"), ("daily_count_date", "current_date"), ("created_at", "now()")],
)
def test_the_api_role_cannot_insert_server_managed_email_config_columns(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
    column: str,
    value: str,
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        minted = _without_email_config(cur, alpha)
        act_as_ingestion_app(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into tenant_email_config "
                f"(tenant_id,forwarding_address,created_by,{column}) values (%s,%s,%s,{value})",
                (alpha.tenant_id, minted, alpha.membership_id),
            )


def test_forwarding_addresses_are_unique_whatever_their_case(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        # As the database owner: this is the table's own rule, not a client-role restriction.
        with pytest.raises(psycopg.errors.UniqueViolation):
            cur.execute(
                "update tenant_email_config set forwarding_address = "
                "(select upper(forwarding_address) from tenant_email_config where tenant_id = %s) "
                "where tenant_id = %s",
                (beta.tenant_id, alpha.tenant_id),
            )


def test_another_workspaces_ingestion_email_log_is_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from ingestion_email_log where id = %s",
            (beta.ingestion_email_log_id,),
        )
        assert cur.fetchone() is None


def test_a_member_cannot_write_ingestion_email_log_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into ingestion_email_log (tenant_id,message_id,from_address,from_domain) "
                "values (%s,%s,'attacker@evil.test','evil.test')",
                (beta.tenant_id, f"<hijack-{uuid4().hex[:8]}@evil.test>"),
            )


def test_another_workspaces_ingestion_jobs_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from ingestion_jobs where id = %s",
            (beta.ingestion_jobs_id,),
        )
        assert cur.fetchone() is None


def test_a_member_cannot_write_ingestion_jobs_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into ingestion_jobs (tenant_id,job_type) values (%s,'email_ingest')",
                (beta.tenant_id,),
            )


def test_another_workspaces_catalogue_imports_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from catalogue_imports where id = %s",
            (beta.catalogue_import_id,),
        )
        assert cur.fetchone() is None


def test_a_member_cannot_write_a_catalogue_import_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into catalogue_imports "
                "(tenant_id,supplier_id,file_name,file_path,file_size_bytes,file_format,"
                "created_by) "
                "values (%s,%s,'hijack.csv','hijack/hijack.csv',1024,'csv',%s)",
                (beta.tenant_id, beta.supplier_id, alpha.membership_id),
            )


# --- 014-accounting-integration: connection, vendor, bill, match, discrepancy ---


def test_another_workspaces_accounting_connections_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from accounting_connection where id = %s",
            (beta.accounting_connection_id,),
        )
        assert cur.fetchone() is None


def test_a_member_cannot_write_an_accounting_connection_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into accounting_connection "
                "(tenant_id,provider,realm_id,display_name,access_token,refresh_token,"
                "status,connected_by) "
                "values (%s,'quickbooks','realm-hijack','Hijack Connection','token',"
                "'refresh','active',%s)",
                (beta.tenant_id, alpha.membership_id),
            )


def test_another_workspaces_synced_vendors_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from synced_vendor where id = %s",
            (beta.synced_vendor_id,),
        )
        assert cur.fetchone() is None


def test_a_worker_session_cannot_write_synced_vendor_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        _act_as_tenant_sync(cur, alpha.tenant_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into synced_vendor "
                "(tenant_id,connection_id,provider_vendor_id,display_name) "
                "values (%s,%s,'vendor-hijack','Hijack Vendor')",
                (beta.tenant_id, beta.accounting_connection_id),
            )


def test_another_workspaces_synced_bills_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from synced_bill where id = %s",
            (beta.synced_bill_id,),
        )
        assert cur.fetchone() is None


def test_a_worker_session_cannot_write_synced_bill_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        _act_as_tenant_sync(cur, alpha.tenant_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into synced_bill "
                "(tenant_id,connection_id,provider_bill_id,vendor_id,"
                "amount,currency,bill_date,provider_status) "
                "values (%s,%s,'bill-hijack',%s,200,'GBP',current_date,'open')",
                (beta.tenant_id, beta.accounting_connection_id, beta.synced_vendor_id),
            )


def test_another_workspaces_purchase_bill_matches_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from purchase_bill_match where id = %s",
            (beta.purchase_bill_match_id,),
        )
        assert cur.fetchone() is None


def test_a_worker_session_cannot_write_purchase_bill_match_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        _act_as_tenant_sync(cur, alpha.tenant_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into purchase_bill_match "
                "(tenant_id,synced_bill_id,purchase_record_id,match_method,matched_by) "
                "values (%s,%s,%s,'automatic',null)",
                (beta.tenant_id, beta.synced_bill_id, beta.purchase_record_id),
            )


def test_another_workspaces_reconciliation_discrepancies_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from reconciliation_discrepancy where id = %s",
            (beta.reconciliation_discrepancy_id,),
        )
        assert cur.fetchone() is None


def test_a_worker_session_cannot_write_reconciliation_discrepancy_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        _act_as_tenant_sync(cur, alpha.tenant_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into reconciliation_discrepancy "
                "(tenant_id,discrepancy_type,synced_bill_id,status) "
                "values (%s,'unmatched_bill',%s,'open')",
                (beta.tenant_id, beta.synced_bill_id),
            )


def test_another_workspaces_pos_connections_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from pos_connection where id = %s",
            (beta.pos_connection_id,),
        )
        assert cur.fetchone() is None


def test_a_member_cannot_write_a_pos_connection_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into pos_connection "
                "(tenant_id,provider,external_account_id,external_account_name,"
                "access_token,refresh_token,status,connected_by) "
                "values (%s,'square','merchant-hijack','Hijack Connection',"
                "'token','refresh','active',%s)",
                (beta.tenant_id, alpha.membership_id),
            )


def test_another_workspaces_synced_product_signals_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from synced_product_signal where id = %s",
            (beta.synced_product_signal_id,),
        )
        assert cur.fetchone() is None


def test_a_worker_session_cannot_write_synced_product_signal_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        _act_as_tenant_sync(cur, alpha.tenant_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into synced_product_signal "
                "(tenant_id,pos_connection_id,external_item_id,external_item_name) "
                "values (%s,%s,'item-hijack','Hijack Item')",
                (beta.tenant_id, beta.pos_connection_id),
            )


def test_another_workspaces_pos_product_matches_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select id from pos_product_match where id = %s",
            (beta.pos_product_match_id,),
        )
        assert cur.fetchone() is None


def test_a_worker_session_cannot_write_pos_product_match_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        _act_as_tenant_sync(cur, alpha.tenant_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into pos_product_match "
                "(tenant_id,synced_product_signal_id,workspace_product_id,match_method) "
                "values (%s,%s,%s,'automatic')",
                (beta.tenant_id, beta.synced_product_signal_id, beta.workspace_product_id),
            )


# --- in-app feedback (025-user-feedback, T006) -------------------------------
# Cross-tenant isolation only. Within-tenant rules (own-or-owner, operator, forward-only status)
# have their proof in test_feedback_isolation.py.


def test_another_workspaces_feedback_submissions_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as_feedback_app(cur, alpha)
        cur.execute(
            "select id from feedback_submission where id = %s", (beta.feedback_submission_id,)
        )
        assert cur.fetchall() == []
        cur.execute("select id from feedback_submission")
        assert cur.fetchall() == [(alpha.feedback_submission_id,)]


def test_another_workspaces_feedback_attachments_are_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as_feedback_app(cur, alpha)
        cur.execute(
            "select id from feedback_attachment where id = %s", (beta.feedback_attachment_id,)
        )
        assert cur.fetchall() == []
        cur.execute("select id from feedback_attachment")
        assert cur.fetchall() == [(alpha.feedback_attachment_id,)]


def test_a_member_cannot_write_a_feedback_submission_into_another_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as_feedback_app(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into feedback_submission "
                "(tenant_id,submitter_user_id,submitter_name,submitter_email,member_role,"
                "text_content,page_path,app_version,locale,is_demo,idempotency_key) "
                "values (%s,%s,'x','x@example.test','owner','hello','/','t','en',false,%s)",
                (beta.tenant_id, alpha.user_id, uuid4()),
            )


def test_a_token_used_directly_against_postgrest_cannot_touch_the_feedback_tables(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Debate-review D1/F3 (2026-11-20): `authenticated` (PostgREST) has no feedback grants, so a
    member's own token cannot read, insert, change or delete feedback outside the API."""
    conn, alpha, _beta = workspaces
    statements = [
        ("select id from feedback_submission", ()),
        ("select id from feedback_attachment", ()),
        (
            "insert into feedback_submission "
            "(tenant_id,submitter_user_id,submitter_name,submitter_email,member_role,"
            "text_content,page_path,app_version,locale,is_demo,idempotency_key) "
            "values (%s,%s,'x','x@example.test','owner','hello','/','t','en',false,%s)",
            (alpha.tenant_id, alpha.user_id, uuid4()),
        ),
        ("update feedback_submission set status = 'reviewed'", ()),
        ("delete from feedback_submission", ()),
        ("select feedback_operator_labels(%s)", (alpha.feedback_submission_id,)),
    ]
    for sql, params in statements:
        with conn.cursor() as cur:
            cur.execute("savepoint direct_access")
            act_as(cur, alpha)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute(sql, params)  # type: ignore[arg-type]
            cur.execute("rollback to savepoint direct_access")


def test_feedback_storage_object_from_another_workspace_is_invisible(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The feedback bucket is insert-only for clients: nothing is readable through Storage RLS,
    not another workspace's object and not even the member's own."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "select name from storage.objects where bucket_id = 'feedback-attachments' "
            "and name = %s",
            (beta.feedback_storage_path,),
        )
        assert cur.fetchall() == []
        cur.execute(
            "select name from storage.objects where bucket_id = 'feedback-attachments' "
            "and name = %s",
            (alpha.feedback_storage_path,),
        )
        assert cur.fetchall() == []


def test_a_member_can_upload_only_under_their_own_feedback_prefix(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            "insert into storage.objects (bucket_id,name,owner) "
            "values ('feedback-attachments',%s,%s)",
            (f"tenants/{alpha.tenant_id}/feedback/{uuid4()}/new.png", alpha.user_id),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into storage.objects (bucket_id,name,owner) "
                "values ('feedback-attachments',%s,%s)",
                (f"tenants/{beta.tenant_id}/feedback/{uuid4()}/new.png", alpha.user_id),
            )


# --- the guarantee itself ---------------------------------------------------


def test_rls_is_enabled_and_forced_on_every_tenant_scoped_table(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """ENABLE without FORCE exempts the table owner, and migrations run as the owner.

    Without FORCE, every test above could pass while production leaked.
    """
    conn, _alpha, _beta = workspaces
    expected = {
        "tenant",
        "membership",
        "member_invitation",
        "audit_event",
        "platform_invitation",
        "workspace_product",
        "pack_definition",
        "product_substitute",
        "supplier",
        "product_alias",
        "import_job",
        "canonical_product",
        "document",
        "quotation",
        "quotation_line",
        "field_extraction",
        "extraction_job",
        "review_task",
        "match_candidate",
        "match_task",
        "match_decision",
        "landed_cost",
        "match_resolution_idempotency",
        "basket_split_job",
        "alert_dismissal",
        "purchase_record",
        "saving_record",
        "export_job",
        "billing_account",
        "plan",
        "branch",
        "cost_centre",
        "budget",
        "branch_role_assignment",
        "purchase_request",
        "purchase_request_line",
        "approval_step",
        "threshold_rule",
        "approval_delegation",
        "device_registration",
        "low_stock_report",
        "push_notification",
        "supplier_commercial_term",
        "supplier_scorecard_snapshot",
        "supplier_scorecard_metric",
        "supplier_scorecard_evidence",
        "negotiation_brief",
        "negotiation_brief_item",
        "negotiation_brief_item_evidence",
        "negotiation_brief_action",
        "tenant_email_config",
        "ingestion_email_log",
        "ingestion_jobs",
        "catalogue_imports",
        "accounting_connection",
        "synced_vendor",
        "synced_bill",
        "purchase_bill_match",
        "reconciliation_discrepancy",
        "pos_connection",
        "synced_product_signal",
        "pos_product_match",
        "purchase_order_edit_idempotency",
        "feedback_submission",
        "feedback_attachment",
    }
    with conn.cursor() as cur:
        cur.execute(
            "select relname, relrowsecurity, relforcerowsecurity from pg_class "
            "where relname = any(%s)",
            (list(expected),),
        )
        rows = cur.fetchall()
    assert {r[0] for r in rows} == expected
    for name, enabled, forced in rows:
        assert enabled, f"row level security is not ENABLED on {name}"
        assert forced, f"row level security is not FORCED on {name}"


# --- PR2 follow-up findings 5 & 6 (2026-09-27) -------------------------------
#
# Finding 5: saving_record's single uniform `for all` policy let any authenticated tenant member
# — any role, not just the app's own WRITE_ROLES = (owner, buyer) — insert a saving_record already
# at status='verified' with fabricated amounts, bypassing require_role() entirely, since the
# immutability trigger only fires on UPDATE/DELETE, never INSERT. Closed by
# 20260927000000_saving_record_rls_hardening.sql: four operation-specific policies replace it.
#
# Finding 6: a plain single-column FK from a tenant-scoped child to another tenant-scoped parent
# only checks the referenced row exists ANYWHERE, not that it belongs to the same tenant as the
# child's own tenant_id — a cross-tenant existence oracle and a real data-corruption risk, distinct
# from (and not caught by) the ordinary tenant_id RLS check. Closed for 45 confirmed instances by
# 20260927000001_composite_tenant_foreign_keys.sql; pack_definition is the originally-diagnosed
# case, plus two more of the 45 as a representative sample of the fix's different shapes
# (self-referential, and a membership-referencing column).


def _insert_second_member(
    cur: psycopg.Cursor, workspace: Workspace, *, role: str, label: str
) -> tuple[UUID, UUID]:
    """A second real membership in `workspace`'s own tenant, carrying a different role."""
    user_id, membership_id = uuid4(), uuid4()
    cur.execute("reset role")
    cur.execute("select set_config('request.jwt.claims', '{}', true)")
    cur.execute(
        "insert into auth.users (id,email) values (%s,%s)",
        (user_id, f"{workspace.name}-{label}@example.test"),
    )
    cur.execute(
        "insert into membership (id,tenant_id,user_id,email,role,is_active_workspace) "
        "values (%s,%s,%s,%s,%s,true)",
        (
            membership_id,
            workspace.tenant_id,
            user_id,
            f"{workspace.name}-{label}@example.test",
            role,
        ),
    )
    return user_id, membership_id


def _act_as_role(
    cur: psycopg.Cursor,
    workspace: Workspace,
    user_id: UUID,
    role: str,
    *,
    db_role: str = "authenticated",
) -> None:
    cur.execute(f"set local role {db_role}")
    cur.execute(
        "select set_config('request.jwt.claims', %s, true)",
        (
            f'{{"sub":"{user_id}","tenant_id":"{workspace.tenant_id}",'
            f'"role":"authenticated","member_role":"{role}"}}',
        ),
    )


def _insert_extra_purchase_record(cur: psycopg.Cursor, workspace: Workspace) -> UUID:
    """A fresh purchase_record, distinct from the fixture's own — saving_record_unique_purchase
    means the fixture's pre-seeded purchase_record_id can back only one saving_record."""
    purchase_record_id = uuid4()
    cur.execute(
        "insert into purchase_record (id,tenant_id,workspace_product_id,supplier_id,"
        "recorded_by,quantity,base_unit,unit_price_amount,unit_price_currency,"
        "total_paid_amount,total_paid_currency,delivery_result) "
        "values (%s,%s,%s,%s,%s,1,'each',100,'GBP',100,'GBP','delivered')",
        (
            purchase_record_id,
            workspace.tenant_id,
            workspace.workspace_product_id,
            workspace.supplier_id,
            workspace.membership_id,
        ),
    )
    return purchase_record_id


def _pending_saving_record_payload(
    workspace: Workspace, purchase_record_id: UUID
) -> tuple[str, tuple[object, ...]]:
    sql = (
        "insert into saving_record (id,tenant_id,purchase_record_id,workspace_product_id,"
        "supplier_id,baseline_policy,baseline_source_landed_cost_ids,actual_value_amount,"
        "actual_value_currency,calculation_version,calculation_inputs,recorded_by) "
        "values (%s,%s,%s,%s,%s,'none_available','{}',100,'GBP','test-v1','{}'::jsonb,%s)"
    )
    return sql, (
        uuid4(),
        workspace.tenant_id,
        purchase_record_id,
        workspace.workspace_product_id,
        workspace.supplier_id,
        workspace.membership_id,
    )


def test_a_demoted_member_cannot_insert_a_saving_record_on_a_stale_token(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Codex review of PR2 follow-up finding 5: current_member_role() reads the JWT claim, which
    can be stale relative to the live membership row. A member demoted from owner to viewer must
    lose write access on their VERY NEXT statement, not only once their token is refreshed --
    current_membership_role() (a live lookup, not a claim read) is what makes that true."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        purchase_record_id = _insert_extra_purchase_record(cur, alpha)

        # The owner-guard trigger refuses to demote a tenant's last active owner -- mint a second
        # one first so alpha's own membership can legitimately be demoted.
        _insert_second_member(cur, alpha, role="owner", label="second-owner")
        cur.execute("reset role")
        cur.execute("select set_config('request.jwt.claims', '{}', true)")
        cur.execute("update membership set role = 'viewer' where id = %s", (alpha.membership_id,))

        # alpha's own claims() still says "owner" -- a stale, unrefreshed token, exactly as a real
        # demoted member's existing session would present until they next sign in.
        act_as_ledger_app(cur, alpha)
        sql, params = _pending_saving_record_payload(alpha, purchase_record_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(sql, params)


def test_a_verification_update_cannot_also_smuggle_in_evidence_changes(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Codex review of PR2 follow-up finding 5: the pending -> verified UPDATE must only ever
    touch status/verified_at/verified_by. Proves the trigger, not just the RLS check, refuses a
    single statement that verifies AND rewrites the evidence it is meant to freeze."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        purchase_record_id = _insert_extra_purchase_record(cur, alpha)
        sql, params = _pending_saving_record_payload(alpha, purchase_record_id)
        saving_id = params[0]
        cur.execute(sql, params)

        with pytest.raises(psycopg.errors.RestrictViolation, match="metadata"):
            cur.execute(
                "update saving_record set status='verified', verified_at=now(), "
                "verified_by=%s, actual_value_amount=999999 where id=%s and status='pending'",
                (alpha.membership_id, saving_id),
            )
        conn.rollback()


def test_a_viewer_cannot_insert_a_saving_record(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        purchase_record_id = _insert_extra_purchase_record(cur, alpha)

        viewer_user_id, _viewer_membership_id = _insert_second_member(
            cur, alpha, role="viewer", label="viewer5"
        )
        _act_as_role(cur, alpha, viewer_user_id, "viewer", db_role="ledger_app")
        sql, params = _pending_saving_record_payload(alpha, purchase_record_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(sql, params)


def test_a_member_cannot_insert_an_already_verified_saving_record(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The exact PR2 finding-5 exploit: an owner-role INSERT that starts pre-verified."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into saving_record (id,tenant_id,purchase_record_id,"
                "workspace_product_id,supplier_id,status,baseline_policy,"
                "baseline_source_landed_cost_ids,actual_value_amount,actual_value_currency,"
                "delta_amount,delta_currency,calculation_version,calculation_inputs,"
                "recorded_by,verified_by,verified_at) "
                "values (%s,%s,%s,%s,%s,'verified','none_available','{}',100,'GBP',"
                "0,'GBP','test-v1','{}'::jsonb,%s,%s,now())",
                (
                    uuid4(),
                    alpha.tenant_id,
                    alpha.purchase_record_id,
                    alpha.workspace_product_id,
                    alpha.supplier_id,
                    alpha.membership_id,
                    alpha.membership_id,
                ),
            )


def test_an_owner_can_record_and_then_verify_a_saving(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The legitimate two-step flow still works after the RLS hardening."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        second_purchase_id = _insert_extra_purchase_record(cur, alpha)
        sql, params = _pending_saving_record_payload(alpha, second_purchase_id)
        saving_id = params[0]
        cur.execute(sql, params)  # succeeds: pending, owner, no verification metadata

        cur.execute(
            "update saving_record set status='verified', verified_at=now(), "
            "verified_by=%s where id=%s and status='pending' returning status",
            (alpha.membership_id, saving_id),
        )
        assert cur.fetchone() == ("verified",)


def test_a_viewer_cannot_verify_a_pending_saving_record(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        purchase_record_id = _insert_extra_purchase_record(cur, alpha)
        sql, params = _pending_saving_record_payload(alpha, purchase_record_id)
        saving_id = params[0]
        cur.execute(sql, params)

        viewer_user_id, _ = _insert_second_member(cur, alpha, role="viewer", label="viewer5b")
        _act_as_role(cur, alpha, viewer_user_id, "viewer", db_role="ledger_app")
        cur.execute(
            "update saving_record set status='verified', verified_at=now(), "
            "verified_by=%s where id=%s and status='pending'",
            (alpha.membership_id, saving_id),
        )
        assert cur.rowcount == 0  # RLS's USING clause hides the row from this role entirely


def test_nobody_can_delete_a_saving_record_via_authenticated_role(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute("delete from saving_record where id = %s", (alpha.saving_record_id,))


def test_a_member_cannot_write_a_cross_tenant_pack_definition_reference(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """PR2 follow-up finding 6, the originally-diagnosed instance. Before the composite FK,
    this insert succeeded: tenant_id RLS only checks tenant_id itself, and the single-column FK
    only checked that beta's workspace_product_id existed SOMEWHERE, not that it belonged to
    alpha. It must now fail at the FK, not the RLS layer.
    """
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            cur.execute(
                "insert into pack_definition (tenant_id,workspace_product_id,pack_count,"
                "unit_size) values (%s,%s,6,1)",
                (alpha.tenant_id, beta.workspace_product_id),
            )


def test_a_member_cannot_write_a_cross_tenant_quotation_line_reference(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """A second shape: ON DELETE CASCADE, quotation_line -> quotation."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            cur.execute(
                "insert into quotation_line (id,tenant_id,quotation_id,line_number,"
                "original_text,quantity,unit_price_amount,unit_price_currency) "
                "values (%s,%s,%s,1,'cross-tenant test',1,10,'GBP')",
                (uuid4(), alpha.tenant_id, beta.quotation_id),
            )


def test_a_member_cannot_write_a_cross_tenant_membership_reference(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """A third shape: a column referencing membership, the table the composite-FK pattern
    (GitHub issue #7) was originally introduced for."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            cur.execute(
                "insert into document (id,tenant_id,storage_bucket,storage_path,mime_type,"
                "source_channel,created_by) values (%s,%s,'quotations',%s,"
                "'application/pdf','upload',%s)",
                (
                    uuid4(),
                    alpha.tenant_id,
                    f"tenants/{alpha.tenant_id}/quotations/cross-tenant-test.pdf",
                    beta.membership_id,
                ),
            )


def test_a_member_cannot_write_a_cross_tenant_document_reference(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """One of the 6 FKs 20260927000001 deferred because the parent (document) first needed its
    own unique (tenant_id, id). Before 20260929000000 this insert succeeded: the row carries
    alpha's own tenant_id, so RLS passes, and beta's document_id exists, so the FK passed."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            cur.execute(
                "insert into quotation (tenant_id,document_id) values (%s,%s)",
                (alpha.tenant_id, beta.document_id),
            )


def test_a_member_cannot_link_purchase_order_to_cross_tenant_request_or_line(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """US4 draft-order links are tenant-pinned at both header and line level.

    Before the composite line constraints, a line could point at a request line that did not belong
    to the header's source request. A cross-tenant variant must fail in the database, not depend on
    API-side filtering.
    """
    conn, alpha, beta = workspaces
    order_id = uuid4()
    beta_order_id = uuid4()
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        cur.execute("savepoint cross_tenant_order_header")
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            cur.execute(
                "insert into purchase_order (id,tenant_id,order_number,supplier_id,order_date,"
                "total_amount,total_currency,tax_amount,tax_currency,source_reference,"
                "created_by,source_request_id) "
                "values (%s,%s,%s,%s,current_date,10,'GBP',0,'GBP','test',%s,%s)",
                (
                    uuid4(),
                    alpha.tenant_id,
                    f"PO-XREQ-{uuid4().hex[:8]}",
                    alpha.supplier_id,
                    alpha.membership_id,
                    beta.purchase_request_id,
                ),
            )
        cur.execute("rollback to savepoint cross_tenant_order_header")

        cur.execute(
            "insert into purchase_order (id,tenant_id,order_number,supplier_id,order_date,"
            "total_amount,total_currency,tax_amount,tax_currency,source_reference,"
            "created_by,source_request_id) "
            "values (%s,%s,%s,%s,current_date,10,'GBP',0,'GBP','test',%s,%s)",
            (
                order_id,
                alpha.tenant_id,
                f"PO-XLINE-{uuid4().hex[:8]}",
                alpha.supplier_id,
                alpha.membership_id,
                alpha.purchase_request_id,
            ),
        )

        cur.execute("savepoint cross_tenant_order_line")
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            cur.execute(
                "insert into purchase_order_line (tenant_id,purchase_order_id,line_number,"
                "workspace_product_id,description,ordered_quantity,base_unit,unit_price_amount,"
                "unit_price_currency,tax_amount,tax_currency,line_total_amount,"
                "line_total_currency,source_request_id,source_request_line_id) "
                "values (%s,%s,1,%s,'cross tenant line',1,'each',10,'GBP',0,'GBP',10,'GBP',%s,%s)",
                (
                    alpha.tenant_id,
                    order_id,
                    alpha.workspace_product_id,
                    alpha.purchase_request_id,
                    beta.purchase_request_line_id,
                ),
            )
        cur.execute("rollback to savepoint cross_tenant_order_line")
        act_as_ledger_app(cur, beta)
        cur.execute(
            "insert into purchase_order (id,tenant_id,order_number,supplier_id,order_date,"
            "total_amount,total_currency,tax_amount,tax_currency,source_reference,"
            "created_by,source_request_id) "
            "values (%s,%s,%s,%s,current_date,10,'GBP',0,'GBP','test',%s,%s)",
            (
                beta_order_id,
                beta.tenant_id,
                f"PO-OWN-{uuid4().hex[:8]}",
                beta.supplier_id,
                beta.membership_id,
                beta.purchase_request_id,
            ),
        )
        # A purchase order is only valid with a line, so the listing can read it back.
        cur.execute(
            "insert into purchase_order_line (tenant_id,purchase_order_id,line_number,"
            "workspace_product_id,description,ordered_quantity,base_unit,unit_price_amount,"
            "unit_price_currency,tax_amount,tax_currency,line_total_amount,"
            "line_total_currency,source_request_id,source_request_line_id) "
            "values (%s,%s,1,%s,'own line',1,'each',10,'GBP',0,'GBP',10,'GBP',%s,%s)",
            (
                beta.tenant_id,
                beta_order_id,
                beta.workspace_product_id,
                beta.purchase_request_id,
                beta.purchase_request_line_id,
            ),
        )

    service = OrdersService()
    monkeypatch.setattr(service, "_transaction", lambda _: conn.cursor(row_factory=dict_row))
    page = service.search_orders(member=beta.owner())
    assert [order.id for order in page.items] == [beta_order_id]
    assert page.total == page.total_count == 1  # Alpha's order is outside Beta's scope.


def test_purchase_order_line_direct_delete_requires_draft_parent(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    draft_order_id = uuid4()
    submitted_order_id = uuid4()
    draft_line_id = uuid4()
    submitted_line_id = uuid4()

    with conn.cursor() as cur:
        cur.execute("reset role")
        for order_id, status, line_id in (
            (draft_order_id, "draft", draft_line_id),
            (submitted_order_id, "submitted", submitted_line_id),
        ):
            cur.execute(
                "insert into purchase_order (id,tenant_id,order_number,supplier_id,status,"
                "order_date,total_amount,total_currency,tax_amount,tax_currency,"
                "source_reference,created_by) "
                "values (%s,%s,%s,%s,%s,current_date,10,'GBP',0,'GBP','rls-delete',%s)",
                (
                    order_id,
                    alpha.tenant_id,
                    f"PO-RLS-{status}-{uuid4().hex[:8]}",
                    alpha.supplier_id,
                    status,
                    alpha.membership_id,
                ),
            )
            cur.execute(
                "insert into purchase_order_line (id,tenant_id,purchase_order_id,line_number,"
                "workspace_product_id,description,ordered_quantity,base_unit,unit_price_amount,"
                "unit_price_currency,tax_amount,tax_currency,line_total_amount,"
                "line_total_currency) "
                "values (%s,%s,%s,1,%s,%s,1,'each',10,'GBP',0,'GBP',10,'GBP')",
                (
                    line_id,
                    alpha.tenant_id,
                    order_id,
                    alpha.workspace_product_id,
                    f"{status} line",
                ),
            )

        act_as_ledger_app(cur, alpha)
        cur.execute("delete from purchase_order_line where id = %s", (submitted_line_id,))
        assert cur.rowcount == 0
        cur.execute("select count(*) from purchase_order_line where id = %s", (submitted_line_id,))
        assert cur.fetchone()[0] == 1

        cur.execute("delete from purchase_order_line where id = %s", (draft_line_id,))
        assert cur.rowcount == 1
        cur.execute("select count(*) from purchase_order_line where id = %s", (draft_line_id,))
        assert cur.fetchone()[0] == 0


def test_no_single_column_foreign_key_links_two_tenant_scoped_tables(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Schema invariant, not a sample: every FK from a tenant-scoped child to a tenant-scoped
    parent must include tenant_id, or a cross-tenant reference can satisfy it. Catches any future
    migration that reintroduces the pattern, not just the 51 already fixed."""
    conn, _alpha, _beta = workspaces
    with conn.cursor() as cur:
        cur.execute("reset role")
        cur.execute(
            """
            select ct.relname, c.conname
            from pg_constraint c
            join pg_class ct on ct.oid = c.conrelid
            join pg_namespace n on n.oid = ct.relnamespace
            join pg_class pt on pt.oid = c.confrelid
            where c.contype = 'f' and n.nspname = 'public'
              and not exists (
                select 1
                from unnest(c.conkey, c.confkey) as k(child_attnum, parent_attnum)
                join pg_attribute ca
                  on ca.attrelid = c.conrelid and ca.attnum = k.child_attnum
                join pg_attribute pa
                  on pa.attrelid = c.confrelid and pa.attnum = k.parent_attnum
                where ca.attname = 'tenant_id' and pa.attname = 'tenant_id'
              )
              and exists (
                select 1 from pg_attribute a
                where a.attrelid = ct.oid and a.attname = 'tenant_id' and not a.attisdropped
              )
              and exists (
                select 1 from pg_attribute a
                where a.attrelid = pt.oid and a.attname = 'tenant_id' and not a.attisdropped
              )
            order by 1, 2
            """
        )
        assert cur.fetchall() == []


# --- table privileges (20261018000005) ---------------------------------------------------------
#
# RLS decides which rows a role sees; these grants decide which operations it may attempt at all.
# A project whose default privileges grant ALL to anon/authenticated (hosted did, before
# 20261018000005) silently widens every narrow GRANT the migrations make. These are schema
# invariants over every table in public, not samples, so a future migration that relies on a
# default grant or adds `grant all` fails here.

_ANON_READABLE_REFERENCE_TABLES = {
    "supported_base_unit",
    "supported_currency",
    "supported_region",
    "supported_tax_model",
}


def test_anon_can_only_read_the_shared_reference_tables(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, _alpha, _beta = workspaces
    with conn.cursor() as cur:
        cur.execute("reset role")
        cur.execute(
            """
            select c.relname, a.privilege_type
            from pg_class c
            cross join lateral aclexplode(c.relacl) a
            where c.relnamespace = 'public'::regnamespace
              and c.relkind in ('r', 'p', 'v', 'm', 'S', 'f')
              and a.grantee = 'anon'::regrole
            order by 1, 2
            """
        )
        granted = cur.fetchall()
    assert granted == [(name, "SELECT") for name in sorted(_ANON_READABLE_REFERENCE_TABLES)]


def test_no_table_grants_truncate_references_trigger_or_maintain_to_client_roles(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, _alpha, _beta = workspaces
    with conn.cursor() as cur:
        cur.execute("reset role")
        cur.execute(
            """
            select c.relname, a.grantee::regrole::text, a.privilege_type
            from pg_class c
            cross join lateral aclexplode(c.relacl) a
            where c.relnamespace = 'public'::regnamespace
              and c.relkind in ('r', 'p', 'v', 'm', 'f')
              and a.grantee in ('anon'::regrole, 'authenticated'::regrole)
              and a.privilege_type in ('TRUNCATE', 'REFERENCES', 'TRIGGER', 'MAINTAIN')
            order by 1, 2, 3
            """
        )
        assert cur.fetchall() == []


def test_members_cannot_read_or_overwrite_integration_tokens(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The column-level split in 20260918000002/20260919000001 only holds while authenticated
    has no table-level SELECT or UPDATE on these tables."""
    conn, _alpha, _beta = workspaces
    with conn.cursor() as cur:
        cur.execute("reset role")
        cur.execute(
            """
            select t, col, priv, has_column_privilege(r, t, col, priv)
            from unnest(array['accounting_connection', 'pos_connection']) t
            cross join unnest(array['access_token', 'refresh_token']) col
            cross join unnest(array['SELECT', 'UPDATE']) priv
            cross join unnest(array['anon', 'authenticated']) r
            """
        )
        leaks = [row[:3] for row in cur.fetchall() if row[3]]
    assert leaks == []


def test_new_public_tables_grant_nothing_to_client_roles_by_default(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Default privileges of the migrating role: a table a future migration creates gets only the
    rights that migration grants explicitly."""
    conn, _alpha, _beta = workspaces
    with conn.cursor() as cur:
        cur.execute("reset role")
        cur.execute(
            """
            select d.defaclobjtype, a.grantee::regrole::text, a.privilege_type
            from pg_default_acl d
            cross join lateral aclexplode(d.defaclacl) a
            where d.defaclrole = 'postgres'::regrole
              and d.defaclnamespace = 'public'::regnamespace
              and d.defaclobjtype in ('r', 'S')
              and a.grantee in ('anon'::regrole, 'authenticated'::regrole)
            order by 1, 2, 3
            """
        )
        assert cur.fetchall() == []


# --- role and lifecycle guards at the table (PPS-210) -----------------------------------------


def _insert_split_job(cur: psycopg.Cursor, workspace: Workspace) -> UUID:
    job_id = uuid4()
    cur.execute(
        "insert into basket_split_job (id,tenant_id,requested_by,supplier_ids,items,status) "
        "values (%s,%s,%s,%s,'[]'::jsonb,'queued')",
        (
            job_id,
            workspace.tenant_id,
            workspace.membership_id,
            [str(workspace.supplier_id), str(uuid4())],
        ),
    )
    return job_id


def _insert_order(cur: psycopg.Cursor, workspace: Workspace, *, status: str = "draft") -> UUID:
    """A purchase order with one line, created as the acting member (an owner)."""
    order_id = uuid4()
    cur.execute(
        "insert into purchase_order (id,tenant_id,order_number,supplier_id,status,order_date,"
        "total_amount,total_currency,tax_amount,tax_currency,source_reference,created_by) "
        "values (%s,%s,%s,%s,'draft',current_date,10,'GBP',0,'GBP','test',%s)",
        (
            order_id,
            workspace.tenant_id,
            f"PO-GUARD-{uuid4().hex[:8]}",
            workspace.supplier_id,
            workspace.membership_id,
        ),
    )
    cur.execute(
        "insert into purchase_order_line (tenant_id,purchase_order_id,line_number,description,"
        "ordered_quantity,base_unit,unit_price_amount,unit_price_currency,tax_amount,"
        "tax_currency,line_total_amount,line_total_currency) "
        "values (%s,%s,1,'guard line',1,'each',10,'GBP',0,'GBP',10,'GBP')",
        (workspace.tenant_id, order_id),
    )
    for step in {
        "draft": [],
        "submitted": ["submitted"],
        "confirmed": ["submitted", "confirmed"],
        "partially_received": ["submitted", "partially_received"],
        "received": ["submitted", "received"],
        "cancelled": ["cancelled"],
        "closed": ["submitted", "received", "closed"],
    }[status]:
        cur.execute(
            "update purchase_order set status = %s::purchase_order_status where id = %s",
            (step, order_id),
        )
    return order_id


def test_a_viewer_cannot_start_or_change_a_basket_split_job(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        job_id = _insert_split_job(cur, alpha)
        viewer_user_id, _ = _insert_second_member(cur, alpha, role="viewer", label="split-viewer")
        _act_as_role(cur, alpha, viewer_user_id, "viewer")

        cur.execute("select count(*) from basket_split_job where id = %s", (job_id,))
        assert cur.fetchone() == (1,)  # reading stays open to every member
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _insert_split_job(cur, alpha)
        conn.rollback()


def test_a_viewer_update_or_delete_of_a_basket_split_job_changes_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        job_id = _insert_split_job(cur, alpha)
        viewer_user_id, _ = _insert_second_member(cur, alpha, role="viewer", label="split-viewer2")
        _act_as_role(cur, alpha, viewer_user_id, "viewer")

        cur.execute("update basket_split_job set status = 'running' where id = %s", (job_id,))
        assert cur.rowcount == 0
        cur.execute("delete from basket_split_job where id = %s", (job_id,))
        assert cur.rowcount == 0
        cur.execute("select status from basket_split_job where id = %s", (job_id,))
        assert cur.fetchone() == ("queued",)


def test_a_buyer_can_start_and_update_a_basket_split_job(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        buyer_user_id, _ = _insert_second_member(cur, alpha, role="buyer", label="split-buyer")
        _act_as_role(cur, alpha, buyer_user_id, "buyer")
        job_id = _insert_split_job(cur, alpha)
        cur.execute("update basket_split_job set status = 'running' where id = %s", (job_id,))
        assert cur.rowcount == 1


@pytest.mark.parametrize(
    ("start", "target"),
    [
        ("cancelled", "draft"),
        ("cancelled", "submitted"),
        ("closed", "received"),
        ("closed", "cancelled"),
        ("received", "draft"),
        ("received", "cancelled"),
        ("draft", "received"),
        ("draft", "confirmed"),
    ],
)
def test_an_order_cannot_take_a_status_the_lifecycle_does_not_allow(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace], start: str, target: str
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        order_id = _insert_order(cur, alpha, status=start)
        with pytest.raises(psycopg.errors.RestrictViolation, match="status"):
            cur.execute(
                "update purchase_order set status = %s::purchase_order_status where id = %s",
                (target, order_id),
            )
        conn.rollback()


@pytest.mark.parametrize(
    ("start", "target"),
    [
        ("draft", "submitted"),
        ("submitted", "draft"),
        ("draft", "cancelled"),
        ("submitted", "confirmed"),
        ("submitted", "partially_received"),
        ("confirmed", "received"),
        ("partially_received", "received"),
        ("partially_received", "cancelled"),
        ("submitted", "cancelled"),
    ],
)
def test_an_order_follows_the_lifecycle_the_api_uses(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace], start: str, target: str
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        order_id = _insert_order(cur, alpha, status=start)
        cur.execute(
            "update purchase_order set status = %s::purchase_order_status where id = %s",
            (target, order_id),
        )
        assert cur.rowcount == 1


def test_a_submitted_order_header_and_lines_are_frozen(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        order_id = _insert_order(cur, alpha, status="submitted")
        cur.execute("savepoint header_edit")
        with pytest.raises(psycopg.errors.RestrictViolation, match="draft"):
            cur.execute("update purchase_order set total_amount = 1 where id = %s", (order_id,))
        cur.execute("rollback to savepoint header_edit")

        cur.execute(
            "update purchase_order_line set unit_price_amount = 1 where purchase_order_id = %s",
            (order_id,),
        )
        assert cur.rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into purchase_order_line (tenant_id,purchase_order_id,line_number,"
                "description,ordered_quantity,base_unit,unit_price_amount,unit_price_currency,"
                "tax_amount,tax_currency,line_total_amount,line_total_currency) "
                "values (%s,%s,2,'late line',1,'each',1,'GBP',0,'GBP',1,'GBP')",
                (alpha.tenant_id, order_id),
            )


def test_a_draft_order_header_and_lines_stay_editable(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        order_id = _insert_order(cur, alpha)
        cur.execute("update purchase_order set total_amount = 2 where id = %s", (order_id,))
        assert cur.rowcount == 1
        cur.execute(
            "update purchase_order_line set unit_price_amount = 2 where purchase_order_id = %s",
            (order_id,),
        )
        assert cur.rowcount == 1


def test_a_line_cannot_be_moved_into_an_order_that_is_no_longer_a_draft(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        draft_id = _insert_order(cur, alpha)
        submitted_id = _insert_order(cur, alpha, status="submitted")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "update purchase_order_line set purchase_order_id = %s, line_number = 9 "
                "where purchase_order_id = %s",
                (submitted_id, draft_id),
            )


def test_an_order_cannot_be_inserted_past_draft(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into purchase_order (tenant_id,order_number,supplier_id,status,"
                "order_date,total_amount,total_currency,tax_amount,tax_currency,"
                "source_reference,created_by) "
                "values (%s,%s,%s,'cancelled',current_date,1,'GBP',0,'GBP','test',%s)",
                (
                    alpha.tenant_id,
                    f"PO-LATE-{uuid4().hex[:8]}",
                    alpha.supplier_id,
                    alpha.membership_id,
                ),
            )


@pytest.mark.parametrize("evidence", ["receipt", "confirmation", "outcome"])
def test_a_submitted_order_with_evidence_cannot_go_back_to_draft(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace], evidence: str
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        order_id = _insert_order(cur, alpha, status="submitted")
        if evidence == "receipt":
            cur.execute(
                "insert into delivery_receipt (tenant_id,purchase_order_id,receipt_reference,"
                "receipt_date,received_by,source_reference) values (%s,%s,%s,current_date,%s,'t')",
                (alpha.tenant_id, order_id, f"GRN-{uuid4().hex[:8]}", alpha.membership_id),
            )
        elif evidence == "outcome":
            cur.execute(
                "insert into purchase_record (tenant_id,workspace_product_id,supplier_id,"
                "recorded_by,quantity,base_unit,unit_price_amount,unit_price_currency,"
                "total_paid_amount,total_paid_currency,delivery_result,purchase_order_line_id) "
                "select %s,%s,%s,%s,1,'each',1,'GBP',1,'GBP','delivered',id "
                "from purchase_order_line where purchase_order_id = %s",
                (
                    alpha.tenant_id,
                    alpha.workspace_product_id,
                    alpha.supplier_id,
                    alpha.membership_id,
                    order_id,
                ),
            )
        else:
            cur.execute(
                "insert into supplier_confirmation (tenant_id,purchase_order_id,"
                "supplier_reference,confirmed_at,recorded_by,source_reference) "
                "values (%s,%s,%s,now(),%s,'t')",
                (alpha.tenant_id, order_id, f"SO-{uuid4().hex[:8]}", alpha.membership_id),
            )
        with pytest.raises(psycopg.errors.RestrictViolation, match="evidence"):
            cur.execute("update purchase_order set status = 'draft' where id = %s", (order_id,))
        conn.rollback()


# Supplier confirmations and delivery receipts are written only by the API, as ledger_app
# (PPS-265): it moves the order's status and runs the three-way match and the audit with them, and
# a direct one would block a withdraw or an edit of the draft's lines with none of that.
_EVIDENCE_INSERTS = {
    "supplier_confirmation": (
        "insert into supplier_confirmation (tenant_id,purchase_order_id,supplier_reference,"
        "confirmed_at,recorded_by,source_reference) values (%(tenant)s,%(order)s,'SO-1',now(),"
        "%(member)s,'t') returning id"
    ),
    "supplier_confirmation_line": (
        "insert into supplier_confirmation_line (tenant_id,supplier_confirmation_id,"
        "purchase_order_id,purchase_order_line_id,confirmed_quantity,"
        "confirmed_unit_price_amount,confirmed_unit_price_currency) "
        "select %(tenant)s,%(parent)s,%(order)s,id,1,10,'GBP' "
        "from purchase_order_line where purchase_order_id = %(order)s"
    ),
    "delivery_receipt": (
        "insert into delivery_receipt (tenant_id,purchase_order_id,receipt_reference,"
        "receipt_date,received_by,source_reference) values (%(tenant)s,%(order)s,'GRN-1',"
        "current_date,%(member)s,'t') returning id"
    ),
    "delivery_receipt_line": (
        "insert into delivery_receipt_line (tenant_id,delivery_receipt_id,purchase_order_id,"
        "purchase_order_line_id,received_quantity) select %(tenant)s,%(parent)s,%(order)s,id,1 "
        "from purchase_order_line where purchase_order_id = %(order)s"
    ),
}


@pytest.mark.parametrize("table", list(_EVIDENCE_INSERTS))
def test_a_members_token_cannot_write_order_evidence_directly(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace], table: str
) -> None:
    """An owner's own token, as PostgREST would use it, is refused on every evidence table."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        order_id = _insert_order(cur, alpha, status="submitted")
        params = {"tenant": alpha.tenant_id, "order": order_id, "member": alpha.membership_id}
        if table.endswith("_line"):
            # The parent row, as the API writes it.
            cur.execute(_EVIDENCE_INSERTS[table.removesuffix("_line")], params)
            params["parent"] = cur.fetchone()[0]

        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
            cur.execute(_EVIDENCE_INSERTS[table], params)
        conn.rollback()


@pytest.mark.parametrize("table", list(_EVIDENCE_INSERTS))
def test_the_api_role_still_writes_order_evidence(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace], table: str
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        order_id = _insert_order(cur, alpha, status="submitted")
        params = {"tenant": alpha.tenant_id, "order": order_id, "member": alpha.membership_id}
        if table.endswith("_line"):
            cur.execute(_EVIDENCE_INSERTS[table.removesuffix("_line")], params)
            params["parent"] = cur.fetchone()[0]

        cur.execute(_EVIDENCE_INSERTS[table], params)

        assert cur.rowcount == 1
        conn.rollback()


_CROSS_TENANT_INSERTS = {
    "supplier_confirmation": (
        "insert into supplier_confirmation (tenant_id,purchase_order_id,supplier_reference,"
        "confirmed_at,recorded_by,source_reference) values (%(tenant)s,%(order)s,'SO-X',now(),"
        "%(member)s,'t')"
    ),
    "supplier_confirmation_line": (
        "insert into supplier_confirmation_line (tenant_id,supplier_confirmation_id,"
        "purchase_order_id,purchase_order_line_id,confirmed_quantity) "
        "values (%(tenant)s,%(parent)s,%(order)s,%(line)s,1)"
    ),
    "delivery_receipt": (
        "insert into delivery_receipt (tenant_id,purchase_order_id,receipt_reference,"
        "receipt_date,received_by,source_reference) values (%(tenant)s,%(order)s,'GRN-X',"
        "current_date,%(member)s,'t')"
    ),
    "delivery_receipt_line": (
        "insert into delivery_receipt_line (tenant_id,delivery_receipt_id,purchase_order_id,"
        "purchase_order_line_id,received_quantity) "
        "values (%(tenant)s,%(parent)s,%(order)s,%(line)s,1)"
    ),
}


@pytest.mark.parametrize("table", list(_EVIDENCE_INSERTS))
def test_the_api_role_cannot_write_or_see_another_workspaces_order_evidence(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace], table: str
) -> None:
    """ledger_app is tenant-scoped like any member: with beta's claims, alpha's evidence is
    invisible and an insert under alpha's tenant fails its INSERT policy."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        act_as_ledger_app(cur, alpha)
        order_id = _insert_order(cur, alpha, status="submitted")
        params = {"tenant": alpha.tenant_id, "order": order_id, "member": alpha.membership_id}
        parent = table.removesuffix("_line")
        cur.execute(_EVIDENCE_INSERTS[parent], params)
        params["parent"] = cur.fetchone()[0]
        cur.execute("select id from purchase_order_line where purchase_order_id = %s", (order_id,))
        params["line"] = cur.fetchone()[0]

        act_as_ledger_app(cur, beta)
        cur.execute(f"select count(*) from {parent} where purchase_order_id = %s", (order_id,))  # noqa: S608
        assert cur.fetchone()[0] == 0
        # Explicit values under alpha's tenant, with alpha's real keys: only the policy stops it.
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
            cur.execute(_CROSS_TENANT_INSERTS[table], params)
        conn.rollback()


# member_invitation is written only by a live owner of the workspace (PPS-258). The API's
# invitation routes are owner-only, but they write through PostgREST with the caller's own token,
# so the database must hold the same line for a token used directly. Acceptance re-checks that
# the invitation's issuer is still an active owner.


def _member(cur: psycopg.Cursor, workspace: Workspace, *, role: str) -> tuple[UUID, UUID, str]:
    """Add an active member (as the database owner); return (user_id, membership_id, claims)."""
    user_id, membership_id = uuid4(), uuid4()
    email = f"member-{user_id.hex[:8]}@example.test"
    cur.execute("insert into auth.users (id,email) values (%s,%s)", (user_id, email))
    cur.execute(
        "insert into membership (id,tenant_id,user_id,email,role) values (%s,%s,%s,%s,%s)",
        (membership_id, workspace.tenant_id, user_id, email, role),
    )
    claims = json.dumps(
        {
            "sub": str(user_id),
            "tenant_id": str(workspace.tenant_id),
            "role": "authenticated",
            "member_role": role,
        }
    )
    return user_id, membership_id, claims


def _act_with_claims(cur: psycopg.Cursor, claims: str) -> None:
    cur.execute("set local role authenticated")
    cur.execute("select set_config('request.jwt.claims', %s, true)", (claims,))


_API_INVITATION_INSERT = (
    # The columns the API sends (modules/members/invitations.py, issue).
    "insert into member_invitation "
    "(tenant_id,email,display_name,role,token_hash,invited_by,expires_at,status) "
    "values (%s,%s,null,%s,%s,%s,now() + interval '7 days','pending') returning id"
)


def _pending_invitation(cur: psycopg.Cursor, workspace: Workspace, *, invited_by: UUID) -> UUID:
    """Seed a pending buyer invitation (as the database owner)."""
    cur.execute(
        _API_INVITATION_INSERT,
        (
            workspace.tenant_id,
            f"invitee-{uuid4().hex[:8]}@example.test",
            "buyer",
            uuid4().hex,
            invited_by,
        ),
    )
    return cur.fetchone()[0]


@pytest.mark.parametrize("role", ["buyer", "approver", "viewer"])
def test_a_non_owner_cannot_issue_an_invitation(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
    role: str,
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, membership_id, claims = _member(cur, alpha, role=role)
        _act_with_claims(cur, claims)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                _API_INVITATION_INSERT,
                (
                    alpha.tenant_id,
                    "second-account@example.test",
                    "owner",
                    uuid4().hex,
                    membership_id,
                ),
            )


@pytest.mark.parametrize("role", ["buyer", "approver", "viewer"])
def test_a_non_owner_cannot_see_or_change_invitations(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
    role: str,
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        invitation_id = _pending_invitation(cur, alpha, invited_by=alpha.membership_id)
        _user, _membership, claims = _member(cur, alpha, role=role)
        _act_with_claims(cur, claims)
        cur.execute("select count(*) from member_invitation where id = %s", (invitation_id,))
        assert cur.fetchone()[0] == 0
        cur.execute(
            "update member_invitation set token_hash = %s, expires_at = now() + interval '30 days' "
            "where id = %s",
            (uuid4().hex, invitation_id),
        )
        assert cur.rowcount == 0
        cur.execute(
            "update member_invitation set status = 'revoked' where id = %s", (invitation_id,)
        )
        assert cur.rowcount == 0


@pytest.mark.parametrize(
    "assignment",
    [
        "role = 'owner'",
        "email = 'someone-else@example.test'",
        "tenant_id = tenant_id",
        "invited_by = invited_by",
    ],
)
def test_an_owner_cannot_rewrite_who_or_what_an_invitation_is_for(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
    assignment: str,
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        invitation_id = _pending_invitation(cur, alpha, invited_by=alpha.membership_id)
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                f"update member_invitation set {assignment} where id = %s", (invitation_id,)
            )


def test_no_client_role_can_delete_an_invitation(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        invitation_id = _pending_invitation(cur, alpha, invited_by=alpha.membership_id)
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute("delete from member_invitation where id = %s", (invitation_id,))


def test_an_owner_cannot_record_someone_else_as_the_inviter(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, colleague_id, _claims = _member(cur, alpha, role="owner")
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                _API_INVITATION_INSERT,
                (alpha.tenant_id, "invitee@example.test", "buyer", uuid4().hex, colleague_id),
            )


def test_a_demoted_owner_with_an_owner_token_cannot_issue_an_invitation(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The role comes from the live membership, not the token's member_role claim."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, membership_id, claims = _member(cur, alpha, role="owner")
        cur.execute("update membership set role = 'buyer' where id = %s", (membership_id,))
        _act_with_claims(cur, claims)  # the token still says owner
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                _API_INVITATION_INSERT,
                (
                    alpha.tenant_id,
                    "second-account@example.test",
                    "owner",
                    uuid4().hex,
                    membership_id,
                ),
            )


def test_an_owner_can_still_issue_list_rotate_and_revoke_invitations(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        cur.execute(
            _API_INVITATION_INSERT,
            (alpha.tenant_id, "new-buyer@example.test", "buyer", uuid4().hex, alpha.membership_id),
        )
        invitation_id = cur.fetchone()[0]
        cur.execute(
            "select id from member_invitation where status = 'pending' and id = %s",
            (invitation_id,),
        )
        assert cur.fetchone() is not None
        cur.execute(
            "update member_invitation set token_hash = %s, expires_at = now() + interval '7 days' "
            "where id = %s and status = 'pending'",
            (uuid4().hex, invitation_id),
        )
        assert cur.rowcount == 1
        cur.execute(
            "update member_invitation set status = 'revoked' where id = %s and status = 'pending'",
            (invitation_id,),
        )
        assert cur.rowcount == 1


def test_accepting_an_invitation_whose_inviter_is_not_an_active_owner_is_refused(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, buyer_id, _claims = _member(cur, alpha, role="buyer")
        token_hash = uuid4().hex
        email = f"escalation-{uuid4().hex[:8]}@example.test"
        cur.execute(_API_INVITATION_INSERT, (alpha.tenant_id, email, "owner", token_hash, buyer_id))
        invitee = uuid4()
        cur.execute("insert into auth.users (id,email) values (%s,%s)", (invitee, email))
        cur.execute("select accept_member_invitation(%s, %s, %s)", (token_hash, invitee, email))
        assert cur.fetchone()[0] is None
        cur.execute(
            "select count(*) from membership where tenant_id = %s and user_id = %s",
            (alpha.tenant_id, invitee),
        )
        assert cur.fetchone()[0] == 0


def test_accepting_an_owner_issued_invitation_still_works(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        token_hash = uuid4().hex
        email = f"welcome-{uuid4().hex[:8]}@example.test"
        cur.execute(
            _API_INVITATION_INSERT,
            (alpha.tenant_id, email, "buyer", token_hash, alpha.membership_id),
        )
        invitee = uuid4()
        cur.execute("insert into auth.users (id,email) values (%s,%s)", (invitee, email))
        cur.execute("select accept_member_invitation(%s, %s, %s)", (token_hash, invitee, email))
        assert cur.fetchone()[0] is not None


@pytest.mark.parametrize("change", ["role = 'buyer'", "status = 'removed'"])
def test_an_owner_who_stops_being_an_owner_has_their_pending_invitations_revoked(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
    change: str,
) -> None:
    """Acceptance refuses an invitation whose issuer is no longer an active owner, so it must not
    stay pending: a co-owner would re-send a link that cannot work."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, issuer_id, _claims = _member(cur, alpha, role="owner")
        theirs = _pending_invitation(cur, alpha, invited_by=issuer_id)
        others = _pending_invitation(cur, alpha, invited_by=alpha.membership_id)
        act_as(cur, alpha)  # the remaining owner makes the change, as the API does
        cur.execute(f"update membership set {change} where id = %s", (issuer_id,))
        cur.execute("reset role")
        cur.execute(
            "select id, status from member_invitation where id = any(%s)", ([theirs, others],)
        )
        statuses = dict(cur.fetchall())
        assert statuses[theirs] == "revoked"
        assert statuses[others] == "pending"


# Authorization follows the live membership, never the token's member_role claim (PPS-260): when an
# owner demotes a member, the old role's database powers go at once, not when the token expires.


def _demoted(cur: psycopg.Cursor, workspace: Workspace, *, was: str, now: str) -> tuple[UUID, str]:
    """A member whose token still says `was` while their membership is now `now`."""
    _user, membership_id, claims = _member(cur, workspace, role=was)
    cur.execute("update membership set role = %s where id = %s", (now, membership_id))
    return membership_id, claims


_WEBHOOK_INSERT = (
    "insert into webhook_subscription (tenant_id,endpoint_url,secret_encrypted,created_by) "
    "values (%s,'https://example.test/hook','x',%s)"
)


@pytest.mark.parametrize(
    ("was", "now", "allowed"), [("owner", "buyer", False), ("owner", "owner", True)]
)
def test_adding_a_webhook_follows_the_live_role_not_the_token(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace], was: str, now: str, allowed: bool
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        membership_id, claims = _demoted(cur, alpha, was=was, now=now)
        _act_with_claims(cur, claims)
        if allowed:
            cur.execute(_WEBHOOK_INSERT, (alpha.tenant_id, membership_id))
            assert cur.rowcount == 1
        else:
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
                cur.execute(_WEBHOOK_INSERT, (alpha.tenant_id, membership_id))
        conn.rollback()


@pytest.mark.parametrize(("now", "visible"), [("buyer", 0), ("owner", 1)])
def test_seeing_other_members_digests_follows_the_live_role_not_the_token(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace], now: str, visible: int
) -> None:
    """Owners see every member's digest subscription; a demoted owner's token must not."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _other_user, other, _other_claims = _member(cur, alpha, role="buyer")
        cur.execute(
            "insert into digest_subscription (tenant_id,membership_id,filters_digest,next_run_at) "
            "values (%s,%s,'d',now())",
            (alpha.tenant_id, other),
        )
        _membership, claims = _demoted(cur, alpha, was="owner", now=now)
        _act_with_claims(cur, claims)
        cur.execute("select count(*) from digest_subscription where membership_id = %s", (other,))
        assert cur.fetchone()[0] == visible
        conn.rollback()


# An audit event's actor is the caller (PPS-259): a member's session cannot record an event under
# another member's name, and audit_event is written only through record_audit_event.
_RECORD = (
    "select record_audit_event('test.probe', 'success'::audit_outcome, %s, %s, %s, null, null)"
)


def _actor_of(cur: psycopg.Cursor, event_id: int) -> tuple[object, object]:
    cur.execute(
        "select actor_membership_id, actor_email from audit_event where id = %s", (event_id,)
    )
    return cur.fetchone()


def test_a_member_cannot_record_an_event_as_another_member(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _other_user, other, _other_claims = _member(cur, alpha, role="buyer")
        _user, _membership, claims = _member(cur, alpha, role="buyer")
        _act_with_claims(cur, claims)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="actor"):
            cur.execute(_RECORD, (alpha.tenant_id, other, None))
        conn.rollback()


def test_an_events_actor_email_is_the_members_own_whatever_is_passed(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        user_id, membership_id, claims = _member(cur, alpha, role="buyer")
        _act_with_claims(cur, claims)
        cur.execute(_RECORD, (alpha.tenant_id, membership_id, "someone-else@example.test"))
        event_id = cur.fetchone()[0]
        cur.execute("reset role")
        assert _actor_of(cur, event_id) == (membership_id, f"member-{user_id.hex[:8]}@example.test")
        conn.rollback()


def test_a_removed_member_records_no_event_in_the_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """A removed member's token has no workspace (PPS-278); the API audits a self-removal
    server-side."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, membership_id, claims = _member(cur, alpha, role="buyer")
        cur.execute("update membership set status = 'removed' where id = %s", (membership_id,))
        _act_with_claims(cur, claims)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="without its claim"):
            cur.execute(_RECORD, (alpha.tenant_id, membership_id, None))
        conn.rollback()


def test_a_session_with_empty_claims_records_as_a_server(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """A pooled connection can carry an empty claims setting; that isn't a member session."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        cur.execute("select set_config('request.jwt.claims', '', true)")
        cur.execute(_RECORD, (alpha.tenant_id, None, "signup@procurepilot.local"))
        event_id = cur.fetchone()[0]
        assert _actor_of(cur, event_id) == (None, "signup@procurepilot.local")
        conn.rollback()


def test_an_event_a_member_records_without_an_actor_is_theirs(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        user_id, membership_id, claims = _member(cur, alpha, role="buyer")
        _act_with_claims(cur, claims)
        cur.execute(_RECORD, (alpha.tenant_id, None, None))
        event_id = cur.fetchone()[0]
        cur.execute("reset role")
        assert _actor_of(cur, event_id) == (membership_id, f"member-{user_id.hex[:8]}@example.test")
        conn.rollback()


def test_a_member_cannot_insert_an_audit_event_directly(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        act_as(cur, alpha)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
            cur.execute(
                "insert into audit_event (tenant_id, action, outcome) "
                "values (%s, 'test.direct', 'success')",
                (alpha.tenant_id,),
            )
        conn.rollback()


def test_a_worker_session_still_records_events_without_an_actor(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """A worker's session carries the tenant claim and no member (no `sub`)."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _act_with_claims(
            cur, json.dumps({"tenant_id": str(alpha.tenant_id), "role": "authenticated"})
        )
        cur.execute(_RECORD, (alpha.tenant_id, None, "accounting-sync@procurepilot.local"))
        event_id = cur.fetchone()[0]
        cur.execute("reset role")
        assert _actor_of(cur, event_id) == (None, "accounting-sync@procurepilot.local")
        conn.rollback()


# A tenant claim counts only while the caller is an active member of that workspace (PPS-278): a
# removed member's token, still valid until it expires, reads and writes nothing there. A worker
# session (no `sub`) keeps its tenant claim.
_WORKSPACE_ROWS = (
    "select (select count(*) from tenant where id = %(t)s)"
    " + (select count(*) from membership where tenant_id = %(t)s)"
    " + (select count(*) from supplier where tenant_id = %(t)s)"
    " + (select count(*) from workspace_product where tenant_id = %(t)s)"
    " + (select count(*) from audit_event where tenant_id = %(t)s)"
)


def _removed_member(cur: psycopg.Cursor, workspace: Workspace, *, role: str) -> str:
    _user, membership_id, claims = _member(cur, workspace, role=role)
    cur.execute("update membership set status = 'removed' where id = %s", (membership_id,))
    return claims


def test_a_removed_members_token_reads_nothing_in_the_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        claims = _removed_member(cur, alpha, role="owner")
        _act_with_claims(cur, claims)
        cur.execute(_WORKSPACE_ROWS, {"t": alpha.tenant_id})
        assert cur.fetchone()[0] == 0
        conn.rollback()


def test_a_removed_members_token_writes_nothing_in_the_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        claims = _removed_member(cur, alpha, role="owner")
        _act_with_claims(cur, claims)
        cur.execute("update supplier set name = 'renamed' where id = %s", (alpha.supplier_id,))
        assert cur.rowcount == 0
        cur.execute("delete from supplier where id = %s", (alpha.supplier_id,))
        assert cur.rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "insert into supplier (tenant_id,name) values (%s,'after removal co')",
                (alpha.tenant_id,),
            )
        conn.rollback()


def test_a_token_for_someone_who_never_joined_the_workspace_reads_nothing(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """A user with no membership there, whatever tenant claim their token carries."""
    conn, alpha, beta = workspaces
    with conn.cursor() as cur:
        _act_with_claims(
            cur,
            json.dumps(
                {
                    "sub": str(beta.user_id),
                    "tenant_id": str(alpha.tenant_id),
                    "role": "authenticated",
                    "member_role": "owner",
                }
            ),
        )
        cur.execute(_WORKSPACE_ROWS, {"t": alpha.tenant_id})
        assert cur.fetchone()[0] == 0
        conn.rollback()


def test_an_active_members_token_still_reads_the_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, _membership, claims = _member(cur, alpha, role="viewer")
        _act_with_claims(cur, claims)
        cur.execute("select name from supplier where id = %s", (alpha.supplier_id,))
        assert cur.fetchone() == ("alpha Supplier Co",)
        conn.rollback()


def test_a_worker_session_still_reads_and_writes_the_workspace(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Sync, ingestion, digest and export workers carry a tenant claim and no member."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _act_as_tenant_sync(cur, alpha.tenant_id)
        cur.execute("select current_tenant_id()")
        assert cur.fetchone()[0] == alpha.tenant_id
        cur.execute("select count(*) from supplier where id = %s", (alpha.supplier_id,))
        assert cur.fetchone()[0] == 1
        cur.execute(
            "insert into synced_vendor "
            "(tenant_id,connection_id,provider_vendor_id,display_name) "
            "values (%s,%s,'vendor-own','Own Vendor') returning tenant_id",
            (alpha.tenant_id, alpha.accounting_connection_id),
        )
        assert cur.fetchone()[0] == alpha.tenant_id
        conn.rollback()


def test_a_tenant_pinned_call_with_a_removed_members_claims_is_refused_in_any_role(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """assert_caller_tenant pins any session holding a tenant claim, not only client roles."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        claims = _removed_member(cur, alpha, role="owner")
        cur.execute("set local role ledger_app")
        cur.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="tenant-pinned"):
            cur.execute("select assert_caller_tenant(%s)", (alpha.tenant_id,))
        conn.rollback()


def _cost_centre_owned_by(cur: psycopg.Cursor, workspace: Workspace, membership_id: UUID) -> UUID:
    cost_centre_id = uuid4()
    cur.execute(
        "insert into cost_centre (id,tenant_id,name,code,budget_owner_membership_id) "
        "values (%s,%s,'Kitchen',%s,%s)",
        (cost_centre_id, workspace.tenant_id, f"CC-{cost_centre_id.hex[:6]}", membership_id),
    )
    return cost_centre_id


def _is_orphaned(cur: psycopg.Cursor, cost_centre_id: UUID) -> bool:
    cur.execute("reset role")
    cur.execute("select is_orphaned from cost_centre where id = %s", (cost_centre_id,))
    return cur.fetchone()[0]


def test_an_owner_removing_themselves_orphans_their_cost_centres(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Flagged in the removal's own statement: afterwards their token reaches nothing."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, co_owner, claims = _member(cur, alpha, role="owner")
        cost_centre_id = _cost_centre_owned_by(cur, alpha, co_owner)
        _act_with_claims(cur, claims)
        cur.execute("update membership set status = 'removed' where id = %s", (co_owner,))
        assert cur.rowcount == 1
        assert _is_orphaned(cur, cost_centre_id) is True
        conn.rollback()


def test_removing_a_member_orphans_only_their_cost_centres(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, buyer, _claims = _member(cur, alpha, role="buyer")
        theirs = _cost_centre_owned_by(cur, alpha, buyer)
        others = _cost_centre_owned_by(cur, alpha, alpha.membership_id)
        act_as(cur, alpha)
        cur.execute("update membership set status = 'removed' where id = %s", (buyer,))
        assert _is_orphaned(cur, theirs) is True
        assert _is_orphaned(cur, others) is False
        conn.rollback()


def test_retrying_a_removal_orphans_cost_centres_left_unflagged(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """A removal from before the trigger may have left them unflagged; a retry repairs it."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, buyer, _claims = _member(cur, alpha, role="buyer")
        cost_centre_id = _cost_centre_owned_by(cur, alpha, buyer)
        trigger = "membership_removal_orphans_cost_centres"
        cur.execute(f"alter table membership disable trigger {trigger}")
        cur.execute("update membership set status = 'removed' where id = %s", (buyer,))
        cur.execute(f"alter table membership enable trigger {trigger}")
        assert _is_orphaned(cur, cost_centre_id) is False
        act_as(cur, alpha)
        cur.execute("update membership set status = 'removed' where id = %s", (buyer,))
        assert _is_orphaned(cur, cost_centre_id) is True
        conn.rollback()


# A removed member's pending approvals go to the longest-standing active owner in the removal's own
# statement (PPS-281): after an owner removes themselves, their token reaches nothing, so a later
# step on it found nothing to re-route.
def _pending_step_for(
    cur: psycopg.Cursor,
    workspace: Workspace,
    assignee: UUID,
    *,
    request_status: str = "submitted",
    requester: UUID | None = None,
) -> UUID:
    request_id, step_id = uuid4(), uuid4()
    cur.execute(
        "insert into purchase_request "
        "(id,tenant_id,branch_id,requested_by_membership_id,required_by_date,status) "
        "values (%s,%s,%s,%s, current_date + interval '7 days', %s)",
        (
            request_id,
            workspace.tenant_id,
            workspace.branch_id,
            requester or workspace.membership_id,
            request_status,
        ),
    )
    cur.execute(
        "insert into approval_step "
        "(id,tenant_id,purchase_request_id,assigned_membership_id,source,status) "
        "values (%s,%s,%s,%s,'threshold_match','pending')",
        (step_id, workspace.tenant_id, request_id, assignee),
    )
    return step_id


def _step(cur: psycopg.Cursor, step_id: UUID) -> tuple[object, object, object]:
    cur.execute("reset role")
    cur.execute(
        "select assigned_membership_id, source::text, status::text from approval_step "
        "where id = %s",
        (step_id,),
    )
    return cur.fetchone()


def _escalations(cur: psycopg.Cursor, step_id: UUID) -> list[tuple[object, object]]:
    cur.execute("reset role")
    cur.execute(
        "select actor_membership_id, target ->> 'assigned_membership_id' from audit_event "
        "where action = 'requests.approval_step_escalated' "
        "and target ->> 'approval_step_id' = %s",
        (str(step_id),),
    )
    return cur.fetchall()


def test_an_owner_removing_themselves_hands_their_pending_approvals_to_an_owner(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, co_owner, claims = _member(cur, alpha, role="owner")
        step_id = _pending_step_for(cur, alpha, co_owner)
        _act_with_claims(cur, claims)
        cur.execute("update membership set status = 'removed' where id = %s", (co_owner,))
        assert _step(cur, step_id) == (alpha.membership_id, "owner_fallback", "pending")
        assert _escalations(cur, step_id) == [(co_owner, str(alpha.membership_id))]
        conn.rollback()


def test_a_removed_members_approvals_go_to_the_longest_standing_owner(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Not to whoever removed them, and not to an arbitrary owner."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        cur.execute(
            "update membership set created_at = now() - interval '1 year' where id = %s",
            (alpha.membership_id,),
        )
        _user, newer_owner, newer_claims = _member(cur, alpha, role="owner")
        _user, buyer, _claims = _member(cur, alpha, role="buyer")
        _user, requester, _claims = _member(cur, alpha, role="buyer")
        step_id = _pending_step_for(cur, alpha, buyer, requester=requester)
        _act_with_claims(cur, newer_claims)
        cur.execute("update membership set status = 'removed' where id = %s", (buyer,))
        assert _step(cur, step_id) == (alpha.membership_id, "owner_fallback", "pending")
        assert _escalations(cur, step_id) == [(newer_owner, str(alpha.membership_id))]
        conn.rollback()


def test_a_removal_leaves_closed_requests_and_other_members_approvals_alone(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, buyer, _claims = _member(cur, alpha, role="buyer")
        _user, other, _claims = _member(cur, alpha, role="buyer")
        withdrawn = _pending_step_for(cur, alpha, buyer, request_status="withdrawn")
        others = _pending_step_for(cur, alpha, other)
        act_as(cur, alpha)
        cur.execute("update membership set status = 'removed' where id = %s", (buyer,))
        assert _step(cur, withdrawn) == (buyer, "threshold_match", "pending")
        assert _step(cur, others) == (other, "threshold_match", "pending")
        assert _escalations(cur, withdrawn) == [] and _escalations(cur, others) == []
        conn.rollback()


def test_a_re_routed_approval_skips_the_requester_while_another_owner_remains(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """ADR-024: a request is not routed to the member who submitted it."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        cur.execute(
            "update membership set created_at = now() - interval '1 year' where id = %s",
            (alpha.membership_id,),
        )
        _user, newer_owner, _claims = _member(cur, alpha, role="owner")
        _user, buyer, _claims = _member(cur, alpha, role="buyer")
        step_id = _pending_step_for(cur, alpha, buyer)  # requested by alpha's (oldest) owner
        act_as(cur, alpha)
        cur.execute("update membership set status = 'removed' where id = %s", (buyer,))
        assert _step(cur, step_id) == (newer_owner, "owner_fallback", "pending")
        conn.rollback()


def test_a_re_routed_approval_goes_to_the_requester_when_they_are_the_only_owner(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _user, buyer, _claims = _member(cur, alpha, role="buyer")
        step_id = _pending_step_for(cur, alpha, buyer)  # alpha's owner is the only owner
        act_as(cur, alpha)
        cur.execute("update membership set status = 'removed' where id = %s", (buyer,))
        assert _step(cur, step_id) == (alpha.membership_id, "owner_fallback", "pending")
        conn.rollback()


# A workspace's audit events are recorded by the API, never directly through the Data API (PPS-279):
# several API paths read events back as receipts or state, so a member's token must not be able to
# write one. Database functions and triggers that record a fixed action still can.
def _through_the_data_api(cur: psycopg.Cursor, claims: str | None) -> None:
    """Become a PostgREST request: session user `authenticator`, then the token's role."""
    cur.execute(
        "do $$ begin create role authenticator noinherit login; "
        "exception when duplicate_object then null; end $$"
    )
    cur.execute("grant anon, authenticated to authenticator")
    cur.execute("set local session authorization authenticator")
    cur.execute("set local role " + ("authenticated" if claims else "anon"))
    cur.execute("select set_config('request.jwt.claims', %s, true)", (claims or "",))


@pytest.mark.parametrize("names_the_workspace", [True, False])
def test_a_workspace_event_cannot_be_recorded_through_the_data_api(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace], names_the_workspace: bool
) -> None:
    """Whether the call names the workspace or leaves it to the token's claim."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _through_the_data_api(cur, alpha.claims())
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="Data API"):
            cur.execute(
                "select record_audit_event('requests.group_approved', 'success'::audit_outcome, "
                "%s, %s, null, %s::jsonb, null)",
                (
                    alpha.tenant_id if names_the_workspace else None,
                    alpha.membership_id,
                    '{"idempotency_key": "k"}',
                ),
            )
        conn.rollback()


def test_an_event_naming_no_workspace_is_still_recorded_through_the_data_api(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """Pre-sign-in events (a failed sign-in) come through the anon key."""
    conn, _alpha, _beta = workspaces
    with conn.cursor() as cur:
        _through_the_data_api(cur, None)
        cur.execute(
            "select record_audit_event('auth.sign_in_failed', 'refused'::audit_outcome, "
            "null, null, 'someone@example.test', null, null)"
        )
        assert cur.fetchone()[0] is not None
        conn.rollback()


def test_a_workspace_setting_changed_through_the_data_api_is_still_audited(
    workspaces: tuple[psycopg.Connection, Workspace, Workspace],
) -> None:
    """The settings functions record a fixed action themselves; that call is allowed."""
    conn, alpha, _beta = workspaces
    with conn.cursor() as cur:
        _through_the_data_api(cur, alpha.claims())
        cur.execute("select set_tenant_default_locale('ar')")
        cur.execute("reset role")
        cur.execute("reset session authorization")
        cur.execute(
            "select count(*) from audit_event where tenant_id = %s "
            "and action = 'tenant.default_locale_changed'",
            (alpha.tenant_id,),
        )
        assert cur.fetchone()[0] == 1
        conn.rollback()
