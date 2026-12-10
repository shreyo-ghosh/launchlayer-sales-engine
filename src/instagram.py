"""Instagram Login API, restricted to LaunchLayer's professional profile."""
import hashlib
import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

HANDLE = "launchlayer.tech"
ACCOUNT_ID = "17841476097716229"


def credential(value):
    """(token, base, account id or None). A raw string is an Instagram Login token (graph.instagram.com);
    JSON schema 2 is a Unified or Facebook Login credential used on graph.facebook.com."""
    value = str(value).strip()
    if not value.startswith("{"):
        return value, "https://graph.instagram.com/v25.0/", None
    cfg = json.loads(value)
    if (not isinstance(cfg, dict) or cfg.get("schema") != 2 or cfg.get("login") not in ("unified", "facebook")
            or cfg.get("api_host") != "graph.facebook.com" or str(cfg.get("ig_user_id", "")) != ACCOUNT_ID
            or not isinstance(cfg.get("access_token"), str) or not cfg["access_token"].strip()):
        raise ValueError("Instagram credential shape")
    return cfg["access_token"].strip(), "https://graph.facebook.com/v25.0/", str(cfg["ig_user_id"])


def api(value, path, fields=None, payload=None):
    token, base, account = credential(value)
    if payload is not None and account:
        raise PermissionError("The legacy manager only reads with a Unified or Facebook Login credential")
    url = base + path
    if fields:
        url += "?" + urlencode(fields)
    req = Request(url, urlencode(payload).encode() if payload else None,
                  {"Authorization":"Bearer " + token})
    with urlopen(req, timeout=4) as response:
        return json.load(response)


def verify(value):
    account = credential(value)[2]
    if account:
        actor = api(value, account, {"fields":"id,username"})
        actor["user_id"] = actor.get("id")
    else:
        actor = api(value, "me", {"fields":"user_id,username"})
    if actor["username"].lower() != HANDLE or not str(actor["user_id"]).isdigit():
        raise ValueError("Wrong Instagram account")
    return str(actor["user_id"])


def observe(token, actor, posts, now, reserve, answer):
    rows = api(token, actor + "/media", {"fields":"id,username,like_count,comments_count", "limit":50})["data"]
    owned = {str(r["id"]):r for r in rows if r.get("username","").lower() == HANDLE}
    for p in posts:
        if p.get("provider") == "instagram" and p.get("posted_id") in owned:
            p.update(state="published",verified=now.isoformat())
    tracked = [p for p in posts if p["channel"] == "Instagram" and p["state"] == "published"
               and p.get("posted_id") in owned]
    for p in tracked:
        row = owned[p["posted_id"]]
        metrics = {metric:row[k] for k,metric in (("like_count","likes"),("comments_count","comments"))
                   if type(row.get(k)) is int}
        if metrics:
            p["latest"] = {**(p.get("latest") or {}), **metrics, "captured":now.isoformat()}
    pending = sent = checked = 0
    for p in sorted(tracked,key=lambda item:item["at"],reverse=True)[:2]:
        comments = api(token,p["posted_id"] + "/comments",
                       {"fields":"id,from,text,hidden,parent_id,replies{id}", "limit":25})["data"]
        for c in comments:
            author = c.get("from") or {}
            if (not author.get("id") or not author.get("username") or author["username"].lower() == HANDLE
                    or str(author["id"]) == actor or c.get("hidden") or c.get("parent_id")
                    or (c.get("replies") or {}).get("data") or not re.fullmatch("[0-9]+",c["id"])):
                continue
            checked += 1
            response = answer(c.get("text") or "")
            if not response or sent:
                pending += 1
                continue
            existing = api(token,c["id"] + "/replies",{"fields":"id","limit":1})
            if existing["data"] or not reserve("reply#instagram#" + hashlib.sha256(c["id"].encode()).hexdigest()):
                continue
            if not api(token,c["id"]+"/replies",payload={"message":response}).get("id"):
                raise ValueError("Verify reply before retrying")
            sent += 1
    return f"Instagram · {len(tracked)} matched posts · {checked} inbound · {sent} replies · {pending} for review"


def reel(data, now, reserve, token, actor, videos, read, media_url=None):
    posts = [p for p in data["posts"] if p["channel"] == "Instagram"]
    if not posts or any(p["state"] != "published" for p in posts):
        return None
    from datetime import datetime, timedelta
    last = max(datetime.fromisoformat(p["at"]) for p in posts).astimezone(now.tzinfo)
    if now.date() < last.date()+timedelta(days=7):
        return None
    pending = data.get("reel_container")
    if not pending:
        if now.hour not in (8,13):
            return None
        focus = data.get("focus",{}).get("Instagram")
        for slug, topic, title, tip, digest in videos:
            if (focus and topic != focus) or any(p.get("clip") == slug for p in posts):
                continue
            url = media_url(slug) if media_url else "https://shreyo-ghosh.github.io/launchlayer-sales-engine/videos/"+slug+".mp4"
            if hashlib.sha256(read(url)).hexdigest() != digest:
                return "Instagram media mismatch. Publishing held."
            if not reserve("video#Instagram#"+slug):
                return "Check Instagram for an unresolved submission."
            result = api(token,actor+"/media",payload={"media_type":"REELS","video_url":url,
                         "caption":title+"\n\n"+tip+"\n\nWhich check would you add?\nBook a delivery review: https://shreyo-ghosh.github.io/launchlayer-sales-engine/book/#ig-"+slug,"share_to_feed":"true"})
            data["reel_container"] = dict(id=result["id"],slug=slug,title=title,topic=topic,actor=actor)
            return "Instagram Reel prepared. Awaiting evening processing check."
        return None
    if pending["actor"] != actor or now.hour != 19:
        return None
    status = api(token,pending["id"],{"fields":"status_code"})["status_code"]
    if status != "FINISHED":
        return "Instagram container status " + status + ". Check Meta before retrying."
    if not reserve("video#publish#Instagram#"+pending["slug"]):
        return "Check previous Reel publication in Instagram."
    media = api(token,actor+"/media_publish",payload={"creation_id":pending["id"]})["id"]
    data["posts"].append(dict(group="instagram:"+media,campaign="ig-"+pending["slug"],provider="instagram",posted_id=media,channel="Instagram",
                              at=now.isoformat(),title=pending["title"],topic=pending["topic"],clip=pending["slug"],state="scheduled"))
    del data["reel_container"]
    return "Instagram accepted the Reel. Awaiting account verification."
