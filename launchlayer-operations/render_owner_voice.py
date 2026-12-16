"""Private, offline owner-audio rendering intake. No uploads, TTS or publishing.

A ready.json manifest is the handoff, not an approval or evidence of speaker identity.
A caller must supply rights-cleared lab footage and a recorded narration. Run once
from a local scheduler; an exclusive job directory fences uncertain executions.
"""
import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"thor"))
import final_media_review as thor

MAX_INPUT=512*1024*1024
HEX=re.compile(r"[0-9a-f]{64}")
NAME=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")

def digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def local_file(root,name,suffixes):
    if not isinstance(name,str) or not NAME.fullmatch(name) or Path(name).suffix.lower() not in suffixes:
        raise ValueError("bounded local filename required")
    p=root/name
    if p.is_symlink() or not p.is_file() or p.resolve().parent!=root or not 0<p.stat().st_size<=MAX_INPUT:
        raise ValueError("bounded regular private file required")
    return p

def verified_input(root,entry,suffixes):
    if not isinstance(entry,dict) or set(entry)!={"file","sha256"} or not isinstance(entry["sha256"],str) or not HEX.fullmatch(entry["sha256"]):
        raise ValueError("exact input digest required")
    p=local_file(root,entry["file"],suffixes)
    if thor.sha(p)!=entry["sha256"]:raise ValueError("input hash mismatch")
    return p

def probe(path,kind):
    raw=thor.run(["ffprobe","-v","error","-protocol_whitelist","file,pipe","-show_streams","-show_format","-of","json",str(path)],30)
    info=json.loads(raw.stdout)
    streams=[s for s in info.get("streams",[]) if s.get("codec_type")==kind and not (s.get("disposition") or {}).get("attached_pic")]
    if len(streams)!=1:raise ValueError("exactly one required stream")
    try: seconds=float(streams[0].get("duration") or info["format"]["duration"])
    except (KeyError,TypeError,ValueError):raise ValueError("missing duration") from None
    if not math.isfinite(seconds) or not 0<seconds<=900:raise ValueError("invalid duration")
    return seconds

def load_ready(root):
    ready=local_file(root,"ready.json",{".json"})
    if ready.stat().st_size>16000:raise ValueError("manifest too large")
    d=json.loads(ready.read_text(encoding="utf-8"))
    required={"schema","profile","script_sha256","voiceover","footage"}
    if not isinstance(d,dict) or set(d)!=required or type(d["schema"]) is not int or d["schema"]!=1 or d["profile"] not in thor.PROFILES or not isinstance(d["script_sha256"],str) or not HEX.fullmatch(d["script_sha256"]):
        raise ValueError("invalid ready manifest")
    voice=verified_input(root,d["voiceover"],{".wav",".m4a",".mp3",".flac"})
    footage=verified_input(root,d["footage"],{".mp4"})
    return d,voice,footage

def process_once(inbox,output):
    inbox=Path(inbox).resolve(strict=True);output=Path(output).resolve(strict=True)
    if not inbox.is_dir() or not output.is_dir() or inbox==output or inbox in output.parents or output in inbox.parents:
        raise ValueError("separate private input and output directories required")
    if not (inbox/"ready.json").exists():return {"state":"WAITING_VOICEOVER","publication_authorized":False}
    d,voice,footage=load_ready(inbox)
    job_id=digest(d);dest=output/job_id
    try:dest.mkdir(mode=0o700)
    except FileExistsError:
        # Never rerender an uncertain or completed job automatically.
        return {"state":"ALREADY_CLAIMED","job_id":job_id,"publication_authorized":False}
    def save(data):
        temp=dest/"manifest.tmp";temp.write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
        temp.replace(dest/"manifest.json")
    initial={"job_id":job_id,"script_sha256":d["script_sha256"],"profile":d["profile"],
             "voiceover_sha256":d["voiceover"]["sha256"],"footage_sha256":d["footage"]["sha256"],
             "state":"RENDERING_OR_UNCERTAIN","publication_authorized":False}
    save(initial)
    try:
        seconds=probe(voice,"audio");visual=probe(footage,"video")
        lo,hi=thor.PROFILES[d["profile"]]["seconds"]
        if not lo<=seconds<=hi or visual+0.05<seconds:
            raise ValueError("voiceover duration or footage coverage outside profile")
        width,height=thor.PROFILES[d["profile"]]["size"]
        target=dest/"video.mp4"
        # Preserve whole frame; no fabricated footage, looping, crop or synthesized narration.
        filters=f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=25"
        thor.run(["ffmpeg","-nostdin","-v","error","-xerror","-protocol_whitelist","file,pipe","-i",str(footage),
                  "-protocol_whitelist","file,pipe","-i",str(voice),"-map","0:v:0","-map","1:a:0",
                  "-vf",filters,"-af","loudnorm=I=-14:TP=-2.5:LRA=11","-t",str(seconds),
                  "-c:v","libx264","-threads","2","-preset","veryfast","-pix_fmt","yuv420p",
                  "-c:a","aac","-ar","48000","-ac","2","-b:a","192k","-movflags","+faststart",str(target)],900)
        if thor.sha(voice)!=d["voiceover"]["sha256"] or thor.sha(footage)!=d["footage"]["sha256"]:
            raise ValueError("input changed during rendering")
        packet=thor.inspect(target,d["profile"])
        result={**initial,"state":"RENDERED_REVIEW_REQUIRED" if packet["machine_pass"] else "REVISE",
                "media_sha256":packet["media_sha256"],"technical_review":packet,
                "speaker_identity_verified":False,"script_review_verified":False,
                "captions_verified":False,"publication_authorized":False}
        save(result);return result
    except Exception as exc:
        result={**initial,"state":"FAILED_REVIEW_REQUIRED","reason":type(exc).__name__}
        save(result);return result

def main():
    p=argparse.ArgumentParser();p.add_argument("inbox");p.add_argument("output");a=p.parse_args()
    r=process_once(a.inbox,a.output)
    # Do not print private paths, transcript or raw media.
    print(json.dumps({"state":r["state"],"job_id":r.get("job_id"),"publication_authorized":False}))
    if r["state"] in ("REVISE","FAILED_REVIEW_REQUIRED"):raise SystemExit(2)
if __name__=="__main__":main()
