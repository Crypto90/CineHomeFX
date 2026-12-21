"""Cues + room -> what each device has to do, and when to switch it.

Slow devices are switched early so the effect arrives on time. Missing devices are
replaced by the next best thing. Nothing here talks to hardware.
"""
import json
import math
import os

from .cues import EFFECTS, azimuth

with open(os.path.join(os.path.dirname(__file__), "catalog.json"), encoding="utf-8") as _f:
    CATALOG = {k: v for k, v in json.load(_f).items() if not k.startswith("_")}

# Without a suitable device: effect -> [(replacement, share of the level, colour)]
STAND_INS = {
    "spray": [("mist", 0.8, None), ("wind", 0.5, None)],
    "cool": [("wind", 0.5, None), ("glow", 0.35, "#5aa0ff")],
    "warmth": [("glow", 0.6, "#ff7a2a")],
    "hit": [("tilt", 0.5, None)],
    "tilt": [("wind", 0.5, None)],
}
STAND_IN_WORTH = 0.35
LIGHT = {"flash", "glow", "dark"}
DIRECTED = {"wind", "spray", "warmth", "tilt"} | LIGHT      # for the rest it does not matter where it comes from
STRONG_ENOUGH = 0.35        # an on/off fan stays off for anything weaker
FAINT = 0.2                 # for scent, warmth and the like, weak is still welcome


def settings(device):
    """Catalog defaults plus whatever the room profile overrides."""
    kind = CATALOG.get(device["type"])
    if kind is None:
        raise ValueError(f"unknown device type: {device['type']!r}")
    return {**kind, **device}


def bearing(room, dev):
    """Where the device sits as seen from the middle of the seats."""
    if dev.get("above"):
        return "above"
    seats = room["seats"]
    x = sum(s["x"] for s in seats) / len(seats)
    y = sum(s["y"] for s in seats) / len(seats)
    dx, dy = dev["x"] - x, y - dev["y"]
    return None if math.hypot(dx, dy) < 0.3 else math.degrees(math.atan2(dx, dy))


def match(want, have):
    """1 = effect comes from exactly there, 0 = from the wrong side."""
    if want is None or have is None or want == have:
        return 1.0
    if "above" in (want, have):
        return 0.5
    off = abs((want - have + 180) % 360 - 180)
    return max(0.0, math.cos(math.radians(min(off, 180) * 0.75)))


def quantise(dev, wanted, peak, effect="wind"):
    """Setting of the device (0..1) that gets closest to the wanted strength."""
    if dev["control"] == "onoff":
        return 1.0 if wanted >= (STRONG_ENOUGH if effect == "wind" else FAINT) else 0.0
    value = min(1.0, wanted / peak)
    if dev["control"] == "steps":
        return min(dev["steps"], key=lambda s: abs(s - value)) if value >= min(dev["steps"]) / 2 else 0.0
    return round(value * 20) / 20


def legs(cue):
    """A cue that travels (from -> to) becomes three short ones."""
    a, b = azimuth(cue.get("from")), azimuth(cue.get("to"))
    if b is None or a is None or "above" in (a, b):
        return [(cue["t"], cue["dur"], a)]
    part = cue["dur"] / 3
    middle = 0.0 if abs(a) <= 90 and abs(b) <= 90 else (a + b) / 2     # sweeps pass in front
    return [(cue["t"] + i * part, max(part, 0.6), d) for i, d in enumerate((a, middle, b))]


def too_slow(dev, dur):
    """Would the effect come too late, start noticeably early, or outstay its welcome?"""
    return (dev["spin_up"] > max(4.0, 1.2 * dur) or (dev["spin_up"] > 1.0 and dur < 0.4 * dev["spin_up"])
            or dev.get("min_on", 0) > 1.5 * dur + 5)


def safe_flashes(cues, limits):
    """Never more than N flashes in any second: photosensitive epilepsy."""
    if not limits.get("flash", True):
        return [c for c in cues if c["effect"] != "flash"], sum(c["effect"] == "flash" for c in cues)
    most, kept = int(limits.get("max_flashes_per_s", 3)), []
    flashes = sorted((c for c in cues if c["effect"] == "flash"), key=lambda c: c["t"])
    for c in flashes:
        if sum(c["t"] - k["t"] < 1.0 for k in kept) < most:
            kept.append(c)
    return [c for c in cues if c["effect"] != "flash"] + kept, len(flashes) - len(kept)


