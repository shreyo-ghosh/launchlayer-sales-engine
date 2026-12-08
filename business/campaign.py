"""Construct tracking links only for explicitly allowed company destinations."""
from urllib.parse import urlencode
import re
def booking_link(channel, campaign):
    if channel not in ("linkedin","youtube","instagram","email","website"): raise ValueError("channel")
    if not isinstance(campaign,str) or not re.fullmatch(r"[a-z0-9_-]{1,64}",campaign): raise ValueError("campaign")
    return "https://calendly.com/launchlayer-techh/30min?"+urlencode({"utm_source":channel,"utm_medium":"email" if channel=="email" else "organic_social" if channel!="website" else "website","utm_campaign":"delivery_review","utm_content":campaign})
