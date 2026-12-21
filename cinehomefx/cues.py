"""The effect file: what happens when, independent of any hardware."""
import json
import math

from . import FORMAT

EFFECTS = {
    "wind": "Wind",
    "hit": "Schlag",
    "rumble": "Grollen",
    "flash": "Blitz",
    "glow": "Lichtstimmung",
    "dark": "Dunkelheit",
    "mist": "Nebel",
    "spray": "Wasserspritzer",
    "warmth": "Wärme",
    "cool": "Kälte",
    "scent": "Duft",
    "tilt": "Neigung",
    "clear": "Luft klären",
}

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


def document(title, duration, events):
    events = sorted(events, key=lambda e: (e["t"], e["effect"]))
    return {
        "format": FORMAT,
        "title": title,
        "duration": round(duration, 2),
        "events": [{"id": f"e{i:04d}", **{k: v for k, v in e.items() if k != "id"}} for i, e in enumerate(events, 1)],
    }


def save(path, doc):
    """One cue per line: easy to read, diff and fix by hand, like subtitles."""
    head = {k: v for k, v in doc.items() if k != "events"}
    lines = [f'  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)},' for k, v in head.items()]
    cues = ",\n".join("    " + json.dumps(e, ensure_ascii=False) for e in doc["events"])
    with open(path, "w", encoding="utf-8") as f:
        f.write("{\n" + "\n".join(lines) + '\n  "events": [\n' + cues + "\n  ]\n}\n")


def load(path):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    if doc.get("format") != FORMAT:
        raise ValueError(f"{path}: expected format {FORMAT}, got {doc.get('format')!r}")
    for e in doc["events"]:  # validates hand-edited files
        event(e["t"], e["dur"], e["effect"], e["level"], frm=e.get("from"), to=e.get("to"), color=e.get("color"))
    return doc
