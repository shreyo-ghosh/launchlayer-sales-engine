"""Bounded, channel-specific YouTube community review."""
import json
import re
import hashlib
from urllib.parse import urlencode
from urllib.request import Request, urlopen

CHANNEL = "UCOafZATka7QRig0GFKX9n6w"


def api(path, token, body=None):
    req = Request("https://www.googleapis.com/youtube/v3/" + path,
                  json.dumps(body).encode() if body else None,
                  {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urlopen(req, timeout=4) as r:
        return json.load(r)


def answer(text):
    text = " ".join(text.lower().split()).rstrip("?")
    return {
        "how do i book a call": "You can choose a 30-minute slot with LaunchLayer at https://calendly.com/launchlayer-techh/30min. Bring one deployment problem you want to work through.",
        "how can i contact you": "Reach LaunchLayer at launchlayer.techh@gmail.com. A brief description of your project is enough. Please leave out passwords and customer data.",
        "what is the difference between readiness and liveness": "Readiness tells Kubernetes whether a pod should receive traffic. Liveness checks whether the container needs a restart. A failed readiness check alone does not restart it.",
        "how do i check docker memory usage": "Run docker stats --no-stream for a single CPU and memory snapshot. Use docker stats without that flag to watch changes while reproducing the slowdown.",
    }.get(text)


def authorize(config):
    payload = urlencode({k: config[k] for k in ("client_id","client_secret","refresh_token")} |
                        {"grant_type":"refresh_token"}).encode()
    with urlopen("https://oauth2.googleapis.com/token", payload, timeout=4) as r:
        token = json.load(r)["access_token"]
    if [x["id"] for x in api("channels?part=id&mine=true", token)["items"]] != [CHANNEL]:
        raise ValueError("Unexpected channel")
    return token


def video_status(token, video):
    result = api("videos?" + urlencode(dict(part="snippet,status,statistics", id=video)), token)
    item, = result["items"]
    if item["id"] != video or item["snippet"]["channelId"] != CHANNEL:
        raise ValueError("Unexpected video")
    status = item["status"]
    if status.get("uploadStatus") in ("failed", "rejected", "deleted"):
        return "failed", {}
    if status["privacyStatus"] == "public" and status.get("uploadStatus") == "processed":
        stats = item.get("statistics", {})
        return "published", {name:int(stats[k]) for k,name in
                             [("viewCount","views"),("likeCount","likes"),("commentCount","comments")] if k in stats}
    return "scheduled" if status.get("publishAt") else "held", {}


def upload(token, title, description, due, media):
    meta = {"snippet":{"title":title, "description":description, "categoryId":"28"},
            "status":{"privacyStatus":"private", "publishAt":due.isoformat(), "selfDeclaredMadeForKids":False}}
    boundary = "friday-" + hashlib.sha256(media).hexdigest()[:32]
    part = b"--" + boundary.encode()
    body = (part + b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n" + json.dumps(meta).encode()
            + b"\r\n" + part + b"\r\nContent-Type: video/mp4\r\n\r\n" + media + b"\r\n" + part + b"--\r\n")
    req = Request("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=multipart&part=snippet,status",
                  body, {"Authorization":"Bearer " + token, "Content-Type":"multipart/related; boundary=" + boundary})
    with urlopen(req, timeout=10) as response:
        result = json.load(response)
    if result["snippet"]["channelId"] != CHANNEL or not re.fullmatch(r"[\w-]{11}", result["id"]):
        raise ValueError("Unconfirmed upload")
    return result["id"]


def community(posts, config, reserve, token=None):
    token = token or authorize(config)
    tracked = {p.get("posted_id") for p in posts if p["channel"] == "YouTube" and p["state"] == "published"}
    query = urlencode(dict(part="snippet", allThreadsRelatedToChannelId=CHANNEL, maxResults=50,
                           textFormat="plainText", order="time", moderationStatus="published"))
    page = api("commentThreads?" + query, token)
    pending = sent = 0
    for item in page["items"]:
        thread = item["snippet"]
        top = thread["topLevelComment"]
        comment = top["snippet"]
        author = (comment.get("authorChannelId") or {}).get("value")
        if (not author or author == CHANNEL or thread.get("channelId") != CHANNEL
                or not thread.get("videoId") or thread["videoId"] not in tracked
                or comment.get("videoId") != thread["videoId"] or not thread.get("canReply")
                or thread.get("totalReplyCount") != 0 or not re.fullmatch(r"[A-Za-z0-9_-]{5,150}", top["id"])):
            continue
        message = answer(comment.get("textDisplay", ""))
        if not message or sent or not reserve("reply#" + hashlib.sha256(top["id"].encode()).hexdigest()):
            pending += 1
            continue
        response = api("comments?part=snippet", token,
                       {"snippet":{"parentId":top["id"],"textOriginal":message}})
        if response["snippet"]["parentId"] != top["id"] or response["snippet"]["authorChannelId"]["value"] != CHANNEL:
            raise ValueError("Confirm reply in Studio")
        sent += 1
    return f"YouTube · {len(page['items'])} recent threads checked · {sent} replies sent · {pending} for review"
