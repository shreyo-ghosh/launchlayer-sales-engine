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

def caption_timing(value):
    m=re.fullmatch(r"(\d{2}):([0-5]\d):([0-5]\d),(\d{3})",value)
    if not m:raise ValueError("invalid caption timestamp")
    h,minute,sec,ms=map(int,m.groups())
    return ((h*60+minute)*60+sec)*1000+ms

def checked_captions(path):
    """Accept bounded, plain SRT cues; no formatting or filter directives."""
    if path.stat().st_size>128000:raise ValueError("caption file too large")
    content=path.read_bytes().decode("utf-8-sig").replace("\r\n","\n").strip()
    blocks=re.split(r"\n[ \t]*\n",content)
    if not 1<=len(blocks)<=600:raise ValueError("invalid caption count")
    last=0
    for index,block in enumerate(blocks,1):
        lines=block.split("\n")
        if not 3<=len(lines)<=4 or lines[0]!=str(index):
            raise ValueError("invalid SRT cue")
        pair=lines[1].split(" --> ")
        if len(pair)!=2:raise ValueError("invalid caption interval")
        start,end=map(caption_timing,pair)
        if not last<=start<end<=900000:raise ValueError("overlapping or invalid caption interval")
        for line in lines[2:]:
            if not 1<=len(line.strip())<=42 or len(line)>42 or any(c in line for c in "{}\\<>") or any(ord(c)<32 for c in line):
                raise ValueError("plain readable caption lines required")
        last=end
    return content+"\n",last

def render_captioned(args,dest):
    # Fixed relative subtitle path in the private job directory avoids interpolation
    # of untrusted filenames or Windows drive-letter escaping in a filter graph.
    try:
        subprocess.run(args,cwd=str(dest),capture_output=True,check=True,timeout=900)
    except (OSError,subprocess.SubprocessError) as exc:
        raise ValueError("caption render failed: "+type(exc).__name__) from None

def audio_filter(voice):
    """Measure the exact input first; use FFmpeg's measured two-pass loudnorm.

    A single dynamic pass can undershoot on short narration with high peaks.
    Keep the existing target and true-peak limit; the decoded final file still
    must independently pass THOR. Reject silence and malformed measurements.
    """
    target = "loudnorm=I=-14:TP=-2.5:LRA=11"
    measured = thor.run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "info",
                         "-xerror", "-protocol_whitelist", "file,pipe", "-i", str(voice),
                         "-map", "0:a:0", "-af", target + ":print_format=json",
                         "-f", "null", "-"], 900)
    blocks = re.findall(r'\{[^{}]*"input_i"[^{}]*\}', measured.stderr, re.S)
    if not blocks:
        raise ValueError("missing loudness measurements")
    info = json.loads(blocks[-1])
    fields = {"input_i":"measured_I", "input_tp":"measured_TP",
              "input_lra":"measured_LRA", "input_thresh":"measured_thresh",
              "target_offset":"offset"}
    limits = {"input_i":(-99,0), "input_tp":(-99,20), "input_lra":(0,99),
              "input_thresh":(-99,0), "target_offset":(-99,99)}
    values = []
    for source, option in fields.items():
        try:
            value = float(info[source])
        except (ValueError, TypeError, KeyError):
            raise ValueError("invalid loudness measurement") from None
        lo, hi = limits[source]
        if not math.isfinite(value) or not lo <= value <= hi:
            raise ValueError("non-finite or out-of-range loudness measurement")
        values.append(f"{option}={value:.2f}")
    return target + ":" + ":".join(values) + ":linear=true"


