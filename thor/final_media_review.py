"""Offline THOR final-media evidence collector. Never uploads or approves publication."""
import argparse
import hashlib
import json
import math
import re
import subprocess
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

PROFILES={
    "short":{"size":(1080,1920),"seconds":(15,60)},
    "reel":{"size":(1080,1920),"seconds":(15,90)},
    "flagship":{"size":(1920,1080),"seconds":(60,900)},
}
RUBRIC={"opening":20,"technical_accuracy":20,"educational_value":15,"visual_quality":15,
        "audio_and_narration":10,"audience_relevance":10,"title_thumbnail_alignment":10}
OPENING=("specificity","curiosity","visible_proof","truthfulness","audience_fit")
CRITICAL=("fabricated_evidence","material_technical_error","unintelligible_audio",
          "unreadable_required_text","undisclosed_synthetic_media","rights_or_privacy_issue")
MAX_BYTES=512*1024*1024


def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):h.update(block)
    return h.hexdigest()


def run(args,timeout=180):
    try:
        return subprocess.run(args,capture_output=True,check=True,timeout=timeout,text=True,errors="replace")
    except (OSError,subprocess.SubprocessError) as exc:
        raise ValueError("media tool failed: "+type(exc).__name__) from None


def finite(value):
    try:v=float(value)
    except (ValueError,TypeError):return None
    return v if math.isfinite(v) else None


def inspect(path,profile):
    if profile not in PROFILES:raise ValueError("unknown profile")
    path=Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower()!=".mp4" or not 0<path.stat().st_size<=MAX_BYTES:
        raise ValueError("bounded local MP4 required")
    before=sha(path)
    info=json.loads(run(["ffprobe","-v","error","-protocol_whitelist","file,pipe","-show_streams",
                         "-show_format","-of","json",str(path)],30).stdout)
    video=[s for s in info.get("streams",[]) if s.get("codec_type")=="video" and not (s.get("disposition") or {}).get("attached_pic")]
    audio=[s for s in info.get("streams",[]) if s.get("codec_type")=="audio"]
    dur=finite((info.get("format") or {}).get("duration"))
    if len(video)!=1 or len(audio)!=1 or dur is None or not 0<dur<=900:
        raise ValueError("one video, one audio and bounded duration required")
    v,a=video[0],audio[0]
    try:fps=float(Fraction(v.get("avg_frame_rate","0")))
    except (ValueError,ZeroDivisionError):fps=0
    # Decode the full exact file and measure input loudness. A machine cannot certify intelligibility.
    decoded=run(["ffmpeg","-nostdin","-hide_banner","-v","info","-xerror","-protocol_whitelist","file,pipe",
                 "-i",str(path),"-map","0:"+str(v["index"]),"-map","0:"+str(a["index"]),
                 "-vf","blackdetect=d=0.5:pix_th=0.10:pic_th=0.98",
                 "-af","loudnorm=I=-14:TP=-1:LRA=11:print_format=json","-f","null","-"],900)
    blocks=re.findall(r'\{[^{}]*"input_i"[^{}]*\}',decoded.stderr,re.S)
    loud=json.loads(blocks[-1]) if blocks else {}
    integrated,peak=finite(loud.get("input_i")),finite(loud.get("input_tp"))
    black=[]
    for start,end,length in re.findall(r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)",decoded.stderr):
        black.append({"start":float(start),"end":float(end),"duration":float(length)})
    if sha(path)!=before:raise ValueError("media changed during inspection")
    lo,hi=PROFILES[profile]["seconds"]
    vd,ad=finite(v.get("duration")),finite(a.get("duration"))
    facts={"duration_seconds":dur,"width":v.get("width"),"height":v.get("height"),"fps":fps,
           "video_codec":v.get("codec_name"),"audio_codec":a.get("codec_name"),
           "audio_sample_rate":a.get("sample_rate"),"audio_channels":a.get("channels"),
           "video_duration":vd,"audio_duration":ad,"integrated_lufs":integrated,"true_peak_dbtp":peak,
           "black_intervals":black[:50],"decode_verified":True}
    checks={"resolution":(facts["width"],facts["height"])==PROFILES[profile]["size"],
            "duration":lo<=dur<=hi,"frame_rate":24<=fps<=60,
            "codecs":v.get("codec_name")=="h264" and a.get("codec_name")=="aac",
            "audio_format":a.get("sample_rate")=="48000" and a.get("channels")==2,
            "audio_loudness":integrated is not None and -17<=integrated<=-11,
            "true_peak":peak is not None and peak<=-1,
            "stream_coverage":vd is not None and ad is not None and abs(vd-dur)<=0.5 and abs(ad-dur)<=0.5}
    return {"schema":1,"profile":profile,"media_sha256":before,"observed_at":datetime.now(timezone.utc).isoformat(),
            "facts":facts,"checks":checks,"machine_pass":all(checks.values()),
            "warnings":["Review black intervals in context. Static/black visual detection does not establish educational or creative quality."] if black else [],
            "state":"HUMAN_REVIEW_REQUIRED","publication_authorized":False}


