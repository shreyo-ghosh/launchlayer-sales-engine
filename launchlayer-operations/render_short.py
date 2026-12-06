"""Render an original vertical tutorial offline on Windows."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".media-tools"))
from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg


def font(name, size):
    return ImageFont.truetype(str(Path("C:/Windows/Fonts") / (name + ".ttf")), size)


def render(source):
    cards = json.loads(source.read_text(encoding="utf-8"))
    output = source.with_suffix(".mp4")
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "720x1280", "-r", "30", "-i", "-",
               "-f", "lavfi", "-i", "aevalsrc=0.05*sin(2*PI*(220+55*mod(floor(t*2)\\,4))*t)*exp(-8*mod(t\\,0.5)):s=44100",
               "-shortest", "-c:a", "aac", "-c:v", "libx264", "-preset", "veryfast",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)]
    frames = 150
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for index, (title, code, detail) in enumerate(cards):
            base = Image.new("RGB", (720, 1280), "#081526")
            d = ImageDraw.Draw(base)
            for x in range(0, 720, 40):
                for y in range(0, 1280, 40):
                    d.point((x, y), fill="#407490")
            d.text((54, 155), "LAUNCHLAYER   /   DEVOPS", font=font("consolab", 28), fill="#63efce")
            d.text((54, 260), title, font=font("arialbd", 62), spacing=12, fill="white")
            d.rounded_rectangle((48, 536, 642, 715), radius=24, fill="#112e41", outline="#218e94", width=2)
            for i, color in enumerate(["#f98775", "#fed589", "#63efce"]):
                d.ellipse((76+i*25, 565, 88+i*25, 577), fill=color)
            d.text((74, 611), code, font=font("consolab", 34), fill="#76ffdf")
            d.text((54, 782), detail, font=font("arial", 35), fill="#c3dae7", spacing=14)
            for text, face in [(title,font("arialbd",62)), (code,font("consolab",34)), (detail,font("arial",35))]:
                if d.multiline_textbbox((0,0),text,font=face)[2] > 578:
                    raise ValueError("Shorten line: " + text)
            for frame in range(frames):
                image = base.copy()
                layer = ImageDraw.Draw(image)
                for i in range(len(cards)):
                    width = 570 / len(cards)
                    left = 54 + i * width
                    layer.rectangle((left, 1000, left+width-8, 1006), fill="#254655")
                    if i <= index:
                        fraction = 1 if i < index else (frame+1)/frames
                        layer.rectangle((left, 1000, left+(width-8)*fraction, 1006), fill="#63efce")
                encoder.stdin.write(image.tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("Encoding failed")
    print(output)


if __name__ == "__main__":
    render(Path(sys.argv[1]).resolve())
