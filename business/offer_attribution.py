"""Explicit offer booking attribution separate from organic-social campaigns."""
from contracts import aware
OFFER_TAGS={"r5-partner-pilot":"agency_partnership","r5-cost-assessment":"cloud_cost_assessment"}
def classify(tracking,created_at,observed_at):
    if not isinstance(tracking,dict):return None
    if (tracking.get("utm_source"),tracking.get("utm_medium"),tracking.get("utm_campaign"))!=("website","website","r5_offer"):return None
    tag=tracking.get("utm_content")
    if tag not in OFFER_TAGS or aware(created_at)>aware(observed_at):return None
    return OFFER_TAGS[tag]