def video_filter(profile, captioned=False):
    """Contain the entire source above a reserved subtitle area.

    Libass's SRT style uses a ~288-line reference canvas, not physical
    output pixels. Keep portrait captions compact and away from the original
    visual content; never crop the source or obscure it with oversized text.
    """
    width, height = thor.PROFILES[profile]["size"]
    if not captioned:
        return (f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=25")
    band, font, margin = (400, 7, 28) if profile == "short" else (220, 10, 16)
    content_height = height - band
    return (f"scale={width}:{content_height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={width}:{height}:(ow-iw)/2:({content_height}-ih)/2:color=0x0B1119,"
            "setsar=1,fps=25,"
            f"subtitles=captions.srt:force_style='FontName=Arial,FontSize={font},"
            f"Alignment=2,MarginV={margin},Outline=0.6,Shadow=0'")


def load_ready(root):
    ready=local_file(root,"ready.json",{".json"})
    if ready.stat().st_size>16000:raise ValueError("manifest too large")
    d=json.loads(ready.read_text(encoding="utf-8"))
    required={"schema","profile","script_sha256","voiceover","footage"}
    if not isinstance(d,dict) or type(d.get("schema")) is not int or d["schema"] not in (1,2):
        raise ValueError("invalid ready manifest")
    if d["schema"]==2:required.add("captions")
    if set(d)!=required or d["profile"] not in thor.PROFILES or not isinstance(d["script_sha256"],str) or not HEX.fullmatch(d["script_sha256"]):
        raise ValueError("invalid ready manifest")
    voice=verified_input(root,d["voiceover"],{".wav",".m4a",".mp3",".flac"})
    footage=verified_input(root,d["footage"],{".mp4"})
    captions=verified_input(root,d["captions"],{".srt"}) if d["schema"]==2 else None
    if captions:checked_captions(captions)
    return d,voice,footage,captions

def process_once(inbox,output):
    inbox=Path(inbox).resolve(strict=True);output=Path(output).resolve(strict=True)
    if not inbox.is_dir() or not output.is_dir() or inbox==output or inbox in output.parents or output in inbox.parents:
        raise ValueError("separate private input and output directories required")
    if not (inbox/"ready.json").exists():return {"state":"WAITING_VOICEOVER","publication_authorized":False}
    d,voice,footage,captions=load_ready(inbox)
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
    if captions:initial["caption_input_sha256"]=d["captions"]["sha256"]
    save(initial)
    try:
        seconds=probe(voice,"audio");visual=probe(footage,"video")
        lo,hi=thor.PROFILES[d["profile"]]["seconds"]
        if not lo<=seconds<=hi or visual+0.05<seconds:
            raise ValueError("voiceover duration or footage coverage outside profile")
        target=dest/"video.mp4"
        # Preserve the entire source frame. Captions use a distinct matte area
        # rather than obscuring lab evidence or text already present in footage.
        filters=video_filter(d["profile"],captioned=bool(captions))
        if captions:
            content,last_ms=checked_captions(captions)
            if last_ms>round(seconds*1000):raise ValueError("caption extends past narration")
            (dest/"captions.srt").write_bytes(content.encode("utf-8"))
        command=["ffmpeg","-nostdin","-v","error","-xerror","-protocol_whitelist","file,pipe","-i",str(footage),
                  "-protocol_whitelist","file,pipe","-i",str(voice),"-map","0:v:0","-map","1:a:0",
                  "-vf",filters,"-af",audio_filter(voice),"-t",str(seconds),
                  "-c:v","libx264","-threads","2","-preset","veryfast","-pix_fmt","yuv420p",
                  "-c:a","aac","-ar","48000","-ac","2","-b:a","192k","-movflags","+faststart",str(target)]
        if captions:render_captioned(command,dest)
        else:thor.run(command,900)
        if thor.sha(voice)!=d["voiceover"]["sha256"] or thor.sha(footage)!=d["footage"]["sha256"] or (captions and thor.sha(captions)!=d["captions"]["sha256"]):
            raise ValueError("input changed during rendering")
        packet=thor.inspect(target,d["profile"])
        result={**initial,"state":"RENDERED_REVIEW_REQUIRED" if packet["machine_pass"] else "REVISE",
                "media_sha256":packet["media_sha256"],"technical_review":packet,
                "speaker_identity_verified":False,"script_review_verified":False,
                "captions_burned_in":bool(captions),"captions_verified":False,"publication_authorized":False}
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

