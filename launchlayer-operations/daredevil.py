"""R4 operator bridge: FRIDAY review -> exact gated Gmail execution.
No autonomous send, schedule, new role, CRM write or consent inference.
Run only with authorized existing AWS credentials; private input/output.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
import gmail_eligibility as e
import gmail_outbound as o
import native_crm
import sales_signature as sig

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"friday-next"))
import chat as friday

CALENDLY_PARAMETER = "/launchlayer/calendly/read-token"
CALENDLY_API = "https://api.calendly.com/"
# Cloudflare in front of api.calendly.com answers urllib's default agent with 403 (error 1010).
CALENDLY_USER_AGENT = "LaunchLayer-FRIDAY/1.0 (+https://shreyo-ghosh.github.io/launchlayer-sales-engine/)"
UNSUB_LINE = "If this is not relevant, reply unsubscribe or let me know and I won't follow up."

def validate_owner(owner):
    if not isinstance(owner,str) or not re.fullmatch(r"user#[A-Za-z0-9_-]{1,128}",owner):
        raise ValueError("exact authenticated FRIDAY principal required")

def make_draft(source,email,subject,body):
    email=e.address(email)
    if not isinstance(body,str) or not body.strip():
        raise ValueError("reviewed copy required")
    if "please let me know and I won’t follow up" not in body and "please let me know and I won't follow up" not in body:
        body=body.strip()+"\n\nIf this is not relevant, please let me know and I won't follow up."
    return friday.sales_payload({"source":source,"channel":"EMAIL_DRAFT","recipient":email,
                                 "subject":subject,"body":sig.append(body)})

def stage(table,owner,source,email,subject,body,clock=e.now):
    validate_owner(owner)
    p=make_draft(source,email,subject,body)
    items,rev=friday.sales_read(table,owner,clock())
    if any(x["id"]==friday.fingerprint(p) for x in items):
        return {"status":"ALREADY_STAGED","id":friday.fingerprint(p)}
    result=friday.sales_action(table,owner,{"action":"sales_create","revision":rev,"payload":p},clock())
    if result["statusCode"]!=200:
        return {"status":"HELD","reason":"FRIDAY queue rejected draft"}
    return {"status":"AWAITING_OWNER","id":friday.fingerprint(p)}

def approved_review(table,owner,ident,clock=e.now):
    validate_owner(owner)
    if not isinstance(ident,str) or not e.HEX.fullmatch(ident):
        raise ValueError("exact review ID required")
    row=table.get_item(Key={"pk":owner+"#sales-review-v1"},ConsistentRead=True).get("Item")
    if not row or int(row["expires"])<=int(clock().timestamp()):
        raise PermissionError("review missing or expired")
    items=json.loads(row["data"])
    matches=[x for x in items if x.get("id")==ident]
    if len(matches)!=1:raise PermissionError("exact review not found")
    item=matches[0]
    p=friday.sales_payload(item["payload"])
    if (p["channel"]!="EMAIL_DRAFT" or item.get("status")!="APPROVED_PENDING_ELIGIBILITY"
        or item.get("stop") or item.get("decided_by")!=o.MAILBOX
        or not e.fresh(item.get("decided_at"),e.MAX_APPROVAL_AGE,clock)
        or item.get("send_authorized_by")!=o.MAILBOX or item.get("send_authorized_hash")!=ident
        or not e.fresh(item.get("send_authorized_at"),e.MAX_APPROVAL_AGE,clock)
        or friday.fingerprint(p)!=ident or friday.sales_suppressed(table,owner,p)):
        raise PermissionError("fresh exact review and separate send authorization required")
    sig.render(p["body"])
    return row,item,p

def materialize(ledger,table,owner,ident,crm,clock=e.now):
    review,item,p=approved_review(table,owner,ident,clock)
    email=e.address(p["recipient"]);domain=email.rsplit("@",1)[1]
    resolved=crm.reconcile(email,domain)
    contact=resolved["contact_id"]
    if not contact:raise PermissionError("existing exact CRM contact required")
    consent=ledger.get_item(Key={"pk":e.CONSENT+e.hash_text(email)},ConsistentRead=True).get("Item")
    if (not consent or consent.get("state")!="EXPLICIT_EMAIL_PERMISSION"
        or consent.get("verified_by")!=o.MAILBOX or consent.get("email")!=email
        or consent.get("contact_id")!=contact or consent.get("subscription_id")!=crm.sub
        or not e.fresh(consent.get("verified_at"),e.MAX_CONSENT_AGE,clock)
        or not e.HEX.fullmatch(str(consent.get("evidence_sha256","")))):
        raise PermissionError("verified permission evidence required")
    payload={"sender":o.MAILBOX,"recipient":email,"domain":domain,"subject":p["subject"],
             "body":p["body"],"body_html":sig.render(p["body"]),"signature_version":sig.VERSION,
             "followup_of":None,"contact_id":contact,"subscription_id":crm.sub,
             "consent_sha256":consent["evidence_sha256"],"friday_review":ident}
    key=e.APPROVAL+ident
    row={"pk":key,"status":"APPROVED","rev":1,"data":json.dumps(payload,ensure_ascii=False),
         "fingerprint":o.fingerprint(payload),"approved_by":o.MAILBOX,"approved_at":item["decided_at"]}
    old=ledger.get_item(Key={"pk":key},ConsistentRead=True).get("Item")
    if old:
        if old.get("fingerprint")!=row["fingerprint"] or old.get("data")!=row["data"]:
            raise PermissionError("existing execution record differs")
        return old
    ledger.meta.client.transact_write_items(TransactItems=[
        {"ConditionCheck":{"TableName":table.name,"Key":{"pk":review["pk"]},
          "ConditionExpression":"rev=:r AND #d=:d","ExpressionAttributeNames":{"#d":"data"},
          "ExpressionAttributeValues":{":r":review["rev"],":d":review["data"]}}},
        {"Put":{"TableName":ledger.name,"Item":row,"ConditionExpression":"attribute_not_exists(pk)"}}])
    return row

def execute(ledger,table,ssm,owner,ident,*,enabled=False,request=o.request_json):
    if enabled is not True:raise PermissionError("explicit execution required")
    approved_review(table,owner,ident)
    crm=native_crm.CRM(table,owner)
    row=materialize(ledger,table,owner,ident,crm)
    if row["status"]!="APPROVED":
        return {"status":"ALREADY_RECORDED","execution_state":row["status"]}
    result=e.execute_approved(ledger,ssm,row["pk"],row["fingerprint"],enabled=True,
                              request=request,friday_table=table,owner_key=owner,crm=crm,review_guard=lambda:approved_review(table,owner,ident)[0])
    if result.get("status")=="SENT":
        try:
            saved=e.ApprovalStore(ledger).get(row["pk"]);p=saved["payload"]
            crm.record_confirmed({"email":p["recipient"],"provider_id":saved["provider_id"],"thread_id":saved["thread_id"],"direction":"OUTBOUND","at":saved["completed_at"],"subject":p["subject"]})
            result["native_crm"]="RECORDED"
        except Exception:result["native_crm"]="RECONCILIATION_REQUIRED"
    return result

def observe(ledger,table,owner,ident,mailbox,clock=e.now):
    """Provider-confirmed sent status and read-only reply review; never sends followups."""
    validate_owner(owner)
    if not e.HEX.fullmatch(ident):raise ValueError("exact review ID required")
    row=e.ApprovalStore(ledger).get(e.APPROVAL+ident)
    if row["payload"].get("friday_review")!=ident:raise PermissionError("review mismatch")
    # Restrict to the explicitly selected owner's ledger; no arbitrary identity reuse.
    items,_=friday.sales_read(table,owner,clock())
    if not any(x.get("id")==ident for x in items):raise PermissionError("owner review unavailable")
    if row["status"]!="SENT":return {"state":row["status"],"followup_allowed":False}
    p=row["payload"];inbound=mailbox.inbound_review(p["recipient"])
    completed=__import__("datetime").datetime.fromisoformat(row["completed_at"])
    due=(completed+timedelta(days=7)).date().isoformat()
    return {"state":"SENT","provider_id":row["provider_id"],"thread_id":row.get("thread_id"),
            "crm_activity_proposal":{"contact_id":p["contact_id"],"direction":"OUTBOUND",
                                      "provider_id":row["provider_id"],"subject":p["subject"],
                                      "observed_at":row["completed_at"],"write_authorized":False},
            "reply_review":inbound,"review_due":due,
            "followup_draft_review_due":clock().date().isoformat()>=due and inbound["state"]=="NO_MATCH_OBSERVED",
            "followup_allowed":False}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation",choices=("stage","execute","observe"))
    parser.add_argument("--owner",required=True,help="Existing verified FRIDAY principal; private.")
    parser.add_argument("--input",type=Path)
    parser.add_argument("--id")
    parser.add_argument("--confirm-exact-approved-send",action="store_true")
    args=parser.parse_args()
    import boto3
    session=boto3.Session(region_name="ap-south-1")
    identity=session.client("sts").get_caller_identity()
    if identity["Account"]!="197517025619" or identity["Arn"].endswith(":root"):
        raise SystemExit("Expected non-root account operator")
    db=session.resource("dynamodb");table=db.Table("launchlayer-friday-next");ledger=db.Table("launchlayer-sales-dev-ledger")
    ssm=session.client("ssm")
    try:
        if args.operation=="stage":
            if not args.input or args.input.stat().st_size>16000:raise ValueError("private input required")
            p=json.loads(args.input.read_text())
            if set(p)!={"source","email","subject","body"}:raise ValueError("exact input fields")
            result=stage(table,args.owner,**p)
        elif args.operation=="execute":
            result=execute(ledger,table,ssm,args.owner,args.id,enabled=args.confirm_exact_approved_send)
        else:
            result=observe(ledger,table,args.owner,args.id,e.ReadMailbox(e.secure_json(ssm,e.READ_PARAMETER)))
        print(json.dumps(result,ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"status":"HELD","reason":type(exc).__name__}))
        raise SystemExit(1) from None


def _autonomy_env_on(flag_name=None):
    if os.environ.get("AUTONOMY_ENABLED") != "true" or os.environ.get("NATIVE_SEND_ENABLED") != "true":
        return False
    return True if flag_name is None else os.environ.get(flag_name) == "true"


def _recipient_suppressed(table, ledger, owner, email, crm_data=None, source=""):
    email = e.address(email)
    dom = email.rsplit("@", 1)[1]
    if friday.sales_suppressed(table, owner, {"source": str(source or ""), "recipient": email}):
        return True
    if ledger.get_item(Key={"pk": e.SUPPRESS + e.hash_text(email)}, ConsistentRead=True).get("Item"):
        return True
    if ledger.get_item(Key={"pk": e.SUPPRESS + e.hash_text(dom)}, ConsistentRead=True).get("Item"):
        return True
    if crm_data is not None:
        c = crm_data.get("contacts", {}).get(native_crm.ident("contact", email))
        if c and c.get("permission") == "SUPPRESSED":
            return True
    return False


def _send_autonomous_message(ledger, table, ssm, owner, *, lane, recipient, subject, body,
                             idempotency_key, daily_cap, clock=e.now, thread_id=None,
                             followup_of=None, in_reply_to=None, transport=None,
                             crm=None, crm_data=None, require_unclaimed_recipient=False):
    now = clock()
    email = e.address(recipient)
    target_hash = e.hash_text(email)
    if _recipient_suppressed(table, ledger, owner, email, crm_data=crm_data):
        friday.autonomy_log_append(table, owner, now, idempotency_key=idempotency_key, lane=lane,
                                   channel="Gmail", action="blocked_suppressed", target_hash=target_hash,
                                   status="BLOCKED", detail="Recipient or domain suppressed")
        return {"status": "BLOCKED", "reason": "SUPPRESSED"}
    if require_unclaimed_recipient and ledger.get_item(Key={"pk": e.RECIPIENT + target_hash}, ConsistentRead=True).get("Item"):
        friday.autonomy_log_append(table, owner, now, idempotency_key=idempotency_key, lane=lane,
                                   channel="Gmail", action="blocked_already_claimed", target_hash=target_hash,
                                   status="BLOCKED", detail="First-contact recipient already claimed")
        return {"status": "BLOCKED", "reason": "ALREADY_CLAIMED"}
    if not friday.autonomy_claim_idempotency(table, owner, idempotency_key, now, {"lane": lane, "target_hash": target_hash}):
        return {"status": "DUPLICATE_SKIPPED"}
    if not o.reserve_daily(ledger, now, limit=daily_cap):
        friday.autonomy_complete_idempotency(table, owner, idempotency_key, "SKIPPED", now, "daily cap reached")
        friday.autonomy_log_append(table, owner, now, idempotency_key=idempotency_key, lane=lane,
                                   channel="Gmail", action="blocked_daily_cap", target_hash=target_hash,
                                   status="BLOCKED", detail=f"Daily send cap {daily_cap} reached")
        return {"status": "DAILY_CAP_REACHED"}

    clean_body = body.strip()
    if "won't follow up" not in clean_body.lower() and "unsubscribe" not in clean_body.lower():
        clean_body = clean_body + "\n\n" + UNSUB_LINE
    if sig.TEXT not in clean_body:
        clean_body = sig.append(clean_body)
    payload = {
        "sender": o.MAILBOX,
        "recipient": email,
        "domain": email.rsplit("@", 1)[1],
        "subject": subject.strip()[:200],
        "body": clean_body,
        "body_html": sig.render(clean_body),
        "signature_version": sig.VERSION,
        "followup_of": followup_of,
        "thread_id": thread_id,
        "in_reply_to": in_reply_to,
        "list_unsubscribe": True,
    }
    row = {"pk": owner + "#autonomy-msg#" + idempotency_key, "payload": payload}
    try:
        raw = o.build_message(row, allow_followup=bool(followup_of))
        if transport is None:
            transport = o.load_transport(ssm)
        else:
            transport.identity()
        if require_unclaimed_recipient:
            ledger.put_item(
                Item={"pk": e.RECIPIENT + target_hash, "approval_key": row["pk"],
                      "claim_id": idempotency_key, "reserved_at": now.isoformat()},
                ConditionExpression="attribute_not_exists(pk)",
            )
        resp = transport.send(raw, thread_id=thread_id) if thread_id else transport.send(raw)
        if not isinstance(resp, dict) or not isinstance(resp.get("id"), str) or not resp["id"]:
            raise ValueError("provider message ID missing")
        friday.autonomy_complete_idempotency(table, owner, idempotency_key, "EXECUTED", now, f"provider_id={resp['id']}")
        friday.autonomy_log_append(table, owner, now, idempotency_key=idempotency_key, lane=lane,
                                   channel="Gmail", action="email_sent", target_hash=target_hash,
                                   status="EXECUTED", detail=f"Sent {lane} message", cost_millipaise=36)
        if crm is not None and crm_data is not None and native_crm.ident("contact", email) in crm_data.get("contacts", {}):
            try:
                crm.record_confirmed({
                    "email": email,
                    "provider_id": resp["id"],
                    "thread_id": resp.get("threadId") or thread_id or resp["id"],
                    "direction": "OUTBOUND",
                    "at": now.isoformat(),
                    "subject": payload["subject"],
                })
            except Exception:
                pass
        return {"status": "SENT", "provider_id": resp["id"], "thread_id": resp.get("threadId"), "transport": transport}
    except Exception as exc:
        try:
            friday.autonomy_complete_idempotency(table, owner, idempotency_key, "UNCERTAIN", now, type(exc).__name__)
        except Exception:
            pass
        quota_hit = o.is_quota_error(exc)
        friday.autonomy_log_append(table, owner, now, idempotency_key=idempotency_key, lane=lane,
                                   channel="Gmail", action="email_uncertain", target_hash=target_hash,
                                   status="UNCERTAIN", detail=f"{type(exc).__name__} quota={quota_hit}")
        return {"status": "RECONCILIATION_REQUIRED", "quota_exceeded": quota_hit, "transport": transport}


def execute_warm_lanes(ledger, table, ssm, owner, crm, *, clock=e.now, transport=None, request=o.request_json):
    """Auto-send ONLY for warm engaged threads and explicitly consented contacts."""
    validate_owner(owner)
    now = clock()
    cfg, _ = friday.autonomy_load_config(table, owner)
    if not _autonomy_env_on("AUTO_EMAIL_WARM_ENABLED") or not cfg["global_enabled"] or cfg["kill_switch"] or not cfg["email"]["warm_enabled"]:
        return {"state": "DISABLED", "sent": 0, "uncertain": 0, "blocked": 0}
    data, rev = crm.read()
    if not rev:
        return {"state": "NOT_MIGRATED", "sent": 0, "uncertain": 0, "blocked": 0}
    cap = o.warmup_daily_cap(cfg["email"], now)
    per_tick = min(10, max(1, int(cfg["email"].get("per_tick_cap", 5))))
    candidates = crm.engaged_thread_candidates(
        min_followup_days=int(cfg["email"].get("min_followup_days", 3)),
        max_auto_followups=int(cfg["email"].get("max_auto_followups", 2)),
    )
    sent = 0
    uncertain = 0
    blocked = 0
    active_transport = transport
    for item in candidates[:per_tick]:
        email = item["email"]
        cid = item["contact_id"]
        if item["kind"] == "WARM_REPLY":
            subj = item["subject"] if item["subject"].lower().startswith("re:") else "Re: " + item["subject"]
            body = (
                "Thanks for getting back to us. LaunchLayer can review your AWS/DevOps setup "
                "and send over a scoped cost & architecture plan. If you'd like to lock a 30-minute slot, "
                "you can pick a time directly on our calendar below."
            )
            idemp = friday.fingerprint({"lane": "warm_reply", "email": email, "last_pid": item["last_provider_id"]})
        else:
            subj = item["subject"] if item["subject"].lower().startswith("re:") else "Re: " + item["subject"]
            body = (
                "Following up briefly on our earlier thread regarding LaunchLayer's Cloud, FinOps, "
                "and DevOps engineering support. Happy to share a short scope if this is still active."
            )
            idemp = friday.fingerprint({"lane": "warm_followup", "email": email, "last_pid": item["last_provider_id"],
                                        "day": now.astimezone(o.IST).date().isoformat()})
        res = _send_autonomous_message(
            ledger, table, ssm, owner,
            lane="email", recipient=email, subject=subj, body=body,
            idempotency_key=idemp, daily_cap=cap, clock=clock,
            thread_id=item["thread_id"], followup_of=item["last_provider_id"],
            transport=active_transport, crm=crm, crm_data=data,
        )
        if res.get("transport") is not None:
            active_transport = res["transport"]
        if res["status"] == "SENT":
            sent += 1
        elif res["status"] == "RECONCILIATION_REQUIRED":
            uncertain += 1
            if res.get("quota_exceeded"):
                break
        elif res["status"] in ("BLOCKED", "DAILY_CAP_REACHED"):
            blocked += 1
            if res["status"] == "DAILY_CAP_REACHED":
                break
    # Second warm lane: contacts with verified EXPLICIT_EMAIL_PERMISSION and no prior outbound.
    remaining = max(0, per_tick - sent - uncertain)
    for cid, c in sorted(data.get("contacts", {}).items()):
        if remaining <= 0:
            break
        email = c.get("email")
        if not email or c.get("permission") != "EXPLICIT_EMAIL_PERMISSION":
            continue
        if any(a.get("contact_id") == cid for a in data.get("activities", {}).values()):
            continue
        try:
            if not crm.eligible(email, cid, crm.sub):
                continue
            consent = ledger.get_item(Key={"pk": e.CONSENT + e.hash_text(email)}, ConsistentRead=True).get("Item") or {}
            if (consent.get("state") != "EXPLICIT_EMAIL_PERMISSION" or consent.get("verified_by") != o.MAILBOX
                    or consent.get("email") != email or consent.get("contact_id") != cid
                    or consent.get("evidence_sha256") != c.get("evidence_sha256")
                    or not e.fresh(consent.get("verified_at"), e.MAX_CONSENT_AGE, lambda: now)):
                continue
        except Exception:
            continue
        company = data.get("companies", {}).get(c.get("company_id"), {})
        comp_name = " ".join(str(company.get("name", "your team")).split())[:80]
        subj = "LaunchLayer · Cloud & FinOps delivery support"
        body = (
            f"Hello,\n\nFollowing your explicit opt-in, I'm reaching out from LaunchLayer regarding "
            f"specialist Cloud, Terraform, and FinOps support for {comp_name}. "
            "Would a short 30-minute scope review be useful this week?"
        )
        idemp = friday.fingerprint({"lane": "explicit_permission", "email": email, "consent": consent.get("evidence_sha256")})
        res = _send_autonomous_message(
            ledger, table, ssm, owner,
            lane="email", recipient=email, subject=subj, body=body,
            idempotency_key=idemp, daily_cap=cap, clock=clock,
            transport=active_transport, crm=crm, crm_data=data,
            require_unclaimed_recipient=True,
        )
        if res.get("transport") is not None:
            active_transport = res["transport"]
        if res["status"] == "SENT":
            sent += 1
            remaining -= 1
        elif res["status"] == "RECONCILIATION_REQUIRED":
            uncertain += 1
            if res.get("quota_exceeded"):
                break
        elif res["status"] in ("BLOCKED", "DAILY_CAP_REACHED"):
            blocked += 1
            if res["status"] == "DAILY_CAP_REACHED":
                break
    return {"state": "EXECUTED", "sent": sent, "uncertain": uncertain, "blocked": blocked}


def stage_cold_batch(table, ledger, crm, owner, drafts, *, clock=e.now):
    """Group cold first-contact drafts into a single daily one-tap owner batch."""
    validate_owner(owner)
    now = clock()
    data, rev = friday.autonomy_batch_load(table, owner)
    crm_data, _ = crm.read()
    staged_items = []
    seen_emails = set()
    for raw in drafts[:20]:
        try:
            email = e.address(raw["recipient"])
            if email in seen_emails:
                continue
            if _recipient_suppressed(table, ledger, owner, email, crm_data=crm_data):
                continue
            if ledger.get_item(Key={"pk": e.RECIPIENT + e.hash_text(email)}, ConsistentRead=True).get("Item"):
                continue
            body = str(raw["body"]).strip()
            if "won't follow up" not in body.lower() and "unsubscribe" not in body.lower():
                body = body + "\n\n" + UNSUB_LINE
            if sig.TEXT not in body:
                body = sig.append(body)
            item_payload = {
                "source": str(raw.get("source", "cold_batch"))[:200],
                "recipient": email,
                "subject": str(raw["subject"]).strip()[:200],
                "body": body,
            }
            staged_items.append({
                "id": friday.fingerprint(item_payload),
                "payload": item_payload,
                "status": "PENDING_APPROVAL",
            })
            seen_emails.add(email)
        except Exception:
            continue
    if not staged_items:
        return {"state": "EMPTY", "staged": 0}
    day = now.astimezone(o.IST).date().isoformat()
    batch_digest = friday.fingerprint({"day": day, "items": staged_items})
    if any(b.get("batch_digest") == batch_digest for b in data["batches"]):
        return {"state": "ALREADY_STAGED", "staged": 0, "batch_digest": batch_digest}
    batch_id = f"batch-{day}-{batch_digest[:10]}"
    data["batches"].append({
        "batch_id": batch_id,
        "day": day,
        "status": "PENDING_APPROVAL",
        "batch_digest": batch_digest,
        "item_count": len(staged_items),
        "items": staged_items,
        "created_at": now.astimezone(o.IST).isoformat(),
    })
    friday.autonomy_batch_save(table, owner, data, rev, now)
    return {"state": "PENDING_APPROVAL", "batch_id": batch_id, "batch_digest": batch_digest, "staged": len(staged_items)}


def execute_approved_cold_batch(ledger, table, ssm, owner, crm, *, clock=e.now, transport=None):
    """Send cold first-contact items ONLY after owner one-tap batch approval."""
    validate_owner(owner)
    now = clock()
    cfg, _ = friday.autonomy_load_config(table, owner)
    if not _autonomy_env_on("AUTO_EMAIL_COLD_BATCH_ENABLED") or not cfg["global_enabled"] or cfg["kill_switch"] or not cfg["email"]["cold_batch_enabled"]:
        return {"state": "DISABLED", "sent": 0, "uncertain": 0, "blocked": 0}
    bdata, brev = friday.autonomy_batch_load(table, owner)
    crm_data, _ = crm.read()
    cap = o.warmup_daily_cap(cfg["email"], now)
    sent = 0
    uncertain = 0
    blocked = 0
    active_transport = transport
    changed = False
    for batch in bdata["batches"]:
        if batch.get("status") != "BATCH_APPROVED" or batch.get("approved_by") != o.MAILBOX:
            continue
        try:
            if datetime.fromisoformat(batch["expires_at"]) <= now:
                batch["status"] = "EXPIRED"
                changed = True
                continue
        except Exception:
            continue
        for item in batch.get("items", []):
            if item.get("status") != "BATCH_APPROVED":
                continue
            p = item["payload"]
            if friday.fingerprint(p) != item["id"]:
                item["status"] = "REJECTED_TAMPERED"
                changed = True
                blocked += 1
                continue
            idemp = friday.fingerprint({"lane": "cold_batch", "batch_id": batch["batch_id"], "item_id": item["id"]})
            res = _send_autonomous_message(
                ledger, table, ssm, owner,
                lane="email", recipient=p["recipient"], subject=p["subject"], body=p["body"],
                idempotency_key=idemp, daily_cap=cap, clock=clock,
                transport=active_transport, crm=crm, crm_data=crm_data,
                require_unclaimed_recipient=True,
            )
            if res.get("transport") is not None:
                active_transport = res["transport"]
            if res["status"] == "SENT":
                item["status"] = "SENT"
                item["provider_id"] = res["provider_id"]
                sent += 1
                changed = True
            elif res["status"] == "RECONCILIATION_REQUIRED":
                item["status"] = "UNCERTAIN"
                uncertain += 1
                changed = True
                if res.get("quota_exceeded"):
                    break
            elif res["status"] in ("BLOCKED", "DAILY_CAP_REACHED", "DUPLICATE_SKIPPED"):
                if res["status"] == "BLOCKED":
                    item["status"] = "BLOCKED"
                    changed = True
                blocked += 1
                if res["status"] == "DAILY_CAP_REACHED":
                    break
        if all(it.get("status") not in ("BATCH_APPROVED",) for it in batch.get("items", [])):
            batch["status"] = "COMPLETED"
            changed = True
    if changed:
        friday.autonomy_batch_save(table, owner, bdata, brev, now)
    return {"state": "EXECUTED", "sent": sent, "uncertain": uncertain, "blocked": blocked}


def calendly_token(ssm):
    """Raw personal access token (shared with Vision and analytics) or legacy JSON {"access_token": ...}."""
    item = ssm.get_parameter(Name=CALENDLY_PARAMETER, WithDecryption=True)["Parameter"]
    if item["Type"] != "SecureString":
        raise PermissionError("SecureString required")
    value = item["Value"].strip()
    if value.startswith("{"):
        value = json.loads(value).get("access_token")
    if not isinstance(value, str) or not value.strip() or any(c.isspace() for c in value.strip()):
        raise ValueError("credential shape")
    return value.strip()

def process_booking_confirmations(ledger, table, ssm, owner, crm, *, clock=e.now, transport=None, request=o.request_json):
    """Auto-send Calendly booking confirmations and 24h reminders (default OFF)."""
    validate_owner(owner)
    now = clock()
    cfg, _ = friday.autonomy_load_config(table, owner)
    if not _autonomy_env_on("AUTO_BOOKING_ENABLED") or not cfg["global_enabled"] or cfg["kill_switch"] or not cfg["email"]["booking_confirmations_enabled"]:
        return {"state": "DISABLED", "sent": 0, "uncertain": 0}
    try:
        access_token = calendly_token(ssm)
    except Exception:
        return {"state": "MISSING_CREDENTIALS", "sent": 0, "uncertain": 0}
    headers = {"Authorization": "Bearer " + access_token, "Accept": "application/json", "User-Agent": CALENDLY_USER_AGENT}
    try:
        me = request(CALENDLY_API + "users/me", headers)["resource"]
        events = request(
            CALENDLY_API + "scheduled_events?" + urlencode({
                "user": me["uri"], "status": "active",
                "min_start_time": now.isoformat(), "count": "20",
            }),
            headers,
        ).get("collection", [])
    except Exception:
        return {"state": "UNAVAILABLE", "sent": 0, "uncertain": 0}

    crm_data, _ = crm.read()
    cap = o.warmup_daily_cap(cfg["email"], now)
    sent = 0
    uncertain = 0
    active_transport = transport
    for ev in events:
        ev_uri = str(ev.get("uri", ""))
        ev_id = ev_uri.rstrip("/").rsplit("/", 1)[-1]
        start_raw = ev.get("start_time")
        if not ev_id or not start_raw:
            continue
        try:
            start_dt = datetime.fromisoformat(start_raw)
            invitees = request(CALENDLY_API + f"scheduled_events/{ev_id}/invitees?count=10", headers).get("collection", [])
        except Exception:
            continue
        for inv in invitees:
            if inv.get("status") != "active" or not inv.get("email"):
                continue
            try:
                inv_email = e.address(inv["email"].strip().lower())
            except Exception:
                continue
            created_raw = inv.get("created_at")
            is_new = e.fresh(created_raw, timedelta(hours=6), lambda: now)
            until_start = start_dt - now
            is_reminder = timedelta(0) < until_start <= timedelta(hours=24)
            kind = "BOOKING_CONFIRM" if is_new else ("BOOKING_REMINDER_24H" if is_reminder else None)
            if not kind:
                continue
            idemp = friday.fingerprint({"lane": kind, "invitee": inv.get("uri") or inv_email, "start": start_raw})
            subj = "Confirmed: LaunchLayer 30-min Cloud & FinOps consultation" if kind == "BOOKING_CONFIRM" else "Reminder: LaunchLayer consultation in under 24 hours"
            name = " ".join(str(inv.get("name", "")).split())[:80] or "there"
            body = (
                f"Hi {name},\n\n"
                + ("Your LaunchLayer consultation is confirmed for " if kind == "BOOKING_CONFIRM" else "Quick reminder that our LaunchLayer consultation starts soon at ")
                + start_dt.astimezone(o.IST).strftime("%d %b %Y %H:%M IST")
                + ". Feel free to reply with your AWS/DevOps goals or questions beforehand."
            )
            res = _send_autonomous_message(
                ledger, table, ssm, owner,
                lane="booking", recipient=inv_email, subject=subj, body=body,
                idempotency_key=idemp, daily_cap=cap, clock=clock,
                transport=active_transport, crm=crm, crm_data=crm_data,
            )
            if res.get("transport") is not None:
                active_transport = res["transport"]
            if res["status"] == "SENT":
                sent += 1
            elif res["status"] == "RECONCILIATION_REQUIRED":
                uncertain += 1
                if res.get("quota_exceeded"):
                    return {"state": "QUOTA_STOPPED", "sent": sent, "uncertain": uncertain}
    return {"state": "EXECUTED", "sent": sent, "uncertain": uncertain}

if __name__=="__main__":main()
