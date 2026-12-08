"""Offline ledger projection, not an invoice or bank integration."""
from contracts import money, aware, evidence_hash
from decimal import Decimal
import re
def receipts(records, complete):
    if complete is not True: return {"state":"UNAVAILABLE","cash_by_currency":None}
    seen={}
    totals={}
    for r in records:
        ref=r["receipt_id"]
        if not isinstance(ref,str) or not ref.strip(): raise ValueError("receipt")
        if r.get("verified") is not True: raise ValueError("unverified receipt")
        evidence_hash(r["evidence_sha256"])
        at=aware(r["received_at"])
        c=r["currency"]
        if not re.fullmatch(r"[A-Z]{3}",c): raise ValueError("currency")
        v=money(r["amount"])
        if v is None or v<=0: raise ValueError("amount")
        key=(c,v,at,r["evidence_sha256"])
        if ref in seen:
            if seen[ref]!=key: raise ValueError("receipt conflict")
            continue
        seen[ref]=key
        totals[c]=totals.get(c,Decimal(0))+v
    return {"state":"OBSERVED","cash_by_currency":{c:str(v) for c,v in sorted(totals.items())},"receipt_count":len(seen)}
