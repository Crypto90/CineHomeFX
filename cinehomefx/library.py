"""The effect database: a folder of .fx.json files, found by what the player reports."""
import os
import re
import unicodedata

from . import cues


def plain(text):
    text = unicodedata.normalize("NFKD", text or "").casefold()
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c)).replace("ß", "ss")))


def load(folder):
    out = []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if name.endswith(".fx.json"):
            out.append(cues.load(os.path.join(folder, name)))
    return out


def names(doc):
    """Everything this title may be called: film title, episode with series, other spellings."""
    out = {plain(n) for n in [doc["title"], *doc.get("aka", [])]}
    if doc.get("series"):
        out = {plain(f"{doc['series']} {n}") for n in out}
    return out - {""}


def find(docs, title, subtitle=""):
    """(exact match or None, possible matches). Only an exact match may start by itself:
    a trailer must not run with the effects of the film."""
    said = plain(title)
    if not said:
        return None, []
    both = {said} if not plain(subtitle) else {said, plain(f"{subtitle} {title}"), plain(f"{title} {subtitle}")}
    exact = [d for d in docs if names(d) & both]
    if len(exact) == 1:
        return exact[0], []
    if exact:
        return None, exact
    heard = set(plain(f"{title} {subtitle}").split())
    return None, [d for d in docs if any(set(n.split()) <= heard for n in names(d))]


def film_time(doc, app, t):
    """Position in the app -> position in the effect file.

    "timing": {"com.netflix.ninja": [[0, 4.2]]} means: second 0 of the film is at 4.2 there.
    Several points handle different cuts and speeds (PAL television runs 4 % faster).
    """
    points = sorted(doc.get("timing", {}).get(app, [[0, 0]]), key=lambda p: p[1])
    if len(points) == 1:
        return t + points[0][0] - points[0][1]
    i = max(1, min(len(points) - 1, sum(p[1] <= t for p in points)))
    (f0, a0), (f1, a1) = points[i - 1], points[i]
    return f0 + (t - a0) * (f1 - f0) / (a1 - a0)
