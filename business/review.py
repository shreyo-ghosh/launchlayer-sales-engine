"""Deterministic business triage. Does not attest independent closure."""
from contracts import observed_count, money
from decimal import Decimal
def review(metrics):
    findings=[]
    for name,code,remedy in (
        ("candidates","THOR-BIZ-001","Expand verified buyer discovery"),
        ("positive_replies","THOR-BIZ-002","Review audience, eligibility and messaging"),
        ("qualified_meetings","THOR-BIZ-003","Review conversion and scheduling"),
        ("won_deals","THOR-BIZ-004","Review proposals and buyer objections")):
        m=metrics.get(name,{"state":"NOT_OBSERVED","count":None})
        n=observed_count(m["state"],m["count"])
        if n is None or n==0:
            findings.append({"id":code,"state":"EVIDENCE_REQUIRED" if n is None else "REVIEW_REQUIRED","remedy":remedy})
    cost=money(metrics.get("project_cost_inr"))
    if cost is None or metrics.get("cost_coverage_verified") is not True:
        findings.append({"id":"THOR-BIZ-005","state":"EVIDENCE_REQUIRED","remedy":"Verify project cost coverage and INR conversion"})
    elif cost>Decimal(500):
        findings.append({"id":"THOR-BIZ-005","state":"REVIEW_REQUIRED","remedy":"Review spend and halt discretionary expansion"})
    return {"state":"ADVISORY","findings":findings,"independent_closures":0}
