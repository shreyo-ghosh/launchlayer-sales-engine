"""Original incident-lab preview. Local-only; no paid services, uploads or credentials."""
import argparse,hashlib,json,subprocess,threading,urllib.request,urllib.error
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
W,H=720,1280
FONT="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BOLD="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
MONO="/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def call(args):return subprocess.check_output(args,stderr=subprocess.PIPE,timeout=120)
def lab():
    class Service(BaseHTTPRequestHandler):
        healthy=False
        def do_GET(self):
            code=200 if self.path=="/health" or self.healthy else 503
            body=b"ok" if code==200 else b"dependency unavailable"
            self.send_response(code);self.end_headers();self.wfile.write(body)
        def log_message(self,*args):pass
    with HTTPServer(("127.0.0.1",0),Service) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            base="http://127.0.0.1:"+str(server.server_port)
            def get(path):
                try:
                    with urllib.request.urlopen(base+path,timeout=2) as r:return {"path":path,"status":r.status,"body":r.read().decode()}
                except urllib.error.HTTPError as e:
                    with e:return {"path":path,"status":e.code,"body":e.read().decode()}
            health=get("/health");failed=get("/api");Service.healthy=True;recovered=get("/api")
            assert [health["status"],failed["status"],recovered["status"]]==[200,503,200]
            return {"kind":"LOCAL_REPRODUCIBLE_HTTP_LAB","health":health,"failed":failed,"recovered":recovered,"dependency":"simulated dependency flag, not a customer incident"}
        finally:server.shutdown();thread.join(timeout=3)
def scenes(e):
    return [
      ("THE INCIDENT","Alive. Not healthy.",["GET /health",str(e["health"]["status"])+" OK","GET /api",str(e["failed"]["status"])+" UNAVAILABLE"],"The health check passes. The API is failing.","split"),
      ("FOLLOW THE REQUEST","Where does it fail?",["CLIENT","API PROCESS","DEPENDENCY"],"A health endpoint can pass while a dependency fails.","flow"),
      ("OBSERVE","Check the response",["GET /api",str(e["failed"]["status"])+" UNAVAILABLE",e["failed"]["body"]],"In this local lab, the API returns five oh three.","terminal"),
      ("ISOLATE","Test dependencies",["API PROCESS","DEPENDENCY UNAVAILABLE"],"The demo simulates a failed dependency. Investigate before restarting.","flow"),
      ("VERIFY","Test the recovery",["GET /api",str(e["recovered"]["status"])+" OK",e["recovered"]["body"]],"After restoring the simulated dependency, the same request succeeds.","recovery"),
      ("TAKEAWAY","Alive is not ready.",["CHECK HEALTH","CHECK REQUEST","CHECK DEPENDENCIES"],"Check the actual request path. Follow LaunchLayer for incident drills.","checklist")]
def font(size,bold=False,mono=False):return ImageFont.truetype(MONO if mono else BOLD if bold else FONT,size)
def frame(scene,index,reveal,preview=True):
    label,title,rows,voice,kind=scene
    im=Image.new("RGB",(W,H),"#081725");d=ImageDraw.Draw(im)
    accent="#5df1cf";red="#ff767e";white="#f5f9ff";muted="#a9c3d5"
    def t(x,y,s,size=30,color=white,bold=False,mono=False):
        f=font(size,bold,mono)
        while d.textlength(s,font=f)>W-x-44 and size>22:size-=1;f=font(size,bold,mono)
        if d.textlength(s,font=f)>W-x-44:raise ValueError("text overflow")
        d.text((x,y),s,font=f,fill=color)
    def panel(y,ht):d.rounded_rectangle((44,y,676,y+ht),radius=20,fill="#122d42",outline="#28536b",width=2)
    d.rectangle((44,67,676,73),fill="#24455a");d.rectangle((44,67,44+int(632*(index+1)/6),73),fill=accent)
    t(44,92,"LAUNCHLAYER  /  INCIDENT LAB",22,accent,True)
    t(44,146,label,25,muted,True);t(44,203,title,46,white,True)
    if kind=="flow":
        for j,r in enumerate(rows):
            y=315+j*150;panel(y,95);t(68,y+27,r,30,red if "UNAVAILABLE" in r else white,True)
            if j<len(rows)-1:
                c=accent if reveal else "#38566c"
                d.line((360,y+95,360,y+143),fill=c,width=8);d.polygon([(346,y+130),(374,y+130),(360,y+147)],fill=c)
    else:
        panel(320,405);t(69,342,"LOCAL LAB OUTPUT",24,muted,True)
        for j,r in enumerate(rows):
            if not reveal and j==len(rows)-1 and index!=0:continue
            color=red if "503" in r or "unavailable" in r else accent if "200" in r or r=="ok" else white
            t(69,405+j*73,r,28,color,True,True)
        if kind=="recovery" and reveal:
            d.rounded_rectangle((68,625,652,690),radius=14,fill="#155d51");t(88,642,"REQUEST RECOVERED",27,white,True)
        if index==0:
            d.rounded_rectangle((68,700,652,745),radius=9,fill="#155d51" if reveal else "#a13c49")
            t(84,707,"SAME SERVICE. DIFFERENT RESULT.",22,white,True)
    words=voice.split();lines=[];line=""
    for word in words:
        test=(line+" "+word).strip()
        if d.textlength(test,font=font(34,True))>580:lines.append(line);line=word
        else:line=test
    if line:lines.append(line)
    if len(lines)>3:raise ValueError("caption overflow")
    panel(860,174)
    for j,l in enumerate(lines):t(67,885+j*46,l,34,white,True)
    t(44,1080,"LOCAL DEMO  /  NO CUSTOMER DATA",22,muted,True)
    t(44,1120,"SYNTHETIC VOICE / REVIEW ONLY" if preview else "VOICE RECORDING / REVIEW ONLY",21,accent,True)
    return im
