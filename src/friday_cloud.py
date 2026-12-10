"""AWS manager and authenticated FRIDAY inbox with interactive Nova assistance."""
import hashlib
import hmac
import json
import os
import re
import secrets
import urllib.request
from urllib.parse import urlencode
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
GUIDE = Path(__file__).with_name("team.md")
if not GUIDE.exists():
    GUIDE = GUIDE.parent.parent / "launchlayer-operations" / "team.md"
TEAM = [[x.strip() for x in line.split("|")[1:4]]
        for line in GUIDE.read_text(encoding="utf8").splitlines()
        if line.startswith("| ") and not line.startswith(("| Call sign", "| ---"))]
PAGES = {"LinkedIn": "linkedin-143744064", "Instagram": "instagram-17841476097716229",
         "YouTube": "youtube-UCOafZATka7QRig0GFKX9n6w"}
TOPICS = [
    ("rollback", "Before a release, name the rollback owner, define a failure signal and rehearse recovery in staging.",
     "https://docs.aws.amazon.com/wellarchitected/latest/reliability-pillar/rel_tracking_change_management_automated_changemgmt.html"),
    ("cloud cost", "Start with the service driving the increase. Compare usage by region and tag before resizing anything.",
     "https://docs.aws.amazon.com/cost-management/latest/userguide/ce-filtering.html"),
    ("containers", "A running container can still fail requests. Separate readiness from liveness and test both under load.",
     "https://kubernetes.io/docs/concepts/workloads/pods/probes/")]


def read(url, headers=None):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=3) as res:
        return res.read(1500000)


def delivery(post, key):
    if not re.fullmatch("[a-f0-9]{24}", post["group"]):
        raise ValueError()
    result = json.loads(read("https://api.publora.com/api/v1/get-post/" + post["group"],
                             {"x-publora-key": key}))
    if (result.get("success") and result.get("postGroupId") == post["group"]
            and result.get("platforms") == [PAGES[post["channel"]]]
            and result.get("status") in ("published", "scheduled", "failed")):
        records = result.get("posts", [])
        if result["status"] == "published" and len(records) == 1 and records[0].get("postedId"):
            post["posted_id"] = records[0]["postedId"]
            if records[0].get("publishedAt"):
                post["at"] = datetime.fromisoformat(records[0]["publishedAt"]).isoformat()
        return result["status"]
    raise ValueError()


def research(now):
    from email.utils import parsedate_to_datetime
    signals = {}
    sources = (("devops","rollback",r"rollback|deployment|release|migration"),
               ("aws-cloud-financial-management","cloud cost",r"cost|finops|billing|spend"),
               ("containers","containers",r"kubernetes|eks|container|pod|karpenter"))
    for blog, topic, pattern in sources:
        base = "https://aws.amazon.com/blogs/" + blog + "/"
        try:
            items = ET.fromstring(read(base + "feed/")).findall("./channel/item")
        except Exception:
            continue
        for item in items:
            title = " ".join((item.findtext("title") or "").split())[:160]
            link = item.findtext("link") or ""
            if not link.startswith(base) or not re.search(pattern, title, re.I):
                continue
            try:
                stamp = parsedate_to_datetime(item.findtext("pubDate") or "")
                if not timedelta(0) <= now-stamp <= timedelta(days=45):
                    continue
            except (TypeError, ValueError, OverflowError):
                continue
            day = stamp.astimezone(IST).date().isoformat()
            if topic not in signals or day > signals[topic]["date"]:
                signals[topic] = dict(date=day, title=title, url=link)
    return signals


def explore(data, channel):
    signals = data.get("research", {})
    if not signals:
        return None
    used = [p.get("topic") for p in data["posts"] if p["channel"] == channel and p["state"] != "failed"]
    return max(signals, key=lambda topic: (-used.count(topic), signals[topic]["date"]))


def editorial_choice(data, now, channel="LinkedIn"):
    focus = data.get("focus", {}).get(channel)
    if focus:
        return focus, "Operator focus: " + focus
    results = {}
    for p in data["posts"]:
        s = p.get("booking_window") or {}
        if (p["channel"] == channel and p["state"] == "published"
                and p.get("topic") and s.get("checked") == now.isoformat()):
            results.setdefault(p["topic"], []).append(s["count"])
    if len(results) < 2:
        return explore(data, channel), "Exploration · insufficient comparable booking windows. Prefer less-covered topics with recent sources."
    rates = {t: sum(v)/len(v) for t, v in results.items()}
    best = max(rates.values())
    if not best or list(rates.values()).count(best) != 1:
        return explore(data, channel), "No clear booking lead. Continue testing different topics."
    topic = max(rates, key=rates.get)
    return topic, f"Tentative focus: {topic} · {best:.2f} active bookings per post in 72 hours. Retest with a new example."


VIDEOS = [
    ("cost", "cloud cost", "Why did your AWS bill jump?", "Compare equal periods in Cost Explorer. Filter by service, region and usage type before changing infrastructure.", "d4dc19d4b66b9a4986c23fe368eb6a8d4b82d47281f4734d8f946fdd54590cb4"),
    ("probes", "containers", "Kubernetes probes in 20 seconds", "A running pod might still be warming up. Check startup, readiness and liveness before changing thresholds.", "a2e16557b4439cec309b6d7138b98df2c6783bf3e72694ad593522577bd6986b"),
    ("rollback", "rollback", "Can your team undo a database release?", "In staging, write test data with the new version and try reading it with the old one. Record the last safe rollback point.", "109cdfb537f78437758ffdf3b20f41701ae3d00c3ccdcf494eda870c6a5206a4")]


