"""Review-only follow-up planning. No provider writes."""
from contracts import aware
from datetime import timedelta

def next_review(first_sent_at, now, completed, *, thread_verified, mailbox_complete, reply_seen, opted_out, permission_current):
    if any(x is not False for x in (reply_seen,opted_out)):
        return {"state":"STOP_OR_HOLD","due":None}
    if not all(x is True for x in (thread_verified,mailbox_complete,permission_current)):
        return {"state":"HELD","due":None}
    if type(completed) is not int or not 0<=completed<=3: raise ValueError("completed")
    start=aware(first_sent_at)
    current=aware(now)
    if start>current: raise ValueError("future send")
    if completed==3: return {"state":"SEQUENCE_END","due":None}
    due=start+timedelta(days=(4,10,18)[completed])
    return {"state":"REVIEW_DUE" if current>=due else "NOT_DUE","due":due.isoformat(),"send_authorized":False}