def render(out,voice_dir=None):
    out=Path(out);out.mkdir(mode=0o700,parents=False,exist_ok=False)
    e=lab();beats=scenes(e);parts=[];timings=[]
    for i,scene in enumerate(beats):
        a=out/f"a{i}.png";b=out/f"b{i}.png";wav=out/f"voice{i}.wav";part=out/f"part{i}.mp4"
        frame(scene,i,False,voice_dir is None).save(a);frame(scene,i,True,voice_dir is None).save(b)
        if voice_dir is None:call(["espeak-ng","-v","en-us","-s","155","-w",str(wav),scene[3]])
        else:
            src=Path(voice_dir)/f"voice{i}.wav"
            if src.stat().st_size>10_000_000:raise ValueError("voice size")
            wav.write_bytes(src.read_bytes())
        info=json.loads(call(["ffprobe","-v","error","-show_format","-of","json",str(wav)]))
        duration=float(info["format"]["duration"])+0.5
        if not 2<=duration<=10:raise ValueError("voice timing")
        timings.append(round(duration,3))
        call(["ffmpeg","-nostdin","-v","error","-loop","1","-framerate","24","-i",str(a),"-loop","1","-framerate","24","-i",str(b),"-i",str(wav),"-filter_complex_threads","1","-filter_complex","[0:v][1:v]blend=all_expr='if(lt(T,0.75),A,B)'[v]","-map","[v]","-map","2:a","-af","apad,loudnorm=I=-18:TP=-2:LRA=7","-t",str(duration),"-c:v","libx264","-threads","2","-preset","veryfast","-pix_fmt","yuv420p","-c:a","aac","-ar","44100","-ac","1",str(part)])
        parts.append(part)
    concat=out/"concat.txt";concat.write_text("".join("file '"+p.name+"'\n" for p in parts))
    video=out/"video.mp4"
    call(["ffmpeg","-nostdin","-v","error","-f","concat","-safe","1","-i",str(concat),"-c","copy","-movflags","+faststart",str(video)])
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"launchlayer-operations"))
    from render_narrated import probe
    facts=probe(video)
    if not 20<=facts["duration_seconds"]<=60 or facts["mean_audio_db"]< -35:raise ValueError("R6 preview quality floor")
    sheet=Image.new("RGB",(W*3//2,H),"#081725")
    for i,scene in enumerate(beats):sheet.paste(frame(scene,i,True,voice_dir is None).resize((W//2,H//2)),((i%3)*W//2,(i//3)*H//2))
    sheet.save(out/"contact-sheet.png")
    (out/"narration.txt").write_text("\n".join(f"{i}: {s[3]}" for i,s in enumerate(beats))+"\n")
    (out/"lab-evidence.json").write_text(json.dumps(e,indent=2)+"\n")
    result={"state":"FINAL_MEDIA_REVIEW_REQUIRED","video_sha256":sha(video),"lab_sha256":sha(out/"lab-evidence.json"),"voice_mode":"SYNTHETIC_PREVIEW" if voice_dir is None else "OWNER_SUPPLIED_UNVERIFIED","format":facts,"beat_seconds":timings,"publication_authorized":False}
    (out/"manifest.json").write_text(json.dumps(result,indent=2)+"\n")
    for p in out.iterdir():
        if p.name not in ("video.mp4","contact-sheet.png","narration.txt","lab-evidence.json","manifest.json"):p.unlink()
    return result
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("output");p.add_argument("--voice-dir");a=p.parse_args();print(json.dumps(render(a.output,a.voice_dir),indent=2))