def use(room, devices, cue, effect, level, color, note):
    """Put one cue on all fitting devices. Returns how well it can be felt (0..1)."""
    best, slow = 0.0, False
    for start, dur, want in legs(cue):
        able = []
        for dev in devices:
            peak = dev["provides"].get(effect)
            if not peak:
                continue
            if too_slow(dev, cue["dur"]):
                slow = True
                continue
            able.append((dev, peak, match(want, bearing(room, dev)) if effect in DIRECTED else 1.0))
        if not able:
            continue
        top = max(m for *_, m in able)
        for dev, peak, m in able:
            if top >= 0.5 and m < (0.2 if effect in LIGHT else 0.4):
                continue               # a better placed device takes this one
            share = max(m, 0.5) if effect in LIGHT else (m if top >= 0.5 else 0.6)
            value = quantise(dev, level * share, peak, effect)
            if not value:
                continue
            lead = dev["spin_up"]
            dev["blocks"].append({
                "from": start - lead, "to": max(start + dur - 0.5 * dev["spin_down"], start - lead + 0.1, start + 0.1 * dur),
                "value": value, "effect": effect, "cue": cue["id"], "note": note,
                **({"color": color} if color and effect in LIGHT else {})})
            given, wanted = value * peak, max(level, 0.05)
            best = max(best, min(given, wanted) / max(given, wanted) * (0.4 + 0.6 * m))
    return best, slow


def tidy(dev, limits):
    """Turn overlapping blocks into a clean switching list that respects the device."""
    blocks = sorted(dev["blocks"], key=lambda b: b["from"])
    for b in blocks:
        b["from"] = max(0.0, b["from"])
        if dev.get("max_on"):
            b["to"] = min(b["to"], b["from"] + dev["max_on"])
        b["to"] = max(b["to"], b["from"] + dev.get("min_on", 0.05))
    if "mist" in dev["provides"]:
        budget = limits.get("mist_seconds", 600)
        for b in sorted(blocks, key=lambda b: -b["value"]):
            length = b["to"] - b["from"]
            if length > budget:
                b["value"] = 0.0
            else:
                budget -= length
        blocks = [b for b in blocks if b["value"]]
    edges = sorted({round(t, 2) for b in blocks for t in (b["from"], b["to"])})
    steps = []
    for a, z in zip(edges, edges[1:]):
        live = [b for b in blocks if b["from"] < (a + z) / 2 < b["to"]]
        if not live:
            continue
        lead = max(live, key=lambda b: (b["effect"] == "flash", b["value"]))
        step = {"from": a, "to": z, "value": lead["value"], "effect": lead["effect"], "cue": lead["cue"], "note": lead["note"],
                **({"color": lead["color"]} if "color" in lead else {})}
        last = steps[-1] if steps else None
        if last and a - last["to"] < dev.get("min_off", 0.01) and all(last.get(k) == step.get(k) for k in ("value", "effect", "color")):
            last["to"] = z
        else:
            steps.append(step)
    return steady(dev, steps)


def steady(dev, steps):
    """Do not slow down for a pause shorter than the device could follow anyway."""
    shortest = (dev["spin_up"] + dev["spin_down"]) / 2 if dev["spin_up"] >= 1 and not dev.get("max_on") else 0
    out = []
    for i, s in enumerate(steps):
        after = steps[i + 1] if i + 1 < len(steps) else None
        if out and after and s["to"] - s["from"] < shortest and s["value"] < min(out[-1]["value"], after["value"]):
            s = {**s, "value": min(out[-1]["value"], after["value"])}
        if out and 0 < s["from"] - out[-1]["to"] < shortest:
            out[-1]["to"] = s["from"]
        out.append(dict(s))
    return out


def validate(room):
    """Complain in plain words about a room profile that cannot work."""
    def number(value, low, high, what):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{what} muss eine Zahl zwischen {low} und {high} sein")
    if not isinstance(room, dict) or not isinstance(room.get("size"), dict):
        raise ValueError("Dem Raum fehlt die Größe")
    number(room["size"].get("w"), 1, 30, "Die Breite")
    number(room["size"].get("d"), 1, 30, "Die Tiefe")
    if not isinstance(room.get("seats"), list) or not room["seats"]:
        raise ValueError("Der Raum braucht mindestens einen Sitzplatz")
    for where in room["seats"] + [d for d in room.get("devices", []) if isinstance(d, dict)]:
        number(where.get("x") if isinstance(where, dict) else None, 0, room["size"]["w"], "Jede Position (x)")
        number(where.get("y"), 0, room["size"]["d"], "Jede Position (y)")
    if not isinstance(room.get("devices"), list):
        raise ValueError("Dem Raum fehlt die Geräteliste")
    seen = set()
    for d in room["devices"]:
        if not isinstance(d, dict) or d.get("type") not in CATALOG:
            raise ValueError(f"Unbekannter Gerätetyp: {d.get('type') if isinstance(d, dict) else d!r}")
        if not isinstance(d.get("id"), str) or not d["id"] or d["id"] in seen:
            raise ValueError("Jedes Gerät braucht eine eigene Kennung")
        seen.add(d["id"])
    for effect, factor in (room.get("strength") or {}).items():
        if effect not in EFFECTS:
            raise ValueError(f"Unbekannter Effekt bei der Stärke: {effect}")
        number(factor, 0, 2, f"Die Stärke für {EFFECTS[effect]}")
    return room


