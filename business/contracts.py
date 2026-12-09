"""R5 additive commercial contracts. Pure validation; no I/O or authorization."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re
STATES = ("OBSERVED", "PARTIAL", "UNAVAILABLE", "HELD", "NOT_OBSERVED")
DEAL_STAGES = ("QUALIFIED", "DISCOVERY", "PROPOSAL", "WON", "LOST")
PERMISSIONS = ("UNKNOWN", "SUPPRESSED", "EXPLICIT_EMAIL_PERMISSION")
BUDGET_INR = 500
def aware(value):
    if not isinstance(value, str):
        raise ValueError("timestamp")
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if d.utcoffset() is None:
        raise ValueError("timezone required")
    return d
def money(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", value):
        raise ValueError("decimal string required")
    d = Decimal(value)
    if not d.is_finite() or d < 0:
        raise ValueError("amount")
    return d
def observed_count(state, count):
    if state not in STATES:
        raise ValueError("state")
    if state != "OBSERVED":
        if count is not None:
            raise ValueError("incomplete count must be unknown")
    elif type(count) is not int or count < 0:
        raise ValueError("observed count")
    return count
def lead_score(fit, intent, recency, value, access):
    scores = (fit, intent, recency, value, access)
    if any(type(s) is not int or not 0 <= s <= m for s,m in zip(scores,(30,30,15,15,10))):
        raise ValueError("score bounds")
    return sum(scores)
def evidence_hash(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-f0-9]{64}",value):
        raise ValueError("evidence hash")
    return value
