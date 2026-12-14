"""Offline narrated vertical MP4 renderer. Private input/output; no network or uploads.
Usage: python launchlayer-operations/render_narrated.py draft.json NEW_PRIVATE_DIR
Requires ffmpeg, ffprobe, espeak-ng, DejaVu Sans and Python 3.12.
"""
import argparse
import hashlib
import json
import subprocess
import textwrap
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "thor"))
import final_media_review as thor

FONT="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def call(args,timeout=90):
    return subprocess.check_output(args,stderr=subprocess.PIPE,timeout=timeout)

def probe(path):
    info=json.loads(call(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(path)]))
    streams=info["streams"]
    v=[x for x in streams if x["codec_type"]=="video"];a=[x for x in streams if x["codec_type"]=="audio"]
    dur=float(info["format"]["duration"])
    if len(v)!=1 or len(a)!=1 or v[0]["codec_name"]!="h264" or a[0]["codec_name"]!="aac" or (v[0]["width"],v[0]["height"])!=(1080,1920) or not 15<=dur<=60:
        raise ValueError("rendered media outside required format")
    if not 15<=float(a[0].get("duration",0))<=60:raise ValueError("missing narration duration")
    # Decode all streams to catch corrupt payloads and measure actual audio energy.
    result=subprocess.run(["ffmpeg","-nostdin","-v","info","-xerror","-i",str(path),"-af","volumedetect","-f","null","-"],capture_output=True,check=True,timeout=90)
    import re
    levels=re.findall(rb"mean_volume: (-?\d+(?:\.\d+)?) dB",result.stderr)
    if not levels or not -50<=float(levels[-1])<=0:raise ValueError("narration silent or invalid")
    return {"duration_seconds":round(dur,3),"width":1080,"height":1920,"video":"h264","audio":"aac","mean_audio_db":float(levels[-1]),"decode_verified":True}

def validate(d):
    if not isinstance(d,dict) or d.get("channel") not in ("Instagram","YouTube"):raise ValueError("vertical channel required")
    for key in ("cards","narration"):
        x=d.get(key)
        if not isinstance(x,list) or len(x)!=4 or any(not isinstance(v,str) or not 1<=len(v)<=300 or any(ord(c)<32 for c in v) for v in x):
            raise ValueError("four bounded plain-text scenes required")
    if any(len(x.split())>15 for x in d["cards"]) or any(not 6<=len(x.split())<=35 for x in d["narration"]):
        raise ValueError("scene word limits")
    return d

def render(draft,out):
    d=validate(draft);out=Path(out).resolve();out.mkdir(mode=0o700,parents=False,exist_ok=False)
    segments=[]
    for n,(card,narration) in enumerate(zip(d["cards"],d["narration"]),1):
        lines=textwrap.wrap(card,width=19,break_long_words=False,break_on_hyphens=False)
        if not lines or len(lines)>6 or max(map(len,lines))>22:raise ValueError("card overflow")
        # Fixed relative filenames, no shell or interpolation of content into filter syntax.
        text=out/f"card{n}.txt";voice=out/f"voice{n}.txt";wav=out/f"voice{n}.wav";segment=out/f"part{n}.mp4"
        text.write_text("\n".join(lines),encoding="utf-8");voice.write_text(narration,encoding="utf-8")
        call(["espeak-ng","-v","en","-s","155","-f",str(voice),"-w",str(wav)])
        seconds=float(json.loads(call(["ffprobe","-v","error","-show_format","-of","json",str(wav)]))["format"]["duration"])
        if not 1<=seconds<=20:raise ValueError("narration length")
        filters=f"drawtext=fontfile={FONT}:text=LAUNCHLAYER / FIELD NOTES:fontsize=40:fontcolor=0x73f4d3:x=72:y=142,drawtext=fontfile={FONT}:textfile=card{n}.txt:expansion=none:fontsize=63:fontcolor=white:line_spacing=27:x=72:y=(h-th)/2,drawtext=fontfile={FONT}:text={n}/4:fontsize=42:fontcolor=0x73f4d3:x=72:y=1710"
        subprocess.run(["ffmpeg","-nostdin","-v","error","-f","lavfi","-i","color=c=0x071623:s=1080x1920:r=25","-i",wav.name,"-vf",filters,"-af","apad","-t",str(max(3.85, seconds+0.4)),"-c:v","libx264","-threads","2","-preset","veryfast","-pix_fmt","yuv420p","-c:a","aac","-ar","48000","-ac","2","-movflags","+faststart",segment.name],cwd=out,check=True,timeout=90,capture_output=True)
        segments.append(segment)
    manifest=out/"concat.txt";manifest.write_text("".join("file '"+p.name+"'\n" for p in segments))
    target=out/"video.mp4"
    subprocess.run(["ffmpeg","-nostdin","-v","error","-f","concat","-safe","1","-i",manifest.name,"-c:v","copy","-af","loudnorm=I=-14:TP=-2.5:LRA=11","-ar","48000","-ac","2","-c:a","aac","-b:a","192k","-movflags","+faststart",target.name],cwd=out,check=True,timeout=90,capture_output=True)
    facts=probe(target)
    packet=thor.inspect(target,"short")
    result={"technical_review":packet,"draft_sha256":digest(d),"media_sha256":packet["media_sha256"],"channel":d["channel"],"format":facts,"state":"RENDERED_REVIEW_REQUIRED" if packet["machine_pass"] else "REVISE","publication_authorized":False}
    (out/"manifest.json").write_text(json.dumps(result,indent=2)+"\n")
    # Preserve only final video and manifest in private output.
    for p in out.iterdir():
        if p.name not in ("video.mp4","manifest.json"):p.unlink()
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument("draft");p.add_argument("output");a=p.parse_args()
    source=Path(a.draft)
    if source.stat().st_size>100_000:raise SystemExit("input too large")
    result=render(json.loads(source.read_text()),a.output)
    print(json.dumps(result,indent=2))
    if result["state"]=="REVISE":raise SystemExit(2)
if __name__=="__main__":main()
