"""Draws docs/banner.svg, the picture at the top of the README.

All text is turned into outlines, so the banner looks the same on every computer.
Needs fontTools and the font Avenir Next (part of macOS):  python3 docs/make_banner.py
"""
import os
import sys

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTCollection

W, H = 1280, 440
CREAM, SOFT, VELVET, AMBER = "#f2e9dd", "#b7a897", "#d5503f", "#e9ae42"

# The timeline on the right: lanes of cues, as in the preview. (start, width[, colour]) in pixels.
LANES = [
    ("Wind", "#8fcac3", [(14, 150), (236, 104), (384, 150), (566, 80)]),
    ("Light", "#e9ae42", [(62, 11, "#f7efcf"), (77, 92), (254, 11, "#f7efcf"), (269, 86), (430, 118)]),
    ("Heat", "#e2573f", [(80, 108), (272, 100), (476, 64)]),
    ("Water", "#62abe0", [(100, 36), (282, 34), (330, 18), (490, 40)]),
    ("Mist", "#aebccb", [(0, 56), (310, 150), (520, 100)]),
    ("Bass", "#cf8843", [(60, 8, "#f0794c"), (72, 58), (176, 30), (252, 8, "#f0794c"), (264, 112), (404, 8, "#f0794c"), (416, 50), (520, 70)]),
]
X0, Y0, TRACK, BAR, PITCH = 702, 113, 24, 16, 38      # where the lanes start, and their measures
SWEEP, SECONDS = 600, 22                               # the playhead travels this far in this time
POSTER = 290                                           # where it stands in the still picture
DIM = 0.36                                             # cues that are not playing right now

FACES = {f["name"].getDebugName(4).replace("Avenir Next ", ""): f for f in TTCollection("/System/Library/Fonts/Avenir Next.ttc").fonts}
_kerning = {}


def kerning(font):
    """(left glyph, right glyph) -> shift in font units, read from the font's pair kerning."""
    table, wanted, pairs = font["GPOS"].table, [], []
    for record in table.FeatureList.FeatureRecord:
        if record.FeatureTag == "kern":
            wanted += record.Feature.LookupListIndex
    for index in dict.fromkeys(wanted):
        for sub in table.LookupList.Lookup[index].SubTable:
            sub = sub.ExtSubTable if sub.LookupType == 9 else sub
            if sub.LookupType == 2:
                pairs.append(sub)

    def shift(left, right):
        for sub in pairs:
            if left not in sub.Coverage.glyphs:
                continue
            if sub.Format == 1:
                for record in sub.PairSet[sub.Coverage.glyphs.index(left)].PairValueRecord:
                    if record.SecondGlyph == right:
                        return getattr(record.Value1, "XAdvance", 0) or 0
            else:
                value = sub.Class1Record[sub.ClassDef1.classDefs.get(left, 0)].Class2Record[sub.ClassDef2.classDefs.get(right, 0)].Value1
                return getattr(value, "XAdvance", 0) or 0
        return 0
    return shift


def outline(face, text, size, x, y, tracking=0.0, anchor="start"):
    """Text as an SVG path. -> (path data, width)"""
    font = FACES[face]
    glyphs, cmap, scale = font.getGlyphSet(), font.getBestCmap(), size / font["head"].unitsPerEm
    shift = _kerning.setdefault(face, kerning(font))
    names = [cmap[ord(c)] for c in text]
    steps = [font["hmtx"][n][0] * scale + tracking + (shift(n, after) * scale if after else 0) for n, after in zip(names, names[1:] + [None])]
    width = sum(steps) - tracking
    at = x - {"start": 0, "middle": width / 2, "end": width}[anchor]
    pen = SVGPathPen(glyphs, ntos=lambda v: f"{v:.2f}".rstrip("0").rstrip("."))
    for name, step in zip(names, steps):
        glyphs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, at, y)))
        at += step
    return pen.getCommands(), width


