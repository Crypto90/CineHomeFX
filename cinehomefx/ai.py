"""Scene understanding: an AI looks at stills and decides what the signals cannot know."""
import json
import os
import subprocess

import numpy as np

from .cues import event
from .detect import alike
from .providers import Unusable
from .signals import FPS

SIDES = ["around", "front", "left", "right", "back", "above"]
ADDABLE = ["wind", "rumble", "glow", "dark", "mist", "spray", "warmth", "cool", "scent", "tilt"]

BRIEF = """\
You direct physical effects for a home cinema, like a 4D theatre but with better taste. The audience lies \
on sofas while fans, lamps, shakers, mist, heat and scent devices act on your cues.

For each scene you get one contact sheet (6 stills, left to right, top to bottom, at the listed times), \
measured candidates and sometimes sound descriptions from the subtitles. Candidates come from simple signal \
analysis: timing is accurate to a few hundredths of a second, meaning is not.

Judge each scene:
1. drop: candidate ids that do not belong to something physical in the story world, e.g. score or club music, \
camera moves nobody in the story feels, studio logos, credits, brightness changes from editing.
2. keep: ids of candidates with conf below 0.35 that are real after all. Those are discarded otherwise.
3. add: cues for what the characters feel over time and the signals missed. Rain is mist or spray, snow and \
altitude are cool, fire and desert are warmth, fog is mist, forest or smoke or sea can be scent, riding or \
flying is wind from the direction of travel.

What makes it good:
- Less is more. Most dialogue scenes need nothing. Return empty lists for them.
- Effects follow what the viewpoint character feels, not what is merely visible far away.
- Background cues stay at level 0.2 to 0.5, so that 0.8 and above remains special.
- Prefer a few long, calm cues over many short ones. Slow devices need cues of 6 s or more.
- Do not add flashes or impacts; their timing needs the measured candidates.
Write "setting" and "why" in {language}, a few words each. Times are seconds from the start of the film."""

_CUE = {
    "type": "object", "additionalProperties": False,
    "required": ["t", "dur", "effect", "level", "from", "color", "why"],
    "properties": {
        "t": {"type": "number"}, "dur": {"type": "number"},
        "effect": {"type": "string", "enum": ADDABLE}, "level": {"type": "number", "description": "0 to 1"},
        "from": {"type": "string", "enum": SIDES},
        "color": {"type": "string", "description": "#rrggbb for glow, otherwise empty"},
        "why": {"type": "string"},
    },
}
_IDS = {"type": "array", "items": {"type": "string"}}
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["scenes"],
    "properties": {"scenes": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["scene", "setting", "drop", "keep", "add"],
        "properties": {"scene": {"type": "integer"}, "setting": {"type": "string"}, "drop": _IDS, "keep": _IDS,
                       "add": {"type": "array", "items": _CUE}},
    }}},
}


def split(thumb, duration, shortest=6.0, longest=40.0):
    """Group shots into scenes by comparing pictures; long takes are divided."""
    cuts, later = [0.0], FPS // 4
    for i in range(1, len(thumb) - later):
        # neighbouring frames differ = cut; still different a moment later = not just a flash
        if i / FPS - cuts[-1] >= shortest and alike(thumb[i - 1], thumb[i]) < 0.6 and alike(thumb[i - 1], thumb[i + later]) < 0.6:
            cuts.append(i / FPS)
    if len(cuts) > 1 and duration - cuts[-1] < shortest / 2:
        cuts.pop()
    out = []
    for a, b in zip(cuts, cuts[1:] + [duration]):
        n = int(np.ceil((b - a) / longest))
        out += [(a + (b - a) * k / n, a + (b - a) * (k + 1) / n) for k in range(n)]
    return out


def describe(scenes, candidates, notes):
    out = []
    for n, (a, b) in enumerate(scenes, 1):
        times = [round(a + (b - a) * (k + 0.5) / 6, 2) for k in range(6)]
        mine = [c for c in candidates if a <= c["t"] < b or c["t"] < a < c["t"] + c["dur"]]
        out.append({"scene": n, "start": round(a, 2), "end": round(b, 2), "stills_at": times, "candidates": mine,
                    "sound_notes": [f"{t:.1f}: {text}" for t, text in notes if a <= t < b]})
    return out


def sheet(path, times, out):
    """Six stills in one picture; seeks directly, so it stays quick on long films."""
    inputs = [arg for t in times for arg in ("-ss", f"{t:.2f}", "-i", path)]
    scaled = "".join(f"[{i}:v:0]scale=384:216:force_original_aspect_ratio=decrease,pad=384:216:-1:-1,setsar=1,trim=end_frame=1[s{i}];" for i in range(6))
    grid = "".join(f"[s{i}]" for i in range(6)) + "xstack=inputs=6:layout=0_0|w0_0|w0+w1_0|0_h0|w0_h0|w0+w1_h0"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-nostdin", *inputs, "-filter_complex", scaled + grid,
                    "-frames:v", "1", "-q:v", "4", out], check=True)


