"""Recurring Spider-Man editorial drafts. No publishing or customer-data access."""
import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone

from botocore.config import Config
from botocore.exceptions import ClientError

IST = timezone(timedelta(hours=5, minutes=30))
GEMINI = "gemini-3.1-flash-lite"
CHANNELS = ("LinkedIn", "Instagram", "YouTube")
BRIEFS = (
    ("Agency CTO", "White-label AWS/Terraform delivery capacity", "Discuss a scoped subcontracting engagement"),
    ("SaaS founder", "Unexpected AWS expenditure", "Discuss a fixed-scope cloud cost review"),
    ("Engineering manager", "Unreliable deployment and rollback", "Discuss a CI/CD reliability review"),
    ("Platform lead", "Kubernetes resource waste and stability", "Discuss workload right-sizing and safe rollout"),
    ("Agency delivery lead", "Infrastructure handover and documentation", "Discuss a short delivery readiness assessment"),
    ("SaaS engineering lead", "Missing observability and incident readiness", "Discuss an observability gap review"),
    ("CTO", "Terraform drift and repeatable environments", "Discuss a small IaC assessment"),
)
LATEST = "spiderman#latest"
TTL = 35 * 86400

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def brief_for(now):
    return BRIEFS[now.date().toordinal() % len(BRIEFS)]

def prompt_for(brief):
    buyer, problem, offer = brief
    return ("Write exactly three original draft content objects for LaunchLayer, an AWS, DevOps, SRE and FinOps consultancy. "
            "Return only JSON array, in LinkedIn, Instagram, YouTube order. Each object must contain channel, title, copy and cards. "
            "LinkedIn: 80-130 words, cards empty. Instagram and YouTube: 15-50 word caption, exactly four video cards, each 3-13 words. "
            "Each copy ends in one specific low-pressure question about the offer. Practical engineering language, not hype. "
            "Avoid promises, invented clients, quantified savings, unsupported numerical claims, fabricated evidence, links, handles and hashtags. "
            "No destructive or irreversible technical instructions. Discuss diagnosis and a reversible next step. "
            "These are campaign hypotheses, not verified buying signals. Target buyer: "+buyer+". Problem: "+problem+". Offer: "+offer+".")

def validate(raw):
    items = json.loads(raw)
    if not isinstance(items,list) or len(items)!=3:
        raise ValueError("expected three channels")
    drafts = []
    for channel,item in zip(CHANNELS,items):
        if not isinstance(item,dict) or set(item)!={"channel","title","copy","cards"} or item["channel"]!=channel:
            raise ValueError("invalid channel schema")
        title,copy,cards=item["title"],item["copy"],item["cards"]
        if not isinstance(cards,list) or len(cards)!=(0 if channel=="LinkedIn" else 4):
            raise ValueError("invalid card count")
        for field,limit in [(title,100),(copy,1600)]+[(x,130) for x in cards]:
            if not isinstance(field,str) or not field.strip() or len(field)>limit or re.search(r"https?://|www\.|@|[<>#]|\bguarantee(?:d|s)?\b|\d+\s*%|(?:₹|\$)\s*\d",field,re.I):
                raise ValueError("unsafe or unsupported text")
        lo,hi=(80,130) if channel=="LinkedIn" else (15,50)
        if not lo<=len(copy.split())<=hi or not copy.rstrip().endswith("?") or copy.count("?")!=1:
            raise ValueError("invalid caption or CTA")
        if any(not 3<=len(x.split())<=13 for x in cards):
            raise ValueError("card length")
        drafts.append({"channel":channel,"title":title.strip(),"copy":copy.strip(),"cards":[x.strip() for x in cards]})
    if len({x["title"].casefold() for x in drafts})!=3:
        raise ValueError("duplicate hooks")
    return drafts

