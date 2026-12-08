"""Pure candidate ranking; never infers contact permission."""
from contracts import aware, lead_score
from urllib.parse import urlsplit
import re

def rank(candidates, now):
    current = aware(now)
    by_domain = {}
    for c in candidates:
        domain = c["domain"].strip().lower()
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}",domain) or ".." in domain:
            raise ValueError("domain")
        u = urlsplit(c["source_url"])
        if u.scheme != "https" or not u.hostname or u.username or u.password:
            raise ValueError("source")
        at = aware(c["observed_at"])
        if at > current:
            raise ValueError("future evidence")
        if c["intent_kind"] not in ("EXPLICIT_REQUEST","FIT_HYPOTHESIS"):
            raise ValueError("intent")
        if c["intent_kind"] == "FIT_HYPOTHESIS" and c["intent"] > 10:
            raise ValueError("hypothesis intent cap")
        score = lead_score(c["fit"],c["intent"],c["recency"],c["value"],c["access"])
        item = {"domain":domain,"source_url":c["source_url"],"observed_at":c["observed_at"],
                "intent_kind":c["intent_kind"],"score":score,"priority":"A" if score>=80 else "B" if score>=60 else "C",
                "permission":"UNKNOWN","next_action":"REVIEW_EVIDENCE"}
        old = by_domain.get(domain)
        if old is None or (score,at,item["source_url"]) > (old["score"],aware(old["observed_at"]),old["source_url"]):
            by_domain[domain] = item
    return sorted(by_domain.values(), key=lambda x:(-x["score"],x["domain"]))
