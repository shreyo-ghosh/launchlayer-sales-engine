"""Explicit offer booking attribution separate from organic-social campaigns."""
from contracts import aware
OFFER_TAGS={"r5-partner-pilot":"agency_partnership","r5-cost-assessment":"cloud_cost_assessment"}
SOCIAL_SOURCES=("youtube","instagram","linkedin")
SOCIAL_MEDIUMS=("social","organic_social","carousel","long_form","shorts","reels","stories")
def classify(tracking,created_at,observed_at):
    if not isinstance(tracking,dict) or tracking.get("utm_campaign")!="r5_offer":return None
    source,medium=tracking.get("utm_source"),tracking.get("utm_medium")
    if not ((source,medium)==("website","website") or (source in SOCIAL_SOURCES and medium in SOCIAL_MEDIUMS)):return None
    tag=tracking.get("utm_content")
    if tag not in OFFER_TAGS or aware(created_at)>aware(observed_at):return None
    return OFFER_TAGS[tag]
