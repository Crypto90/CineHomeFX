"""The effect file: what happens when, independent of any hardware."""
import json
import math
import os
import re

from . import FORMAT

EFFECTS = {
    "wind": "Wind",
    "hit": "Impact",
    "rumble": "Rumble",
    "flash": "Flash",
    "glow": "Light mood",
    "dark": "Darkness",
    "mist": "Mist",
    "spray": "Water spray",
    "warmth": "Heat",
    "cool": "Cold",
    "scent": "Scent",
    "tilt": "Tilt",
    "clear": "Clearing the air",
}

SOURCES = ("signal", "ai", "director", "hand")      # who came up with a cue
MOST = 20_000                                       # cues per file, far more than any film needs

# Degrees around the viewer: 0 = screen, 90 = right, 180 = behind, -90 = left.
DIRECTIONS = {"front": 0.0, "right": 90.0, "back": 180.0, "left": -90.0}


def azimuth(value):
    """Return degrees, "above", or None (= no particular direction)."""
    if value is None or value in ("around", ""):
        return None
    if value == "above":
        return "above"
    if isinstance(value, str) and value in DIRECTIONS:
        return DIRECTIONS[value]
    degrees = float(value)
    if not math.isfinite(degrees):
        raise ValueError(f"direction must be finite: {value!r}")
    return (degrees + 180.0) % 360.0 - 180.0


def event(t, dur, effect, level, *, frm=None, to=None, color=None, why="", src="signal", conf=1.0):
    """Build one validated cue."""
    if effect not in EFFECTS:
        raise ValueError(f"unknown effect: {effect!r}")
    t, dur, level = float(t), float(dur), float(level)
    if not all(map(math.isfinite, (t, dur, level))) or dur <= 0:
        raise ValueError(f"bad timing or level for {effect} at {t}")
    cue = {
        "t": round(max(0.0, t), 2),
        "dur": round(dur, 2),
        "effect": effect,
        "level": round(min(1.0, max(0.0, level)), 2),
    }
    if azimuth(frm) is not None:
        cue["from"] = frm if isinstance(frm, str) else round(azimuth(frm))
    if azimuth(to) is not None:
        cue["to"] = to if isinstance(to, str) else round(azimuth(to))
    if color:
        if not (len(color) == 7 and color[0] == "#"):
            raise ValueError(f"color must look like #rrggbb: {color!r}")
        int(color[1:], 16)
        cue["color"] = color.lower()
    if why:
        cue["why"] = why
    cue["src"] = src
    cue["conf"] = round(min(1.0, max(0.0, float(conf))), 2)
    return cue


def checked(events, duration):
    """Cues from the timeline or from other people: complete, inside the film, each with an id of its own."""
    if not isinstance(events, list) or len(events) > MOST:
        raise ValueError("The list of effects is missing or far too long")
    out, used, n = [], set(), 0
    for e in events:
        try:
            cue = event(e["t"], e["dur"], e["effect"], e["level"], frm=e.get("from"), to=e.get("to"), color=e.get("color"), why=str(e.get("why") or "").strip()[:300],
                        src=e.get("src") if e.get("src") in SOURCES else "signal", conf=e.get("conf", 1.0))
        except (KeyError, TypeError, AttributeError, OverflowError) as x:
            raise ValueError(f"This effect is not complete: {str(e)[:100]}") from x
        if cue["t"] >= duration:
            raise ValueError(f"{EFFECTS[cue['effect']]} at {cue['t']:g} s starts after the end of the film")
        name = e.get("id")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", name) or name in used:
            while (name := f"h{n}") in used:
                n += 1
        used.add(name)
        out.append({"id": name, **cue})
    return sorted(out, key=lambda e: (e["t"], e["effect"]))


def clean(doc):
    """A file from somebody else, rebuilt from the parts we know. Everything unknown stays behind, broken files are refused."""
    def text(value, longest=200):
        return " ".join(value.split())[:longest] if isinstance(value, str) else ""

    def number(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("The effect file contains something that should be a number and is none")
        return round(float(value), 2)
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise ValueError(f"This is not an effect file of the kind {FORMAT}")
    out = {"format": FORMAT, "title": text(doc.get("title")), "duration": number(doc.get("duration"))}
    if not out["title"] or not 0 < out["duration"] <= 86_400:
        raise ValueError("The effect file has no title or no usable length")
    if text(doc.get("series")):
        out["series"] = text(doc["series"])
    try:
        if aka := [text(n) for n in doc.get("aka", [])[:30] if text(n)]:
            out["aka"] = aka
        if timing := {text(app): [[number(f), number(a)] for f, a in points[:50]] for app, points in list(doc.get("timing", {}).items())[:30] if points}:
            out["timing"] = timing
        if scenes := [{"t": number(s["t"]), "end": number(s["end"]), "setting": text(s["setting"])} for s in doc.get("scenes", [])[:5000]]:
            out["scenes"] = scenes
    except (KeyError, TypeError, AttributeError) as x:
        raise ValueError("The head of the effect file is damaged") from x
    if doc.get("edited") is True:
        out["edited"] = True
    return {**out, "events": checked(doc.get("events"), out["duration"])}


def document(title, duration, events):
    events = sorted(events, key=lambda e: (e["t"], e["effect"]))
    return {
        "format": FORMAT,
        "title": title,
        "duration": round(duration, 2),
        "events": [{"id": f"e{i:04d}", **{k: v for k, v in e.items() if k != "id"}} for i, e in enumerate(events, 1)],
    }


def text(doc):
    """One cue per line: easy to read, diff and fix by hand, like subtitles."""
    head = {k: v for k, v in doc.items() if k != "events"}
    lines = [f'  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)},' for k, v in head.items()]
    cues = ",\n".join("    " + json.dumps(e, ensure_ascii=False) for e in doc["events"])
    return "{\n" + "\n".join(lines) + '\n  "events": [\n' + cues + "\n  ]\n}\n"


def save(path, doc):
    """Complete or not at all, because the timeline saves after every change."""
    with open(path + ".part", "w", encoding="utf-8") as f:
        f.write(text(doc))
    os.replace(path + ".part", path)


def load(path):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    if doc.get("format") != FORMAT:
        raise ValueError(f"{path}: expected format {FORMAT}, got {doc.get('format')!r}")
    for e in doc["events"]:  # validates hand-edited files
        event(e["t"], e["dur"], e["effect"], e["level"], frm=e.get("from"), to=e.get("to"), color=e.get("color"))
    return doc
