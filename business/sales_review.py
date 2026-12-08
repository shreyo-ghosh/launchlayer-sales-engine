"""Offline review diagnostics only. Never grants send authorization."""
from contracts import aware, evidence_hash
from datetime import timedelta

def review_precheck(record, now):
    reasons=[]
    t=aware(now)
    if record.get("permission")!="EXPLICIT_EMAIL_PERMISSION": reasons.append("PERMISSION_REQUIRED")
    if record.get("suppression_clear") is not True: reasons.append("SUPPRESSION_UNVERIFIED")
    if record.get("mailbox_complete") is not True: reasons.append("MAILBOX_INCOMPLETE")
    if record.get("recipient_lock_clear") is not True: reasons.append("RECIPIENT_LOCK")
    try:
        approved=evidence_hash(record.get("approved_hash"))
        if approved!=evidence_hash(record.get("authorized_hash")) or approved!=evidence_hash(record.get("payload_hash")):
            reasons.append("HASH_MISMATCH")
        if not timedelta(0)<=t-aware(record["authorized_at"])<=timedelta(hours=24):
            reasons.append("STALE_AUTHORIZATION")
    except (ValueError,TypeError,KeyError): reasons.append("AUTHORIZATION_INVALID")
    return {"state":"HELD" if reasons else "REQUIRES_LIVE_GATE","reasons":reasons,"send_authorized":False}