def frames(points):
    """[(percent, value)] -> the inside of a @keyframes rule for opacity."""
    out, last = [], -1.0
    for percent, value in points:
        percent = min(100.0, max(percent, last + 0.01 if out else 0.0))
        out.append(f"{percent:.2f}%{{opacity:{value}}}")
        last = percent
    return "".join(out)


def build(moving=True):
    defs, back, halos, cues, css, labels = [], [], [], [], [], []
    colours = sorted({c for _, colour, bars in LANES for c in [colour] + [b[2] for b in bars if len(b) > 2]})
    for n, colour in enumerate(colours):
        defs.append(f'<radialGradient id="h{n}"><stop offset="0" stop-color="{colour}" stop-opacity=".5"/><stop offset=".45" stop-color="{colour}" stop-opacity=".16"/>'
                    f'<stop offset="1" stop-color="{colour}" stop-opacity="0"/></radialGradient>')
    bottom = Y0 + (len(LANES) - 1) * PITCH + TRACK
    k = 0
    for row, (name, colour, bars) in enumerate(LANES):
        y = Y0 + row * PITCH
        path, _ = outline("Medium", name, 13.5, X0 - 18, y + TRACK / 2 + 4.7, tracking=0.3, anchor="end")
        labels.append(f'<path d="{path}"/>')
        back.append(f'<rect x="{X0}" y="{y}" width="{W - X0 + 30}" height="{TRACK}" rx="5"/>')
        for bar in bars:
            start, width, tint = bar[0], bar[1], bar[2] if len(bar) > 2 else colour
            lit = start <= POSTER <= start + width
            k += 1
            a, b = start / SWEEP * 100, min(100.0, (start + width) / SWEEP * 100)
            halos.append(f'<ellipse class="g{k}" cx="{X0 + start + width / 2}" cy="{y + TRACK / 2}" rx="{width / 2 + 54}" ry="46" fill="url(#h{colours.index(tint)})" opacity="{1 if lit else 0}"/>')
            cues.append(f'<rect class="c{k}" x="{X0 + start}" y="{y + (TRACK - BAR) / 2}" width="{width}" height="{BAR}" rx="4" fill="{tint}" opacity="{1 if lit else DIM}"/>')
            css.append(f"@keyframes c{k}{{{frames([(0, DIM), (a, DIM), (a + 0.35, 1), (b, 1), (b + 5, DIM), (100, DIM)])}}}"
                       f"@keyframes g{k}{{{frames([(0, 0), (a, 0), (a + 0.6, 1), (b, 1), (b + 6, 0), (100, 0)])}}}")
    ticks = "".join(f'<path d="M{X0 + i * 30} {Y0 - 20}v{9 if i % 5 == 0 else 5}"/>' for i in range(0, 21))

    style = ""
    if moving:
        rules = "".join(f".c{i}{{animation:c{i} {SECONDS}s linear infinite}}.g{i}{{animation:g{i} {SECONDS}s linear infinite}}" for i in range(1, k + 1))
        style = (f"<style>@keyframes sweep{{0%{{transform:translateX({X0}px);opacity:0}}3%{{opacity:1}}100%{{transform:translateX({X0 + SWEEP}px);opacity:1}}}}"
                 + "".join(css) + f"@media (prefers-reduced-motion:no-preference){{.ph{{animation:sweep {SECONDS}s linear infinite}}{rules}}}</style>")

    eyebrow, _ = outline("Demi Bold", "4D HOME CINEMA", 14.5, 74, 142, tracking=3.4)
    cine, w1 = outline("Medium", "Cine", 88, 70, 236, tracking=-1.2)
    home, w2 = outline("Demi Bold", "Home", 88, 70 + w1 - 1.5, 236, tracking=-1.2)
    fx, _ = outline("Heavy", "FX", 88, 70 + w1 + w2 + 1.5, 236, tracking=-0.5)
    line1, w3 = outline("Medium", "Feel every scene: wind, light, heat, water, mist.", 22.5, 74, 289)
    line2, w4 = outline("Regular", "Synced to your film, with devices you already own.", 22.5, 74, 321)

    assert 74 + max(w3, w4) < X0 - 80, "the tagline runs into the lane labels"
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-labelledby="title desc">
<title id="title">CineHomeFX</title>
<desc id="desc">4D home cinema: wind, light, heat, water and mist, synced to your film. On the right, a timeline of effect cues with a playhead moving across it.</desc>
{style}<defs>
<clipPath id="frame"><rect width="{W}" height="{H}" rx="22"/></clipPath>
<linearGradient id="night" x2="0" y2="1"><stop offset="0" stop-color="#1d1613"/><stop offset="1" stop-color="#0e0b09"/></linearGradient>
<radialGradient id="bloom"><stop offset="0" stop-color="#f08a3c" stop-opacity=".34"/><stop offset=".5" stop-color="#d5503f" stop-opacity=".1"/><stop offset="1" stop-color="#d5503f" stop-opacity="0"/></radialGradient>
<radialGradient id="cold" cx="0" cy="0" r="1"><stop offset="0" stop-color="#86b3f0" stop-opacity=".1"/><stop offset="1" stop-color="#86b3f0" stop-opacity="0"/></radialGradient>
<linearGradient id="fire" x1="0" y1="1" x2="1" y2="0"><stop offset="0" stop-color="{VELVET}"/><stop offset="1" stop-color="#f2a444"/></linearGradient>
<linearGradient id="fade" gradientUnits="userSpaceOnUse" x1="{W - 190}" x2="{W - 6}"><stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#000"/></linearGradient>
<mask id="out" maskUnits="userSpaceOnUse" x="0" y="0" width="{W}" height="{H}"><rect width="{W}" height="{H}" fill="url(#fade)"/></mask>
{"".join(defs)}
</defs>
<g clip-path="url(#frame)">
<rect width="{W}" height="{H}" fill="url(#night)"/>
<rect width="{W}" height="{H}" fill="url(#cold)"/>
<g mask="url(#out)">
<g class="ph" transform="translate({X0 + POSTER} 0)"><ellipse cx="0" cy="{(Y0 + bottom) / 2}" rx="330" ry="250" fill="url(#bloom)"/></g>
<g fill="{CREAM}" opacity=".045">{"".join(back)}</g>
<g stroke="{CREAM}" stroke-opacity=".2" stroke-width="1">{ticks}</g>
<g>{"".join(halos)}</g>
<g>{"".join(cues)}</g>
<g class="ph" transform="translate({X0 + POSTER} 0)">
<path d="M0 {Y0 - 24}V{bottom + 16}" stroke="{VELVET}" stroke-opacity=".28" stroke-width="7" stroke-linecap="round"/>
<path d="M0 {Y0 - 24}V{bottom + 16}" stroke="#ef6a55" stroke-width="2" stroke-linecap="round"/>
<path d="M-7 {Y0 - 34}h14v6l-7 8l-7-8z" fill="#ef6a55"/>
</g>
</g>
<g fill="{SOFT}">{"".join(labels)}</g>
<path d="{eyebrow}" fill="{AMBER}" opacity=".92"/>
<path d="{cine}" fill="{CREAM}" opacity=".82"/>
<path d="{home}" fill="{CREAM}"/>
<path d="{fx}" fill="url(#fire)"/>
<path d="{line1}" fill="{CREAM}" opacity=".9"/>
<path d="{line2}" fill="{SOFT}"/>
<rect x=".5" y=".5" width="{W - 1}" height="{H - 1}" rx="21.5" fill="none" stroke="{CREAM}" stroke-opacity=".08"/>
</g>
</svg>
'''


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "banner.svg"), "w", encoding="utf-8") as f:
        f.write(build())
    if len(sys.argv) > 1:                     # a still copy, for checking the picture without a browser
        with open(sys.argv[1], "w", encoding="utf-8") as f:
            f.write(build(moving=False))