def library(data):
    return VIDEOS + data.get("renders", [])


def media_url(slug, expires=3600):
    if re.fullmatch(r"(cost|probes|rollback)[1-3]",slug):
        import boto3
        from botocore.config import Config
        client = boto3.client("s3", region_name="ap-south-1",
            endpoint_url="https://s3.ap-south-1.amazonaws.com",
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
        return client.generate_presigned_url("get_object", Params={"Bucket":os.environ["MEDIA_BUCKET"],
            "Key":"friday/"+slug+".mp4"}, ExpiresIn=expires)
    return "https://shreyo-ghosh.github.io/launchlayer-sales-engine/videos/"+slug+".mp4"


def produce(data, now):
    import boto3
    from studio import render
    existing = {v[0] for v in library(data)}
    preferred, _ = editorial_choice(data,now,"YouTube")
    for topic in sorted(DRILLS,key=lambda t:t!=preferred):
        for index,(hook,exercise,outcome) in enumerate(DRILLS[topic],1):
            slug = {"cloud cost":"cost","containers":"probes","rollback":"rollback"}[topic]+str(index)
            if slug in existing:
                continue
            first, second = exercise.split(". ",1)
            raw = render(topic,[hook,first+".",second,outcome])
            digest = hashlib.sha256(raw).hexdigest()
            boto3.client("s3").put_object(Bucket=os.environ["MEDIA_BUCKET"],Key="friday/"+slug+".mp4",
                                        Body=raw,ContentType="video/mp4",ServerSideEncryption="AES256")
            data.setdefault("renders",[]).append([slug,topic,hook,outcome,digest])
            return {"clip":slug,"bytes":len(raw),"sha256":digest}
    return {"status":"library complete"}


def video_slot(data, now, quota):
    for channel in ("Instagram", "YouTube"):
        posts = [p for p in data["posts"] if p["channel"] == channel]
        if not posts or any(p["state"] != "published" for p in posts):
            continue
        last = max(datetime.fromisoformat(p["at"]) for p in posts)
        due = (last.astimezone(IST)+timedelta(days=7)).replace(hour=19, minute=0, second=0, microsecond=0)
        if due <= now+timedelta(hours=1):
            due = (now+timedelta(days=1)).replace(hour=19, minute=0, second=0, microsecond=0)
        if due > datetime.fromisoformat(quota["scheduleHorizon"]["maxScheduledDate"]) or due >= datetime.fromisoformat(quota["monthlyPosts"]["periodEnd"]):
            continue
        focus = data.get("focus", {}).get(channel)
        signal, _ = editorial_choice(data, now, channel)
        for clip in sorted(library(data), key=lambda entry: entry[1] != signal):
            if (not focus or clip[1] == focus) and not any(p.get("clip") == clip[0] for p in posts):
                return channel, due, clip


def submit_video(data, slot, headers, reserve):
    channel, due, (slug, topic, title, tip, digest) = slot
    url = media_url(slug)
    if hashlib.sha256(read(url)).hexdigest() != digest:
        return "Video checksum failed. Publishing held."
    instagram = channel == "Instagram"
    settings = ({"instagram": {"videoType": "REELS", "shareToFeed": True}} if instagram else
                {"youtube": {"privacy": "public", "title": title, "madeForKids": False}})
    cta = "Save this for your next client handover. Which check do you use?" if instagram else "What would you check next? #Shorts"
    campaign = ("ig-" if instagram else "yt-") + slug
    cta += "\n\nBook a delivery review: https://shreyo-ghosh.github.io/launchlayer-sales-engine/book/#" + campaign
    payload = dict(content=title + "\n\n" + tip + "\n\n" + cta, platforms=[PAGES[channel]],
                   scheduledTime=due.isoformat(), mediaUrls=[url], platformSettings=settings)
    if not reserve("video#" + channel + "#" + slug):
        return channel + " · reconcile the previous video submission before retrying"
    req = urllib.request.Request("https://api.publora.com/api/v1/create-post", json.dumps(payload).encode(),
                                 {**headers, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as response:
        result = json.load(response)
    if not re.fullmatch("[a-f0-9]{24}", result["postGroupId"]) or not result.get("scheduledTime"):
        raise ValueError()
    data["posts"].append(dict(group=result["postGroupId"], channel=channel, state="scheduled",
                              at=result["scheduledTime"], title=title, topic=topic, clip=slug, campaign=campaign))
    return "Submitted " + channel + " · " + title + " · awaiting delivery verification"


def native_short(data, now, reserve, native):
    yt, token = native
    horizon = (now + timedelta(days=7)).isoformat()
    slot = video_slot({"renders":data.get("renders", []),"research":data.get("research", {}), "posts":[p for p in data["posts"] if p["channel"] == "YouTube"],
                       "focus":data.get("focus", {})}, now,
                      {"scheduleHorizon":{"maxScheduledDate":horizon},
                       "monthlyPosts":{"periodEnd":(now+timedelta(days=8)).isoformat()}})
    if not slot:
        return "YouTube has no eligible weekly slot or unused clip."
    _, due, (slug, topic, title, tip, digest) = slot
    media = read(media_url(slug))
    if hashlib.sha256(media).hexdigest() != digest:
        return "YouTube held for video integrity review."
    if not reserve("video#YouTube#" + slug):
        return "Verify previous upload in YouTube Studio before retrying."
    campaign = "yt-" + slug
    link = "https://shreyo-ghosh.github.io/launchlayer-sales-engine/book/#" + campaign
    video = yt.upload(token, title, tip + "\n\nWhat would you check next? #Shorts\nBook a delivery review: " + link, due, media)
    data["posts"].append(dict(channel="YouTube", group="youtube:"+video, posted_id=video,
                              provider="youtube", campaign=campaign, title=title, topic=topic, clip=slug,
                              at=due.isoformat(), state="scheduled"))
    return "YouTube direct upload accepted. Awaiting public delivery check."


DRILLS = {
        "cloud cost": [
            ("A new client doubled traffic. Did serving each order get cheaper?",
             "Filter the workload in Cost Explorer. Divide its cost by successful orders for each of two full weeks. Keep shared costs and refunds consistent.",
             "Report both total spend and cost per successful order."),
            ("A customer left last month. Why is their environment still on the invoice?",
             "Filter by the customer allocation tag if it was active. Check the untagged remainder separately. Ask the service owner which resources must stay for retention.",
             "Give each remaining charge an owner and a review date."),
            ("Your agency quoted a flat hosting fee. What happens when the client launches in another region?",
             "Group the last full month by region and filter by service. Separate regional infrastructure from shared charges before estimating the second deployment.",
             "Show the client which costs scale with traffic and which recur even when idle.")],
        "containers": [
            ("A database outage just restarted every API pod. What did the health check actually measure?",
             "In staging, interrupt the database connection. Watch readiness, restart counts and request errors. Check whether restarting the process can actually fix that dependency.",
             "Document which failures should stop traffic and which require a restart."),
            ("A rollout looks healthy until the first paying customer signs in.",
             "Compare the readiness check with a synthetic login using a test account. Trace the steps that the probe skips. Keep credentials and customer data out of the probe.",
             "Record which failures the release smoke test must catch."),
            ("Why does a cold start fail only on the smallest worker nodes?",
             "Measure the time from container start to the first successful startup probe on each node size. Compare it with the configured failure threshold and probe interval.",
             "Test the slowest observed startup before choosing a new threshold.")],
        "rollback": [
            ("Your deployment stopped halfway. Can the two versions talk to each other?",
             "Run both versions in staging. Send a test request across the version boundary in each direction. Check response fields and error handling.",
             "Save the failing request as a regression test before expanding the rollout."),
            ("The release is reversible. Is the configuration change reversible too?",
             "Pair the previous build with the proposed configuration in staging. Check renamed settings and missing defaults. Keep secret values out of the test report.",
             "Record the compatible configuration version beside each build."),
            ("The release owner is offline. Can the next engineer restore service?",
             "Hand a teammate the staging runbook without coaching them. Start the clock at the first alert and stop only after a test customer can complete the affected task.",
             "Turn the first ambiguous instruction into a concrete verification step.")]
    }


def linkedin_copy(data, now):
    posts = [p for p in data["posts"] if p["channel"] == "LinkedIn"]
    choices = [
        ("cloud cost", "Your client asks why their AWS bill jumped. Before suggesting smaller instances, open Cost Explorer.\n\nCompare the same number of days. Group by service, then region. Check whether usage grew or a discount expired. Those answers lead to different fixes.\n\nWhich line item is hardest to explain to your client?"),
        ("containers", "Your container is running. The checkout page still times out.\n\nIn staging, trace one slow request from the load balancer to the application. Compare its duration with a database call. Then check whether the readiness probe reflects the failure you just observed.\n\nWhere does your team lose visibility between the browser and the database?"),
        ("rollback", "A release checklist says ‘roll back if needed’. Who decides what needed means?\n\nBefore the next client launch, agree on a measurable stop signal, name the decision maker and rehearse restoring the previous version in staging. Check database compatibility separately.\n\nWhat would stop your agency from reversing a release today?")]
    choices.extend([
        ("cloud cost", "Which resources should disappear when a client demo ends?\n\nGive temporary environments an owner and an expiry date. At handover, review load balancers, databases and retained snapshots together. Confirm retention requirements before removing anything.\n\nWho signs off on the final inventory?"),
        ("containers", "How would you tell a slow startup from a broken deployment?\n\nCompare container start times with the first successful readiness checks. A startup probe can allow initialization to finish before liveness checks begin. Test the timing in staging.\n\nWhich dependency takes longest to become ready?"),
        ("rollback", "Can yesterday’s application read today’s database schema?\n\nTest the previous application version against the proposed schema in staging. Separate adding a new field from dropping the old one. Record the last point where reverting the application is safe.\n\nWho owns that compatibility check on your team?")])
    for topic, _, url in TOPICS:
        for hook, exercise, outcome in DRILLS[topic]:
            choices.append((topic, f"{hook}\n\nTry this with your team. {exercise}\n\n{outcome}\n\nFurther reading: {url}"))
    used = {p.get("title","")[:90] for p in posts}
    focus = data.get("focus", {}).get("LinkedIn")
    available = [(t, body) for t, body in choices if body[:90] not in used and (not focus or t == focus)]
    preferred, _ = editorial_choice(data, now)
    selected = next((x for x in available if x[0] == preferred), available[0] if available else None)
    return selected, len(available)


def replenish(data, now, key, reserve, native=None, ig=None):
    if not key:
        return "Publishing paused. No provider connection."
    headers = {"x-publora-key": key}
    ctx = json.loads(read("https://api.publora.com/api/v1/account-context", headers))["context"]
    q = ctx["quotas"]
    monthly, slots = q["monthlyPosts"]["remaining"], q["scheduledPosts"]["remaining"]
    summary = f"Publora · {monthly} monthly posts left · {slots} schedule slots free"
    if monthly <= 0:
        if monthly == 0 and ig and ctx.get("plan", {}).get("key") == "starter":
            module, token, actor = ig
            outcome = module.reel(data, now, reserve, token, actor, sorted(library(data), key=lambda clip: clip[1] != editorial_choice(data, now, "Instagram")[0]), read, media_url)
            if outcome:
                return summary + " ? " + outcome
        if monthly == 0 and native and ctx.get("plan", {}).get("key") == "starter":
            return summary + " · " + native_short(data, now, reserve, native)
        return summary + " · AWS draft backlog only. Native credentials required. Reset " + q["monthlyPosts"]["resetAt"]
    if slots <= 0 or not ctx["features"]["publishing"] or ctx["plan"]["key"] != "starter":
        return summary
    slot = video_slot({**data, "posts":[p for p in data["posts"] if p["channel"] != "Instagram" or not data.get("reel_container")]}, now, q)
    if slot:
        return submit_video(data, slot, headers, reserve)
    posts = [p for p in data["posts"] if p["channel"] == "LinkedIn"]
    if not posts or any(p["state"] != "published" for p in posts):
        return summary
    last = max(datetime.fromisoformat(p["at"]) for p in posts)
    due = (last + timedelta(days=7)).astimezone(IST).replace(hour=10, minute=0, second=0, microsecond=0)
    if due <= now + timedelta(hours=1):
        due = (now + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    if due > datetime.fromisoformat(q["scheduleHorizon"]["maxScheduledDate"]) or due >= datetime.fromisoformat(q["monthlyPosts"]["periodEnd"]):
        return summary + " · waiting for schedule window"
    selected, remaining = linkedin_copy(data, now)
    if not selected:
        return summary + " ? no unused copy for the current focus"
    topic, body = selected
    campaign = "li-" + due.strftime("%Y%m%d") + "-" + topic.replace(" ", "-")
    body += "\n\nBring one deployment problem to a 30-minute call with LaunchLayer. Book here: "
    body += "https://calendly.com/launchlayer-techh/30min?utm_source=linkedin&utm_medium=organic_social&utm_campaign=delivery_review&utm_content=" + campaign
    if not reserve(last.isoformat()):
        return summary + " · previous submission pending reconciliation"
    payload = dict(content=body, platforms=[PAGES["LinkedIn"]], scheduledTime=due.isoformat())
    req = urllib.request.Request("https://api.publora.com/api/v1/create-post", json.dumps(payload).encode(),
                                 {**headers, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as response:
        result = json.load(response)
    if not re.fullmatch("[a-f0-9]{24}", result["postGroupId"]) or not result.get("scheduledTime"):
        raise ValueError()
    data["posts"].append(dict(group=result["postGroupId"], channel="LinkedIn", state="scheduled",
                              at=result["scheduledTime"], title=body[:110], topic=topic, campaign=campaign))
    return "Submitted LinkedIn " + topic + " · verify delivery on next pass"


def sales_review(posts, token, now):
    from decimal import Decimal
    def request(path, body=None):
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + token}
        req = urllib.request.Request("https://api.hubapi.com/" + path, json.dumps(body).encode() if body else None, headers)
        with urllib.request.urlopen(req, timeout=3) as response:
            return json.load(response)
    info = request("account-info/v3/details")
    if hashlib.sha256(str(info["portalId"]).encode()).hexdigest() != "fd2dfa0313a6823926322bf3da8ec00bfbaad7972ca47e14de9235b7064f0bc9":
        raise ValueError("Unexpected CRM account")
    query = {"filterGroups": [{"filters": [{"propertyName": "hs_is_closed_won", "operator": "EQ", "value": "true"}]}],
             "properties": ["description", "amount", "deal_currency_code", "closedate"], "limit": 100}
    result = request("crm/v3/objects/deals/search", query)
    if result["total"] != len(result["results"]):
        raise ValueError("Partial sales data")
    tracked = {p["campaign"]: p for p in posts if p.get("campaign") and p["state"] == "published"}
    wins = dict.fromkeys(tracked, 0)
    totals = {}
    for row in result["results"]:
        fields = row["properties"]
        tags = set(re.findall(r"\[FRIDAY:([a-z0-9-]+)\]", fields.get("description") or ""))
        if len(tags) != 1 or not fields.get("closedate"):
            continue
        tag = tags.pop()
        if tag not in tracked or not datetime.fromisoformat(tracked[tag]["at"]) <= datetime.fromisoformat(fields["closedate"]) <= now:
            continue
        wins[tag] += 1
        currency = fields.get("deal_currency_code") or ""
        if re.fullmatch("[A-Z]{3}", currency) and fields.get("amount"):
            amount = Decimal(fields["amount"])
            if amount.is_finite() and amount >= 0:
                totals[currency] = totals.get(currency, Decimal(0)) + amount
    for tag, p in tracked.items():
        p["latest"] = dict(p.get("latest") or {}, wins=wins[tag], wins_at=now.isoformat())
        p["latest"].setdefault("captured", now.isoformat())
    values = ", ".join(f"{c} {n:,.2f}" for c, n in sorted(totals.items())) or "no attributed amounts with currency"
    return f"HubSpot · {result['total']} closed won · {sum(wins.values())} attributed · {values}"


def bookings(posts, token, now):
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json",
               "User-Agent": "LaunchLayer-FRIDAY/1.0 (launchlayer.techh@gmail.com)"}
    def fetch(path):
        return json.loads(read("https://api.calendly.com/" + path, headers))
    user = fetch("users/me")["resource"]
    if user["scheduling_url"].rstrip("/") != "https://calendly.com/launchlayer-techh":
        raise ValueError("Unexpected calendar")
    tracked = {p["campaign"]: p for p in posts if p.get("campaign") and p["state"] == "published"
               and p["channel"] in PAGES and timedelta(0) <= now - datetime.fromisoformat(p["at"]) <= timedelta(days=30)}
    counts = dict.fromkeys(tracked, 0)
    early = dict.fromkeys(tracked, 0)
    start = (now - timedelta(days=30)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    events = fetch("scheduled_events?" + urlencode(dict(user=user["uri"], min_start_time=start, status="active", count=100)))
    if events["pagination"].get("next_page") or len(events["collection"]) > 4:
        raise ValueError("Incomplete calendar window")
    for event in events["collection"] if tracked else []:
        uid = event["uri"].split("/")[-1]
        if not re.fullmatch("[a-zA-Z0-9-]+", uid):
            raise ValueError()
        guests = fetch("scheduled_events/" + uid + "/invitees?status=active&count=100")
        if guests["pagination"].get("next_page"):
            raise ValueError()
        for guest in guests["collection"]:
            tags = guest.get("tracking") or {}
            code = tags.get("utm_content")
            if (code in tracked and tags.get("utm_source") == tracked[code]["channel"].lower()
                    and tags.get("utm_campaign") == "delivery_review"
                    and tags.get("utm_medium") == "organic_social"
                    and datetime.fromisoformat(guest["created_at"]) >= datetime.fromisoformat(tracked[code]["at"])):
                counts[code] += 1
                if datetime.fromisoformat(guest["created_at"]) < datetime.fromisoformat(tracked[code]["at"]) + timedelta(hours=72):
                    early[code] += 1
    for code, post in tracked.items():
        if now >= datetime.fromisoformat(post["at"]) + timedelta(hours=72):
            post["booking_window"] = dict(count=early[code], checked=now.isoformat())
        post["latest"] = dict(post.get("latest") or {}, bookings=counts[code], bookings_at=now.isoformat())
        post["latest"].setdefault("captured", now.isoformat())
    return f"Calendly · {len(events['collection'])} active meetings starting since {start[:10]} · {sum(counts.values())} tagged bookings across {len(tracked)} eligible posts"


def youtube_review(posts, now):
    channel = PAGES["YouTube"].removeprefix("youtube-")
    root = ET.fromstring(read("https://www.youtube.com/feeds/videos.xml?channel_id=" + channel))
    counts = {}
    for item in root.findall("{*}entry"):
        stats = item.find(".//{*}statistics")
        if item.findtext("{*}channelId") == channel and stats is not None and stats.get("views","").isdigit():
            counts[item.findtext("{*}videoId")] = int(stats.get("views"))
    results = []
    for p in posts:
        if p["channel"] != "YouTube" or p["state"] != "published" or p.get("posted_id") not in counts:
            continue
        views = counts[p["posted_id"]]
        samples = p.setdefault("view_history", {})
        samples[now.date().isoformat()] = views
        previous = samples.get((now.date()-timedelta(days=1)).isoformat())
        p["view_history"] = dict(sorted(samples.items())[-8:])
        p["latest"] = dict(p.get("latest") or {}, views=views, captured=now.isoformat())
        change = "baseline" if previous is None else f"{views-previous:+d} since yesterday's last sample"
        age = (now - datetime.fromisoformat(p["at"])).total_seconds()/3600
        for h in (24, 48, 72):
            if h <= age < h+12:
                checkpoints = p.setdefault("checkpoints", {})
                if not isinstance(checkpoints.get(str(h)), dict):
                    checkpoints[str(h)] = {"views": views, "captured": now.isoformat()}
        p["next_test"] = "Keep the topic fixed. Open the next Short with the failure symptom and compare views at 72 hours."
        results.append(f'{p["title"]} · {views} public views ({change})')
    return results


def reconcile(posts, key, videos=VIDEOS):
    inventory = json.loads(read("https://api.publora.com/api/v1/list-posts?limit=100",
                                {"x-publora-key": key}))
    if not inventory["success"] or inventory["pagination"]["hasNextPage"]:
        raise ValueError("Incomplete queue")
    known = {p["group"]: p for p in posts}
    channels = {v: k for k, v in PAGES.items()}
    seen = set()
    recovered = []
    for row in inventory["posts"]:
        group = row["postGroupId"]
        targets = [p["platformId"] for p in row["platforms"]]
        if row["status"] == "draft" or not set(targets).intersection(channels):
            continue
        if len(targets) != 1 or group in seen or not re.fullmatch("[a-f0-9]{24}", group):
            raise ValueError("Ambiguous delivery")
        seen.add(group)
        channel = channels[targets[0]]
        if group in known:
            if known[group]["channel"] != channel:
                raise ValueError("Target changed")
            if known[group]["state"] == "published" and row["status"] != "published":
                raise ValueError("Delivery conflict")
            if row["status"] == "scheduled":
                known[group]["at"] = datetime.fromisoformat(row["scheduledTime"]).isoformat()
            continue
        if row["status"] not in ("scheduled", "published", "failed"):
            raise ValueError("Unresolved provider state")
        content = row.get("content") or ""
        extra = {}
        if channel == "LinkedIn":
            match = re.search(r"utm_content=(li-\d{8}-(cloud-cost|rollback|containers))$", content)
            if match:
                extra.update(campaign=match[1], topic=match[2].replace("-", " "))
        else:
            for slug, topic, title, tip, _ in videos:
                if content.startswith(title + "\n\n" + tip):
                    extra.update(clip=slug, topic=topic)
                    tag = ("ig-" if channel == "Instagram" else "yt-") + slug
                    if "/launchlayer-sales-engine/book/#" + tag in content:
                        extra["campaign"] = tag
        recovered.append(dict(group=group, channel=channel, state="scheduled",
                              at=datetime.fromisoformat(row["scheduledTime"] or row["createdAt"]).isoformat(),
                              title=content[:110], **extra))
    if any(p.get("provider") not in ("youtube", "instagram") and p["group"] not in seen and p["state"] != "published" for p in posts):
        raise ValueError("Pending record missing")
    posts.extend(recovered)
    return f"Queue verified · {len(seen)} business posts · {len(recovered)} recovered"


def review(data, now, key, reserve=None, native=None, ig=None):
    today = now.date().isoformat()
    lines = [now.strftime("%d %b %Y · %H:%M IST"), "Research · AWS engineering and cloud cost blogs"]
    data["research"] = research(now)
    for topic, source in data["research"].items():
        lines.append(f"{topic} · {source['date']} · {source['title']}\n{source['url']}")
    if not data["research"]:
        lines.append("No recent matching sources. Using reference library.")
    ready = True
    if reserve and key:
        try:
            lines.insert(1, reconcile(data["posts"], key, library(data)))
        except Exception:
            ready = False
            lines.insert(1, "Publishing held · provider inventory could not be reconciled")
    for p in data["posts"]:
        if p.get("provider") == "instagram":
            pass
        elif p.get("provider") == "youtube" and p["state"] != "published":
            try:
                yt, token = native
                p["state"], _ = yt.video_status(token, p["posted_id"])
                p["verified"] = now.isoformat()
            except Exception:
                lines.append("Verify direct delivery in YouTube Studio.")
        elif p["state"] in ("scheduled", "failed") and key:
            try:
                p["state"] = delivery(p, key)
                p["verified"] = now.isoformat()
            except Exception:
                lines.append(p["channel"] + " · delivery verification unavailable")
        p["delivery_check_due"] = p["state"] == "scheduled" and datetime.fromisoformat(p["at"]) <= now
    try:
        observations = youtube_review(data["posts"], now)
        lines.extend(["YouTube public feed", *(observations or ["No matching published video."])])
    except Exception:
        lines.append("YouTube feed unavailable. Previous observations retained.")
    if not key:
        lines.append("Publora key unavailable. Queue is last known only.")
    if data.get("instagram_status"):
        lines.insert(1, data["instagram_status"])
    if data.get("community"):
        lines.insert(1, data["community"])
    if data.get("calendar"):
        lines.insert(1, data["calendar"])
    if data.get("sales"):
        lines.insert(1, data["sales"])
    for order in data["orders"]:
        if order["status"] != "queued":
            continue
        topic = next((t for t, _, _ in TOPICS if t in order["message"].lower()), None)
        if order["message"].strip().lower() == "focus auto":
            for channel in PAGES:
                if order["channel"] in (channel, "All channels"):
                    data.setdefault("focus", {}).pop(channel, None)
            order.update(status="done", outcome="Automatic topic selection restored")
        elif topic and order["message"].lower().strip() == "focus " + topic:
            for channel in PAGES:
                if order["channel"] in (channel, "All channels"):
                    data.setdefault("focus", {})[channel] = topic
            order.update(status="done", outcome="Editorial focus set to " + topic)
        else:
            order.update(status="blocked", outcome="Supported commands: focus auto, focus rollback, focus containers, focus cloud cost.")
    if reserve and ready:
        try:
            lines.insert(1, replenish(data, now, key, reserve, native, ig))
        except Exception:
            lines.insert(1, "Check provider queue before retrying. Capacity or submission unconfirmed.")
    for i, channel in enumerate(PAGES):
        posts = [p for p in data["posts"] if p["channel"] == channel]
        lines.append("\n" + channel)
        for p in posts:
            lines.append(("Verification due" if p.get("delivery_check_due") else p["state"]) + " · " + p["title"])
        preferred, decision = editorial_choice(data, now, channel)
        lines.append(decision)
        if channel == "LinkedIn":
            selection, count = linkedin_copy(data, now)
            lines.append(f"{count} unused LinkedIn scripts available under current focus.")
            if selection:
                lines.extend(["Next candidate ? " + selection[0], selection[1], "The tagged booking link is added at scheduling."])
            else:
                lines.append("Publishing held until fresh copy or a different focus is available.")
            continue
        remaining = [v for v in library(data) if not any(p.get("clip") == v[0] for p in posts)
                     and data.get("focus", {}).get(channel, v[1]) == v[1]]
        lines.append(f"{len(remaining)} unused videos available under current focus.")
        topic, tip, url = next((item for item in TOPICS if item[0] == preferred), TOPICS[(now.toordinal()+i) % len(TOPICS)])
        hook = ["Agency delivery leads, what would you check before the next client handover?",
                "Save this production check for your next deployment.",
                "Pause before the reveal. What would you check first?"][i]
        lines.extend(["Next draft · " + topic, hook + " " + tip + " What is blocking your team?", url,
                      "Test the opening question. Compare qualified inquiries at 72 hours." if not preferred else "Selected focus · " + topic])
    lines.append("\nUnmeasured engagement and revenue are unknown. Draft suggestions are separate from the publishing queue.")
    data.update(journal="\n".join(lines), status="AWS · reviewed " + now.strftime("%d %b %H:%M IST"))
    data.setdefault("history", {})[today] = data["journal"]
    data["history"] = dict(sorted(data["history"].items())[-7:])


def reply(status, value):
    return {"statusCode": status, "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(value, ensure_ascii=False)}


def budget_summary(budget, now):
    from decimal import Decimal
    spend = budget["CalculatedSpend"]
    def money(item):
        if item["Unit"] != "USD":
            raise ValueError("Unexpected billing currency")
        return Decimal(item["Amount"])
    actual = money(spend["ActualSpend"])
    limit = money(budget["BudgetLimit"])
    forecast = money(spend["ForecastedSpend"]) if spend.get("ForecastedSpend") else None
    outlook = f"${forecast:.2f}" if forecast is not None else "unavailable"
    flag = " · Review spend" if max(actual, forecast or actual) >= limit * Decimal("0.8") else ""
    return (f"{now:%b %Y} · Account spend ${actual:.2f} · Forecast {outlook} · Alert ${limit:.2f}{flag}"
            f" · Checked {now:%d %b %H:%M} IST. Billing data can lag.")


def device_key(token):
    digest = hmac.new(os.environ["ACCESS_HASH"].encode(), token.encode(), "sha256").hexdigest()
    return {"pk": "friday#device#" + digest}


def handler(event, context):
    import boto3
    now = datetime.now(IST)
    http = "requestContext" in event
    table = boto3.resource("dynamodb").Table(os.environ["TABLE"])
    if http:
        token = event.get("headers", {}).get("authorization", "").removeprefix("Bearer ")
        master = hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), os.environ["ACCESS_HASH"])
        if not master and (not re.fullmatch(r"fd1_[A-Za-z0-9_-]{43}", token) or
                           table.get_item(Key=device_key(token), ConsistentRead=True)
                           .get("Item", {}).get("expires", 0) <= now.timestamp()):
            return reply(401, {})
        try:
            event = json.loads(event["body"])
            if isinstance(event, dict) and event.get("action") == "remember":
                if not master:
                    return reply(403, {})
                device = "fd1_" + secrets.token_urlsafe(32)
                expires = int((now + timedelta(days=30)).timestamp())
                table.put_item(Item=dict(device_key(device), expires=expires))
                return reply(200, {"token": device, "expires": expires})
            if isinstance(event, dict) and event.get("action") == "forget" and not master:
                table.put_item(Item=dict(device_key(token), expires=0))
                return reply(200, {})
            if not isinstance(event, dict) or event.get("action") not in ("status", "queue", "cancel", "preview", "ask"):
                return reply(400, {})
        except (ValueError, KeyError, TypeError):
            return reply(400, {})
    item = table.get_item(Key={"pk": "friday#manager"}, ConsistentRead=True).get("Item", {})
    rev = int(item.get("rev", 0))
    data = json.loads(item.get("data", '{"posts":[],"orders":[],"journal":"","status":"Waiting for review"}'))
    action = event["action"]
    if action == "gemini_week" and not http:
        import gemini_week
        return reply(*gemini_week.prepare(table, now, boto3))
    if action == "ask" and http:
        import friday_voice
        return reply(*friday_voice.ask(event, data, TEAM, table, now, context, boto3))
    if action == "status":
        batch = table.get_item(Key={"pk":"friday#drafts#2026-12-07"}, ConsistentRead=True).get("Item", {})
        if batch.get("drafts"):
            data["geminiWeek"] = json.loads(batch["drafts"])
        return reply(200, dict(data, team=TEAM))
    if action == "preview" and http:
        clip = next((v for v in library(data) if v[0] == event.get("clip")), None)
        if not clip:
            return reply(404, {})
        return reply(200, {"url": media_url(clip[0], 300), "digest":clip[4]})
    if action == "render" and not http:
        result = produce(data, now)
        data["studio"] = result
    elif action == "seed" and not http and not data["posts"]:
        data["posts"] = event["posts"]
    elif action == "review" and not http:
        try:
            key = boto3.client("ssm").get_parameter(Name="/launchlayer/publora/secure-key", WithDecryption=True)["Parameter"]["Value"]
        except Exception:
            key = None
        def reserve(previous):
            try:
                prefix = "friday#" if previous.startswith(("video#", "reply#")) else "friday#linkedin#"
                table.put_item(Item={"pk": prefix + previous, "at": now.isoformat()},
                               ConditionExpression="attribute_not_exists(pk)")
                return True
            except Exception:
                return False
        try:
            param = boto3.client("ssm").get_parameter(Name="/launchlayer/calendly/read-token", WithDecryption=True)["Parameter"]
            if param["Type"] != "SecureString":
                raise ValueError()
            data["calendar"] = bookings(data["posts"], param["Value"], now)
        except Exception:
            data["calendar"] = "Calendly sync unavailable. Earlier booking counts may be stale."
        try:
            crm = boto3.client("ssm").get_parameter(Name="/launchlayer/hubspot/deals-read", WithDecryption=True)["Parameter"]
            if crm["Type"] != "SecureString":
                raise ValueError()
            data["sales"] = sales_review(data["posts"], crm["Value"], now)
        except Exception:
            data["sales"] = "HubSpot unavailable · previous win counts may be stale"
        try:
            client = boto3.client("budgets", region_name="us-east-1")
            budget = client.describe_budget(AccountId=context.invoked_function_arn.split(":")[4],
                                            BudgetName="launchlayer-sales-dev-monthly")["Budget"]
            data["budget"] = budget_summary(budget, now)
        except Exception:
            data["budget"] = "AWS billing figures unavailable. Check AWS Budgets."
        native = None
        try:
            import youtube
            yt = boto3.client("ssm").get_parameter(Name="/launchlayer/youtube/oauth", WithDecryption=True)["Parameter"]
            if yt["Type"] != "SecureString" or context.get_remaining_time_in_millis() < 31000:
                raise ValueError()
            config = json.loads(yt["Value"])
            native = (youtube, youtube.authorize(config))
            data["community"] = youtube.community(data["posts"], config, reserve, native[1])
            current = [p for p in data["posts"] if p["channel"] == "YouTube" and p["state"] == "published" and p.get("posted_id")]
            if current:
                p = max(current, key=lambda x:x["at"])
                state, metrics = youtube.video_status(native[1], p["posted_id"])
                if state == "published" and metrics:
                    p["latest"] = {**(p.get("latest") or {}), **metrics, "captured":now.isoformat()}
                    data["community"] += " · Latest video " + ", ".join(f"{v} {k}" for k,v in metrics.items())
        except Exception:
            data["community"] = "YouTube comments unavailable. Check authorization and Studio for pending replies."
        ig = None
        try:
            # Instagram replies and Reels belong to the Avengers; the legacy manager stays off unless explicitly enabled.
            if os.environ.get("LEGACY_INSTAGRAM_ENABLED") != "true":
                raise PermissionError()
            import instagram, youtube
            param = boto3.client("ssm").get_parameter(Name="/launchlayer/instagram/access-token", WithDecryption=True)["Parameter"]
            if param["Type"] != "SecureString" or context.get_remaining_time_in_millis() < 45000:
                raise ValueError()
            token = param["Value"]
            actor = instagram.verify(token)
            ig = (instagram, token, actor)
            data["instagram_status"] = instagram.observe(token, actor, data["posts"], now, reserve, youtube.answer)
        except PermissionError:
            ig = None
            data["instagram_status"] = "Instagram is handled by the Avengers. Legacy Instagram replies and Reels are off."
        except Exception:
            data["instagram_status"] = "Instagram native review unavailable. Check Meta access."
        if (os.environ.get("MEDIA_BUCKET") and now.hour == 8 and now.weekday() == 0
                and data.get("render_day") != now.date().isoformat() and context.get_remaining_time_in_millis() > 85000):
            try:
                data["studio"] = produce(data, now)
                data["render_day"] = now.date().isoformat()
            except Exception:
                data["studio"] = {"status":"Render failed. Existing clips retained."}
        review(data, now, key, reserve, native, ig)
    elif action == "queue":
        msg = event.get("message")
        if (not isinstance(msg, str) or not 0 < len(msg.strip()) <= 1000 or event.get("agent") not in [r[0] for r in TEAM]
                or event.get("channel") not in [*PAGES, "All channels"]):
            return reply(400, {})
        if len([o for o in data["orders"] if o["status"] == "queued"]) >= 20:
            return reply(409, {})
        data["orders"].insert(0, dict(id=rev+1, channel=event["channel"], message=msg.strip(), agent=event["agent"],
                                      status="queued", created=now.isoformat()))
        data["orders"] = data["orders"][:50]
    elif action == "cancel":
        order = next((o for o in data["orders"] if o["id"] == event.get("id") and o["status"] == "queued"), None)
        if not order:
            return reply(409, {})
        order["status"] = "cancelled"
    else:
        return reply(400, {})
    table.put_item(Item={"pk": "friday#manager", "rev": rev+1, "data": json.dumps(data, ensure_ascii=False)},
                   ConditionExpression="attribute_not_exists(pk) OR rev = :old", ExpressionAttributeValues={":old": rev})
    return reply(200, result if action == "render" else {"revision": rev+1})