def generate_gemini(ssm,prompt):
    p=ssm.get_parameter(Name="/launchlayer/gemini/api-key",WithDecryption=True)["Parameter"]
    if p["Type"]!="SecureString" or not p["Value"].strip():
        raise PermissionError("secure key required")
    schema={"type":"ARRAY","items":{"type":"OBJECT","required":["channel","title","copy","cards"],
        "properties":{"channel":{"type":"STRING"},"title":{"type":"STRING"},"copy":{"type":"STRING"},
        "cards":{"type":"ARRAY","items":{"type":"STRING"}}}}}
    payload={"contents":[{"parts":[{"text":prompt}]}],"generationConfig":{"responseMimeType":"application/json","responseSchema":schema,"maxOutputTokens":2048}}
    req=urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models/"+GEMINI+":generateContent",
        data=json.dumps(payload).encode(),headers={"Content-Type":"application/json","x-goog-api-key":p["Value"].strip()})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=40) as response:
        result=json.loads(response.read(250001))
    candidate=result["candidates"][0]
    if candidate.get("finishReason")!="STOP":
        raise ValueError("incomplete model output")
    return "".join(x.get("text","") for x in candidate["content"]["parts"] if not x.get("thought"))

def generate_nova(client,prompt,model):
    result=client.converse(modelId=model,messages=[{"role":"user","content":[{"text":prompt}]}],
        inferenceConfig={"maxTokens":2048,"temperature":0.3})
    if result.get("stopReason")!="end_turn":
        raise ValueError("incomplete model output")
    raw="".join(x.get("text","") for x in result["output"]["message"]["content"])
    # Tolerate a single JSON Markdown fence, never arbitrary surrounding text.
    match=re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*",raw,re.S)
    return match.group(1) if match else raw

def reserve(table,key,now):
    try:
        table.put_item(Item={"pk":key,"status":"GENERATING","expires":int(now.timestamp())+TTL},
                       ConditionExpression="attribute_not_exists(pk)")
        return True
    except ClientError as e:
        if e.response["Error"]["Code"]=="ConditionalCheckFailedException":
            return False
        raise

def run(table,now,generator,model):
    day=now.date().isoformat()
    key="spiderman#day#"+day
    if not reserve(table,key,now):
        return {"status":"ALREADY_ATTEMPTED","day":day}
    brief=brief_for(now)
    record={"day":day,"created":now.isoformat(),"model":model,"buyer":brief[0],"problem":brief[1],"offer":brief[2],
            "evidence":"Campaign hypothesis; not a verified buyer signal","status":"REVIEW_REQUIRED",
            "quality":"Structural checks passed; Iron Man technical review and human publication approval still required"}
    try:
        record["drafts"]=validate(generator(prompt_for(brief)))
    except Exception as e:
        record.update(status="GENERATION_FAILED",quality="No usable output; no automatic retry",category=type(e).__name__)
        if isinstance(getattr(e,"code",None),int):
            record["http_status"]=e.code
    value=json.dumps(record,ensure_ascii=False)
    table.put_item(Item={"pk":key,"status":record["status"],"data":value,"expires":int(now.timestamp())+TTL},
                   ConditionExpression="#s = :s",ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues={":s":"GENERATING"})
    table.put_item(Item={"pk":LATEST,"data":value,"expires":int(now.timestamp())+TTL})
    return {"status":record["status"],"day":day,"model":model,"draft_count":len(record.get("drafts",[]))}

def handler(event,context):
    import boto3
    # Only a direct administrator invocation or the named EventBridge target.
    if event != {"action":"spiderman_daily"}:
        return {"status":"REJECTED"}
    table=boto3.resource("dynamodb").Table(os.environ["CHAT_TABLE"])
    now=datetime.now(IST)
    if os.environ.get("GEMINI_FREE_TIER_CONFIRMED")=="true":
        generator=lambda prompt:generate_gemini(boto3.client("ssm"),prompt)
        model=GEMINI
    else:
        model=os.environ["MODEL_ID"]
        generator=lambda prompt:generate_nova(boto3.client("bedrock-runtime",config=Config(retries={"total_max_attempts":1})),prompt,model)
    result=run(table,now,generator,model)
    print(json.dumps(result))
    return result
