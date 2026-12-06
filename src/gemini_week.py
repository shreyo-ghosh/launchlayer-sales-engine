"""One private editorial batch. No customer data, account metrics or publishing tools."""
import json
import re
import urllib.error
import urllib.request

MODEL = "gemini-3.1-flash-lite"
KEY = {"pk": "friday#drafts#2026-12-07"}
SLOTS = [
    ("2026-12-10", "LinkedIn", "A founder sees AWS spend rise. Compare cost per successful order across two equal weeks. Use one small clearly hypothetical numerical example."),
    ("2026-12-11", "Instagram", "Reel: find forgotten staging costs. Check owner and usage before proposing a shutdown window. Never delete resources."),
    ("2026-12-12", "YouTube", "Short: a price spike after a release. Compare daily Cost Explorer spend by service then usage type, check deployment timing, avoid claiming causation."),
    ("2026-12-13", "LinkedIn", "Sunday handover for an agency CTO: three concrete fields to record before Monday's release, including an explicit rollback signal and decision owner.")
]
PROMPT = """Write four original English drafts for LaunchLayer, a cloud engineering consultancy
helping small SaaS teams and agencies. Sound like a practical engineer. Address one reader.
Use the supplied order and briefs. No hype, links, hashtags, invented results or client stories.
Finish each with one specific low-pressure question that invites a useful reply. Vary the questions.
LinkedIn: 80 to 130 words with short paragraphs, cards empty. Instagram and YouTube: caption up
to 50 words and four sequential video cards (hook, check, action, takeaway), at most 13 words each.
Return only a JSON array of four objects with title (short hook), copy (complete post or caption)
and cards (array of strings). Do not include dates or labels in the copy. Briefs: """ + json.dumps(SLOTS)


def validate(raw):
    items = json.loads(raw)
    if not isinstance(items, list) or len(items) != len(SLOTS):
        raise ValueError()
    drafts = []
    for (day, channel, _), item in zip(SLOTS, items):
        title, copy, cards = item["title"], item["copy"], item["cards"]
        if not isinstance(cards, list) or len(cards) != (0 if channel == "LinkedIn" else 4):
            raise ValueError()
        for field, limit in [(title, 160), (copy, 1600)] + [(c, 140) for c in cards]:
            if (not isinstance(field, str) or not 0 < len(field.strip()) <= limit
                    or re.search(r"https?://|www\.|@|[<>]", field, re.I)):
                raise ValueError()
        drafts.append(dict(day=day, channel=channel, title=title, copy=copy, cards=cards))
    return drafts


def prepare(table, now, aws):
    if not "2026-12-07" <= now.date().isoformat() <= "2026-12-13":
        return 403, {"status":"outside campaign week"}
    old = table.get_item(Key=KEY, ConsistentRead=True).get("Item", {})
    if old.get("drafts"):
        return 200, {"status":"already prepared"}
    attempts = int(old.get("attempts", 0))
    if attempts >= 3 or old.get("pending"):
        return 409, {"status":"reserved or exhausted"}
    param = aws.client("ssm").get_parameter(Name="/launchlayer/gemini/api-key", WithDecryption=True)["Parameter"]
    if param["Type"] != "SecureString":
        return 403, {"status":"secure key required"}
    slot = dict(KEY, attempts=attempts+1)
    table.put_item(Item=dict(slot, pending=True),
                   ConditionExpression="attribute_not_exists(pk) OR (attempts = :n AND attribute_not_exists(pending) AND attribute_not_exists(drafts))",
                   ExpressionAttributeValues={":n":attempts})
    schema = {"type":"ARRAY","items":{"type":"OBJECT","required":["title","copy","cards"],
              "properties":{"title":{"type":"STRING"},"copy":{"type":"STRING"},
                            "cards":{"type":"ARRAY","items":{"type":"STRING"}}}}}
    body = {"contents":[{"parts":[{"text":PROMPT}]}],
            "generationConfig":{"responseMimeType":"application/json","responseSchema":schema,
                                "maxOutputTokens":4096,"thinkingConfig":{"thinkingLevel":"minimal"}}}
    request = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models/"+MODEL+":generateContent",
        json.dumps(body).encode(), {"Content-Type":"application/json","x-goog-api-key":param["Value"].strip()})
    result = {}
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            result = json.load(response)
        drafts = validate(result["candidates"][0]["content"]["parts"][-1]["text"])
    except Exception as exc:
        table.put_item(Item=slot)
        reason = (result.get("candidates") or [{}])[0].get("finishReason","")
        missing = str(exc) if isinstance(exc, KeyError) and exc.args[0] in ("title","copy","cards","candidates","content","parts","text") else ""
        return 502, {"status":"generation failed","category":type(exc).__name__, "code":getattr(exc,"code",None),
                     "finish":reason,"missing":missing}
    table.put_item(Item=dict(slot, drafts=json.dumps(drafts), model=MODEL, created=now.isoformat()))
    return 200, {"status":"private drafts ready", "count":len(drafts), "model":MODEL}
