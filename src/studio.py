"""Produce vertical, animated field exercises with no network or model calls."""
import subprocess
import tempfile
from pathlib import Path


def render(topic, cards, encoder="/opt/bin/ffmpeg"):
    from PIL import Image, ImageDraw, ImageFont
    if len(cards)!=4:
        raise ValueError("Four cards required")
    with tempfile.TemporaryDirectory() as tmp:
        for i, text in enumerate(cards):
            im = Image.new("RGB",(720,1280),"#071623")
            d = ImageDraw.Draw(im)
            def label(x,y,value,size,color):
                d.text((x,y),value,font=ImageFont.load_default(size=size),fill=color)
            for x in range(0,720,36):
                for y in range(0,1280,36):
                    d.ellipse((x,y,x+2,y+2),fill="#173249")
            d.rounded_rectangle((48,150,636,1000),32,fill="#0a2033",outline="#22536a",width=2)
            label(76,194,"LAUNCHLAYER   /   FIELD NOTES",24,"#73f4d3")
            label(76,276,topic.upper(),30,"#a2bacc")
            d.line((76,340,610,340),fill="#285269",width=2)
            label(76,378,["01   THE QUESTION","02   FIRST CHECK","03   NEXT CHECK","04   HANDOVER"][i],23,"#ffcb79")
            for size in range(52,29,-1):
                font = ImageFont.load_default(size=size)
                lines = [""]
                for word in text.split():
                    candidate=(lines[-1]+" "+word).strip()
                    if d.textlength(candidate,font=font)>516:
                        lines.append(word)
                    else:
                        lines[-1]=candidate
                if len(lines)*(size+12)<=400 and max(d.textlength(x,font=font) for x in lines)<=516:
                    break
            else:
                raise ValueError("Card overflow")
            for j,line in enumerate(lines):
                label(76,462+j*(size+12),line,size,"#f3fbff")
            for j in range(4):
                d.rounded_rectangle((76+135*j,925,195+135*j,932),3,fill="#73f4d3" if j<=i else "#24435a")
            im.save(Path(tmp)/f"{i}.png")
        out = Path(tmp)/"tutorial.mp4"
        subprocess.run([encoder,"-nostdin","-loglevel","error","-framerate","1/6","-i",tmp+"/%d.png",
                        "-f","lavfi","-i",r"aevalsrc=0.04*sin(2*PI*(220+55*mod(floor(t*2)\,4))*t)*exp(-8*mod(t\,0.5)):s=44100",
                        "-vf","zoompan=z='1+0.025*mod(on,180)/180':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=180:s=720x1280:fps=30,drawbox=x=76:y=972:w=530:h=3:color=0x285269:t=fill,format=yuv420p",
                        "-t","24","-threads","2","-c:v","libx264","-preset","veryfast","-crf","23",
                        "-c:a","aac","-b:a","64k","-movflags","+faststart",str(out)],timeout=55,check=True)
        raw = out.read_bytes()
        if raw[4:8]!=b"ftyp" or not 10000<len(raw)<1450000 or b"avc1" not in raw or b"mp4a" not in raw:
            raise ValueError("Invalid video output")
        return raw
