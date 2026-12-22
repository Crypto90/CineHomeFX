"""Draws the program's icon: effect lanes with a playhead, like in the banner.   python3 app/make_icon.py"""
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
S = 4                                       # drawn four times as large, then reduced, for smooth edges
LANES = [("#8fcac3", [(208, 470), (560, 816)]), ("#f7c95c", [(300, 420), (470, 700)]), ("#e8603f", [(410, 780)]), ("#62abe0", [(208, 350), (620, 730)])]

image = Image.new("RGBA", (1024 * S, 1024 * S), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)


def box(x0, y0, x1, y1, r, fill):
    draw.rounded_rectangle([v * S for v in (x0, y0, x1, y1)], r * S, fill=fill)


box(100, 100, 924, 924, 186, "#231d19")
for n, (color, bars) in enumerate(LANES):
    y = 258 + n * 136
    box(208, y, 816, y + 100, 26, "#15110f")
    for a, b in bars:
        box(a, y, b, y + 100, 26, color)
box(560, 206, 584, 818, 12, "#f2e9dd")
image = image.resize((1024, 1024), Image.LANCZOS)
image.save(os.path.join(HERE, "icon.png"), optimize=True)
image.crop((90, 90, 934, 934)).resize((128, 128), Image.LANCZOS).save(os.path.join(HERE, "..", "cinehomefx", "web", "icon.png"), optimize=True)