def assess(packet,review):
    """Assess a reviewer-supplied checklist; identity/independence still needs verification."""
    if not isinstance(review,dict) or review.get("media_sha256")!=packet["media_sha256"] or review.get("profile")!=packet["profile"]:
        raise ValueError("review does not bind exact media and profile")
    if review.get("reviewer")!="THOR" or review.get("full_playback_reviewed") is not True:
        raise ValueError("independent full playback checklist required")
    checks=review.get("critical_defects")
    if not isinstance(checks,dict) or set(checks)!=set(CRITICAL) or any(type(x) is not bool for x in checks.values()):
        raise ValueError("explicit critical defect checklist required")
    scores=review.get("scores");opening=review.get("opening_scores");notes=review.get("evidence")
    if not isinstance(scores,dict) or set(scores)!=set(RUBRIC) or any(type(scores[k]) is not int or not 0<=scores[k]<=RUBRIC[k] for k in RUBRIC):
        raise ValueError("invalid final rubric")
    if not isinstance(opening,dict) or set(opening)!=set(OPENING) or any(type(opening[k]) is not int or not 0<=opening[k]<=4 for k in OPENING):
        raise ValueError("invalid opening rubric")
    if scores["opening"]!=sum(opening.values()):raise ValueError("opening rubric mismatch")
    if not isinstance(notes,dict) or set(notes)!=set(RUBRIC):raise ValueError("every dimension needs evidence")
    duration=packet["facts"]["duration_seconds"]
    for key,items in notes.items():
        if not isinstance(items,list) or not 1<=len(items)<=5:raise ValueError("bounded evidence list required")
        for item in items:
            if not isinstance(item,dict):raise ValueError("invalid evidence")
            at=item.get("at_seconds");note=item.get("note")
            if type(at) not in (int,float) or not math.isfinite(at) or not 0<=at<=duration or not isinstance(note,str) or not 12<=len(note.strip())<=1000:
                raise ValueError("timestamped evidence required")
            if key=="opening" and at>3:raise ValueError("opening evidence must cover first three seconds")
    total=sum(scores.values())
    # A high aggregate must not conceal weak packaging or visual execution.
    # These are reviewer-supplied scores, not automatic creative approval.
    creative_floor={"visual_quality":14,"title_thumbnail_alignment":9}
    unmet=[key for key,minimum in creative_floor.items() if scores[key]<minimum]
    experiment=review.get("experiment")
    conformance=None
    if experiment is not None:
        if not isinstance(experiment,dict) or set(experiment)!={"brief_sha256","topic","variable","baseline_video_id"} or experiment["variable"] not in ("Opening hook","Pacing","Format","CTA"):
            raise ValueError("invalid experiment contract")
        evidence=review.get("experiment_evidence")
        if not isinstance(evidence,dict) or set(evidence)!={"conforms","at_seconds","note"} or type(evidence["conforms"]) is not bool:
            raise ValueError("experiment conformance needs an explicit independent playback assessment")
        at=evidence["at_seconds"]; note=evidence["note"]
        if type(at) not in (int,float) or not math.isfinite(at) or not 0<=at<=duration or (experiment["variable"]=="Opening hook" and at>3) or not isinstance(note,str) or not 12<=len(note.strip())<=500:
            raise ValueError("timestamped experiment evidence required")
        conformance={"experiment_sha256":hashlib.sha256(json.dumps(experiment,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest(),"media_sha256":packet["media_sha256"],"conforms":evidence["conforms"],"evidence":evidence}
    eligible=packet["machine_pass"] and total>=95 and sum(opening.values())>=18 and not any(checks.values()) and not unmet and (conformance is None or conformance["conforms"])
    return {"schema":1,"media_sha256":packet["media_sha256"],"profile":packet["profile"],
            "machine":packet,"review":review,"score":total,"opening_score":sum(opening.values()),
            "state":"REVIEW_PACKET_READY" if eligible else "REVISE",
            "rubric_pass":eligible,"creative_floor":creative_floor,"creative_floor_unmet":unmet,"reviewer_identity_verified":False,"experiment_conformance":conformance,
            "publication_authorized":False,
            "scope":"Reviewer-supplied evidence, not authenticated independent approval. Existing THOR, technical, rights and exact owner approval gates still apply."}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("media");p.add_argument("--profile",choices=PROFILES,required=True)
    p.add_argument("--review");p.add_argument("--output",required=True)
    a=p.parse_args()
    packet=inspect(a.media,a.profile)
    if a.review:
        source=Path(a.review)
        if source.stat().st_size>100000:raise ValueError("review too large")
        packet=assess(packet,json.loads(source.read_text(encoding="utf-8")))
    # Refuse overwriting an existing evidence packet.
    with Path(a.output).open("x",encoding="utf-8") as out:json.dump(packet,out,indent=2,ensure_ascii=False)
    print(json.dumps({"state":packet["state"],"publication_authorized":False}))
    return 0 if packet.get("machine_pass",packet.get("rubric_pass",False)) else 2


if __name__=="__main__":raise SystemExit(main())