def plan(doc, room):
    devices = [{**settings(d), "blocks": []} for d in room["devices"] if d.get("enabled", True)]
    limits, strength = room.get("limits", {}), room.get("strength") or {}
    cues, unsafe = safe_flashes(doc["events"], limits)
    results, worth, reached = {}, 0.0, 0.0
    for cue in sorted(cues, key=lambda c: c["t"]):
        factor = strength.get(cue["effect"], 1.0)
        if factor <= 0:                              # switched off by the owner: neither played nor missed
            results[cue["id"]] = {"how": "off", "felt": 0.0}
            continue
        level = min(1.0, cue["level"] * factor)
        felt, slow = use(room, devices, cue, cue["effect"], level, cue.get("color"), cue.get("why", ""))
        how = "ok"
        if felt < 0.05:
            how, felt = "slow" if slow else "missing", 0.0
            for other, share, color in STAND_INS.get(cue["effect"], []):
                if strength.get(other, 1.0) <= 0:
                    continue                         # no orange light as a stand-in if light moods are off
                got, _ = use(room, devices, cue, other, level * share, color, f"Ersatz für {EFFECTS[cue['effect']]}: {cue.get('why', '')}")
                if got > 0.05:
                    how, felt = "stand-in", STAND_IN_WORTH
                    break
        weight = cue["level"] * min(cue["dur"], 12) ** 0.35
        worth += weight
        reached += weight * felt
        results[cue["id"]] = {"how": how, "felt": round(felt, 2)}
    scents = [c for c in cues if c["effect"] == "scent" and results[c["id"]]["how"] == "ok"]
    for c in scents:                    # scent has to leave again before the next scene
        use(room, devices, {"id": c["id"], "t": c["t"] + c["dur"] + 1, "dur": 30.0}, "clear", 1.0, None, "Duft wieder aus der Luft filtern")
    out = []
    for dev in devices:
        out.append({"id": dev["id"], "bearing": bearing(room, dev), "spin_up": dev["spin_up"], "spin_down": dev["spin_down"],
                    "provides": dev["provides"], "live_audio": bool(dev.get("live_audio")), "steps": tidy(dev, limits)})
    return {"devices": out, "cues": results, "coverage": round(reached / worth, 3) if worth else 1.0, "flashes_removed": unsafe}


def advice(doc, room, top=3):
    """Which single purchase would improve this film the most in this room?"""
    if not room["seats"]:
        return []
    now = plan(doc, room)["coverage"]
    w, d = room["size"]["w"], room["size"]["d"]
    x = sum(s["x"] for s in room["seats"]) / len(room["seats"])
    y = sum(s["y"] for s in room["seats"]) / len(room["seats"])
    spots = {"vorne": (x, max(0.3, y - 2.3)), "links": (0.3, y), "rechts": (w - 0.3, y), "hinten": (x, d - 0.2)}
    best = {}
    for kind, info in CATALOG.items():
        directed = "wind" in info["provides"] and info["provides"]["wind"] >= 0.3 and not info.get("above")
        at_seat = {"rumble", "tilt"} & set(info["provides"])
        for where, (px, py) in (spots if directed else {"": (x, y + 0.35) if at_seat else spots["vorne"]}).items():
            trial = {"id": "_trial", "type": kind, "x": px, "y": py}
            gain = plan(doc, {**room, "devices": room["devices"] + [trial]})["coverage"] - now
            key = tuple(sorted(info["provides"]))       # similar devices compete for one slot
            if gain > 0.01 and gain > best.get(key, {"gain": 0})["gain"] + 0.005:
                best[key] = {"type": kind, "label": info["label"], "where": where, "x": round(px, 2), "y": round(py, 2), "gain": round(gain, 3)}
    return sorted(best.values(), key=lambda b: -b["gain"])[:top]