def prepare(path, folder, scenes, candidates, notes, progress=lambda done, total: None):
    """Write contact sheets and scene facts. Any capable model, or a person, can answer them."""
    os.makedirs(folder, exist_ok=True)
    described = describe(scenes, candidates, notes)
    for s in described:
        s["sheet"] = f"scene-{s['scene']:04d}.jpg"
        sheet(path, s["stills_at"], os.path.join(folder, s["sheet"]))
        progress(s["scene"], len(described))
    with open(os.path.join(folder, "request.json"), "w", encoding="utf-8") as f:
        json.dump({"brief": BRIEF.format(language="English"), "answer_schema": SCHEMA, "scenes": described}, f, ensure_ascii=False, indent=1)
    return described


def ask(folder, described, provider, progress=lambda done, total: None, tell=print, keep=None):
    """Show the scenes to an AI in small groups and return the combined answer.

    keep: a file that remembers finished scenes, so an interrupted run goes on where it stopped.
    With a local model a whole film can take hours.
    """
    by, answer, done = f"{provider.name}/{provider.model}", [], set()
    print_of = [[s["start"], s["end"], len(s["candidates"])] for s in described] if keep else None
    if keep and os.path.exists(keep):
        with open(keep, encoding="utf-8") as f:
            before = json.load(f)
        if before["by"] == by and before["film"] == print_of:
            answer, done = before["scenes"], set(before["done"])
    open_scenes, n = [s for s in described if s["scene"] not in done], provider.per_request
    todo = [open_scenes[k:k + n] for k in range(0, len(open_scenes), n)]
    progress(len(done), len(described))
    while todo:
        group = todo.pop(0)
        parts = []
        for s in group:
            with open(os.path.join(folder, s["sheet"]), "rb") as f:
                parts.append((json.dumps({x: y for x, y in s.items() if x != "sheet"}, ensure_ascii=False), f.read()))
        try:
            scenes = [s for s in provider.judge(BRIEF.format(language="English"), SCHEMA, parts).get("scenes") or [] if isinstance(s, dict)]
            if len(group) == 1 and len(scenes) == 1:
                scenes[0]["scene"] = group[0]["scene"]          # small models lose count
            if not scenes:
                raise Unusable("empty answer")
            answer += scenes
        except Unusable as e:
            if len(group) > 1:                                  # one difficult scene must not cost the others
                todo[:0] = [group[:len(group) // 2], group[len(group) // 2:]]
                continue
            tell(f"Scene {group[0]['scene']}: no usable answer ({e}), using measured cues only")
        done |= {s["scene"] for s in group}
        if keep:
            with open(keep, "w", encoding="utf-8") as f:
                json.dump({"by": by, "film": print_of, "scenes": answer, "done": sorted(done)}, f, ensure_ascii=False)
        progress(len(done), len(described))
    return {"scenes": answer}


def verdict(answer, described, candidates):
    """Check the answer against the scenes; anything malformed or out of range is ignored."""
    known, spans = {c["id"] for c in candidates}, {s["scene"]: (s["start"], s["end"]) for s in described}
    out = {"drop": [], "keep": [], "add": [], "settings": [], "ignored": 0}
    judged = [s for s in answer.get("scenes", []) if isinstance(s, dict) and s.get("scene") in spans]
    out["ignored"] = len(answer.get("scenes", [])) - len(judged)
    for s in sorted(judged, key=lambda s: s["scene"]):
        start, stop = spans[s["scene"]]
        setting = str(s.get("setting") or "")
        last = out["settings"][-1] if out["settings"] else None
        if last and last["setting"] == setting and last["end"] == start:
            last["end"] = stop
        else:
            out["settings"].append({"t": start, "end": stop, "setting": setting})
        for field in ("drop", "keep"):
            out[field] += [i for i in s.get(field) or [] if isinstance(i, str) and i in known]
        for c in s.get("add") or []:
            try:
                t, until = max(start, float(c["t"])), min(stop, float(c["t"]) + float(c["dur"]))
                if c["effect"] not in ADDABLE:
                    raise ValueError(c["effect"])
                out["add"].append(event(t, until - t, c["effect"], c["level"], frm=c.get("from"),
                                        color=c.get("color") or None, why=str(c.get("why") or ""), src="ai", conf=0.8))
            except (AttributeError, KeyError, TypeError, ValueError):
                out["ignored"] += 1
    return out
