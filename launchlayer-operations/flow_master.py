"""Conform existing motion footage; no synthesis, network or publishing."""
import argparse
import hashlib
import json
import math
import re
import subprocess
import tempfile
from pathlib import Path

def call(args):
    p=subprocess.run(args,check=True,capture_output=True,text=True,timeout=300)
    return p.stdout,p.stderr

def probe(path):
    raw,_=call(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(path)])
    d=json.loads(raw)
    v=[s for s in d["streams"] if s["codec_type"]=="video" and not s.get("disposition",{}).get("attached_pic")]
    a=[s for s in d["streams"] if s["codec_type"]=="audio"]
    if len(v)!=1 or len(a)!=1:
        raise ValueError("Require one video and one audio stream")
    v,a=v[0],a[0]
    dur=float(d["format"]["duration"])
    if not math.isfinite(dur) or not 15<=dur<=60:
        raise ValueError("Require 15-60 seconds")
    if v["width"]<720 or v["height"]<1280 or abs(v["width"]/v["height"]-9/16)>=0.025:
        raise ValueError("Require portrait source >=720x1280")
    if any(x.get("rotation",0)!=0 for x in v.get("side_data_list",[])):
        raise ValueError("Require baked portrait orientation")
    return {"duration":dur,"width":v["width"],"height":v["height"],"fps":v["avg_frame_rate"],"video_codec":v["codec_name"],"audio_codec":a["codec_name"],"sample_rate":int(a["sample_rate"]),"channels":a["channels"],"pixel_format":v.get("pix_fmt")}

def measure(path):
    _,err=call(["ffmpeg","-hide_banner","-nostdin","-i",str(path),"-map","0:a:0","-af","loudnorm=I=-14:TP=-1.5:LRA=7:print_format=json","-f","null","-"])
    d=json.loads(re.findall(r"\{[^{}]+\}",err,re.S)[-1])
    vals={k:float(d[k]) for k in ("input_i","input_tp","input_lra","input_thresh","target_offset")}
    if not all(math.isfinite(x) for x in vals.values()):
        raise ValueError("Invalid or silent audio")
    return vals

def valid(i,a):
    return (i["width"]==1080 and i["height"]==1920 and i["fps"]=="30/1"
            and i["video_codec"]=="h264" and i["audio_codec"]=="aac"
            and i["sample_rate"]==48000 and i["channels"]==2 and i["pixel_format"]=="yuv420p"
            and -15<=a["input_i"]<=-13 and a["input_tp"]<=-1)

def sha(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for chunk in iter(lambda:f.read(1048576),b""):
            h.update(chunk)
    return h.hexdigest()

def finish(source,output):
    source,output=Path(source).resolve(),Path(output).resolve()
    report=output.with_suffix(".review.json")
    if source==output or output.suffix.lower()!=".mp4" or output.exists() or report.exists():
        raise ValueError("Require unused output MP4 and report path")
    original=probe(source)
    before=measure(source)
    original_hash=sha(source)
    af=("loudnorm=I=-14:TP=-1.5:LRA=7:linear=true"
        f":measured_I={before['input_i']}:measured_TP={before['input_tp']}"
        f":measured_LRA={before['input_lra']}:measured_thresh={before['input_thresh']}:offset={before['target_offset']}")
    vf="scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30"
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        p=Path(td)/"master.mp4"
        call(["ffmpeg","-hide_banner","-nostdin","-v","error","-i",str(source),"-map","0:v:0","-map","0:a:0","-vf",vf,"-af",af,"-c:v","libx264","-preset","medium","-crf","18","-pix_fmt","yuv420p","-c:a","aac","-b:a","192k","-ar","48000","-ac","2","-map_metadata","-1","-movflags","+faststart",str(p)])
        info,after=probe(p),measure(p)
        call(["ffmpeg","-v","error","-xerror","-nostdin","-i",str(p),"-map","0:v:0","-map","0:a:0","-f","null","-"])
        if sha(source)!=original_hash or not valid(info,after) or abs(info["duration"]-original["duration"])>=0.25:
            raise ValueError("Final technical gate failed")
        evidence={"source_sha256":original_hash,"asset_sha256":sha(p),"source":original,"master":info,"audio_before":before,"audio_after":after,"status":"AWAITING_FULL_AV_REVIEW","technical_checks_passed":True,"publication_authorized":False,"unverified":["voice naturalness","captions","branding","visual continuity","technical claims","rights","THOR score","owner approval"]}
        with output.open("xb") as target,p.open("rb") as f:
            for chunk in iter(lambda:f.read(1048576),b""):
                target.write(chunk)
        with report.open("x",encoding="utf-8") as f:
            json.dump(evidence,f,indent=2)
    return evidence

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("output")
    args=parser.parse_args()
    print(json.dumps(finish(args.source,args.output),indent=2))
