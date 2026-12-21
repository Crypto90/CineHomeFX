"""Candidates -> final cues. Connects what belongs together and holds back the rest."""
KEEP = 0.35                     # below this confidence a cue needs the AI's word
RESERVED = {"wind", "glow", "mist"}


def end(c):
    return c["t"] + c["dur"]


def breathe(cues):
    """Still air in the two seconds before a big bang makes it feel twice as big."""
    out = list(cues)
    for big in [c for c in cues if c["effect"] == "hit" and c["level"] >= 0.85]:
        for i, c in enumerate(out):
            if c["effect"] in RESERVED and c["t"] < big["t"] - 2 and big["t"] - 2 < end(c) <= big["t"] + 1:
                out[i] = {**c, "dur": round(big["t"] - 2 - c["t"], 2)}
    return out


def thin(cues, effect, per, limit):
    """At most `limit` cues of one kind in any `per` seconds; the strongest stay."""
    kept = []
    for c in sorted((c for c in cues if c["effect"] == effect), key=lambda c: -c["level"]):
        near = sorted([k["t"] for k in kept if abs(k["t"] - c["t"]) < per] + [c["t"]])
        if all(near[i + limit] - near[i] >= per for i in range(len(near) - limit)):
            kept.append(c)
    return [c for c in cues if c["effect"] != effect] + kept


def merge(cues):
    """Join overlapping cues of the same kind and direction; the stronger one wins."""
    out = []
    for c in sorted(cues, key=lambda c: c["t"]):
        twin = next((o for o in reversed(out) if o["effect"] == c["effect"] and c["t"] <= end(o) + (0 if c["effect"] in ("hit", "flash") else 0.3)
                     and all(o.get(k) == c.get(k) for k in ("from", "to", "color"))), None) if "to" not in c else None
        if twin and abs(twin["level"] - c["level"]) <= 0.25:
            stop = max(end(twin), end(c))
            twin["level"] = max(twin["level"], c["level"])
            twin["dur"] = round(stop - twin["t"], 2)
        else:
            out.append(dict(c))
    return out


def direct(candidates, verdict=None):
    """verdict (from the AI, optional): {"drop": [ids], "keep": [ids], "add": [cues]}"""
    verdict = verdict or {}
    drop, keep = set(verdict.get("drop", ())), set(verdict.get("keep", ()))
    cues = []
    for c in candidates:
        if c["id"] in drop or (c["conf"] < KEEP and c["id"] not in keep):
            continue
        cue = {k: v for k, v in c.items() if k != "id"}
        if c["id"] in keep and c["conf"] < KEEP:
            cue.update(why="Von der KI bestätigt", src="ai")
        cues.append(cue)
    cues = merge(cues + list(verdict.get("add", ())))
    cues = thin(thin(breathe(cues), "hit", 10, 5), "flash", 10, 8)
    return [c for c in cues if c["dur"] >= 0.05]
