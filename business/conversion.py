"""Offline owner-review proposal calculation; no customer commitment."""
from contracts import money, evidence_hash
from decimal import Decimal

def qualification(record):
    required=("need","scope","buyer_role","next_step")
    missing=[k for k in required if not isinstance(record.get(k),str) or not record[k].strip()]
    if record.get("owner_confirmed") is not True: missing.append("owner_confirmation")
    try: evidence_hash(record.get("evidence_sha256"))
    except ValueError: missing.append("evidence")
    return {"state":"REVIEW_REQUIRED" if missing else "QUALIFICATION_CANDIDATE","missing":missing,"write_authorized":False}
def proposal(price, delivery_cost, min_margin_pct):
    p,c,m=map(money,(price,delivery_cost,min_margin_pct))
    if None in (p,c,m) or p<=0 or m>100: raise ValueError("quote inputs")
    margin=(p-c)*100/p
    return {"state":"REVIEW_REQUIRED" if margin<m else "MARGIN_THRESHOLD_MET",
            "margin_pct":str(margin.quantize(Decimal("0.01"))),"send_authorized":False}
