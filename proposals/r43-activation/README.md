# R4.3 — production activation (review-only first)

This isolated Terraform proposal creates one new worker, one role, one log group, one invocation config and three inline policies. It reuses the current account, tables, manager and Vision roles. It does not change existing Lambda configuration, state, schedules, root access or HubSpot. No send credential or write access to the legacy execution ledger is granted. No apply workflow exists. **Never commit private state, tfvars, plan, package or customer records.** No deployment has been performed.

1. Merge only the reviewed R4.3 code PR and verify the post-merge code-only release.
2. In authenticated FRIDAY, import the prior private migration JSON; preview counts (12 companies, 17 contacts, 6 activities, 0 deals if empty), confirm, refresh. Select Check Daredevil runtime to obtain the exact private operator principal. Never publish it.
3. Using a trusted non-root operator in Mumbai and a private local checkout of the reviewed commit, run:
   ```sh
   python bootstrap/r43_activation.py preflight --owner "$OWNER" --probe-mailbox
   python bootstrap/r43_activation.py package --out "$PRIVATE/daredevil.zip"
   ```
   Require matching account, CRM counts, no worker/role name collision and exact read-only Gmail mailbox. If custom KMS encryption is in use, review narrowly scoped decrypt permission before any apply. Never upload credential contents.
4. Copy this isolated module into a private working directory outside the repository. Use private state storage and backups, not public GitHub. Set TF_VAR_owner_principal and TF_VAR_package_path privately. Initialize, validate and save a real plan:
   ```sh
   terraform init
   terraform validate
   terraform plan -out="$PRIVATE/r43.tfplan"
   sha256sum "$PRIVATE/r43.tfplan"
   ```
   Review privately: exactly seven creates; no deletes or updates to existing resources, no existing inline policy collision, no send credential access. If actual plan differs, stop. Approve the exact plan separately before any apply; do not use auto-approve. Import or reconcile any existing worker resources instead of blindly creating replacements.
5. After review-only worker provisioning, run the operator-only configuration preview and confirm the exact digest. This preserves existing variables and uses Lambda revision checks. It never activates sending.
   ```sh
   python bootstrap/r43_activation.py link-preview --owner "$OWNER"
   python bootstrap/r43_activation.py link-confirm --owner "$OWNER" --digest REVIEWED_DIGEST
   ```
   This sets Nick Fury DAREDEVIL_FUNCTION and Vision NATIVE_CRM_MODE/NATIVE_CRM_OWNER. A partial result must be reconciled before proceeding. These changes must be reconciled into the original Terraform state; the isolated module intentionally does not manage existing Lambda configurations. Do not run unrelated Terraform apply. The code-only release gate will not deploy or update the new worker; package and update it separately until a reviewed release mapping is added.
6. First invoke the read-only `native_sales_preview` action with today's IST date (private AWS CLI or console), then verify real worker invocation in a current allowed slot, private CRM counts, Gmail metadata reconciliation and native Vision preview. Existing worker send flag stays false. The live test must not send any email. Report observed vs unavailable vs held, never substitute zeros.
7. Only after review-only acceptance, propose separate functional send activation (explicit owner approval, exact Gmail send credential and narrowly bounded legacy execution ledger access). Existing review-only approvals are not sufficient. Threaded follow-up submission is still not implemented. No automatic sending from this proposal.

The preflight cannot certify effective IAM permissions, mailbox deliverability, or actual expenditure. A public GitHub Actions log is not a suitable destination for private state, provider metadata or customer details.

The bounded mailbox request wrapper stops new metadata requests after 180 seconds. A partial mailbox window holds further mail preparation/execution. A Lambda hard timeout may still leave a slot RUNNING; never reset it without reconciliation. Review-only mode is the only supported deployment plan here.
