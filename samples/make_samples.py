"""Draws a simple clay mug from four angles and makes a short video from the pictures (needs ffmpeg)."""
import os
import subprocess

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
CLAY, DARK, BLUE, INSIDE, S = "#b9633c", "#8f4727", "#24528f", "#5e2f1b", 3


def mug(name, handle, band=True, top=False, back="#ece7df"):
    im = Image.new("RGB", (1280 * S, 720 * S), back)
    d = ImageDraw.Draw(im)
    b = lambda *v: [x * S for x in v]                                         # noqa: E731
    if top:
        d.rounded_rectangle(b(815, 325, 960, 395), 34 * S, fill=DARK)
        d.ellipse(b(430, 150, 850, 570), fill=CLAY)
        d.ellipse(b(462, 182, 818, 538), fill=INSIDE)
    else:
        d.ellipse(b(440, 580, 840, 650), fill="#d3ccc0")
        if handle:
            x = 790 if handle > 0 else 340
            d.ellipse(b(x, 270, x + 150, 500), outline=DARK, width=34 * S)
        d.rounded_rectangle(b(460, 190, 820, 620), 46 * S, fill=CLAY)
        if band:
            d.rectangle(b(460, 350, 820, 440), fill=BLUE)
            for i in range(6):
                x = 490 + i * 56
                d.polygon(b(x, 395, x + 20, 368, x + 40, 395, x + 20, 422), fill="#f3e9d8")
        d.ellipse(b(460, 150, 820, 230), fill=DARK)
        d.ellipse(b(478, 162, 802, 220), fill=INSIDE)
    im.resize((1280, 720), Image.LANCZOS).save(os.path.join(HERE, name + ".jpg"), quality=88)


mug("mug_front", 0)
mug("mug_left", -1)
mug("mug_right", 1)
mug("mug_top", 0, top=True)
names = ["mug_front", "mug_left", "mug_top", "mug_right"]
inputs = [x for n in names for x in ("-loop", "1", "-t", "2", "-i", os.path.join(HERE, n + ".jpg"))]
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", "concat=n=4:v=1,noise=alls=9:allf=t,format=yuv420p", "-r", "25", "-c:v", "libvpx-vp9", "-b:v", "1500k", "-minrate", "1500k", "-maxrate", "1500k",
                os.path.join(HERE, "mug_video.webm")], check=True)
print("Samples saved.")
