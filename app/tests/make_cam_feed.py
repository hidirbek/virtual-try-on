"""Make a webcam-like 1280x720 still (person centred) to feed a fake camera.

Usage: make_cam_feed.py <person photo> <out.mjpeg> [--full]
Without --full the person fills the frame from head to mid-thigh (enough for tops);
with --full she stands further back and is in the frame from head to toe (needed for dresses).
"""

import sys

from PIL import Image, ImageFilter

person = Image.open(sys.argv[1]).convert("RGB")
full = "--full" in sys.argv[3:]
W, H = 1280, 720
bg = person.resize((W, int(W * person.height / person.width))).filter(ImageFilter.GaussianBlur(40))
frame = bg.crop((0, (bg.height - H) // 2, W, (bg.height - H) // 2 + H))
if full:
    figure = person.resize((round(person.width * H / person.height), H))
else:
    figure = person.crop((0, 0, person.width, int(person.width * 1.5))).resize((480, 720))
frame.paste(figure, ((W - figure.width) // 2, 0))
frame.save(sys.argv[2], "JPEG", quality=92, subsampling=2)
print("FEED", "head-to-toe" if full else "head-to-thigh", frame.size, sys.argv[2])
