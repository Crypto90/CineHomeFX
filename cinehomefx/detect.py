"""Signals -> candidate cues. Finds physical events; knows nothing about the story."""
import numpy as np

from .cues import event
from .signals import AFPS, FPS

MUSIC = "Bass im festen Takt, vermutlich Musik"


def runs(mask, gap=0, shortest=1):
    """Start/end index of every stretch of True, bridging short gaps."""
    edges = np.flatnonzero(np.diff(np.concatenate([[0], mask.astype(np.int8), [0]])))
    out = []
    for a, b in zip(edges[::2], edges[1::2]):
        if out and a - out[-1][1] <= gap:
            out[-1][1] = b
        else:
            out.append([a, b])
    return [(a, b) for a, b in out if b - a >= shortest]


def smooth(x, n):
    pad = np.pad(x, (n // 2, n - 1 - n // 2), mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(pad, n), axis=1)


def alike(a, b):
    a, b = a.astype(np.float32).ravel(), b.astype(np.float32).ravel()
    a, b = a - a.mean(), b - b.mean()
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-6))


def at(i):
    return i / AFPS + 0.03


def loudness(a):
    """What "loud" means in this film, for bass and for everything above it."""
    return float(np.percentile(np.maximum(a["low"], a["mid"]), 95)), float(np.percentile(a["mid"], 95))


def music_mask(a, ref):
    """Regular bass beats over several seconds are music, not impacts."""
    low = a["low"]
    rise = low - np.minimum.reduce([np.roll(low, k) for k in (2, 3, 4)])
    onset = [x for x, _ in runs((rise > 8) & (low > ref - 20), gap=2)]
    mask = np.zeros(len(low), bool)
    for i in range(len(onset) - 7):
        steps = np.diff(onset[i:i + 8])
        if 0.22 * AFPS < np.median(steps) < 1.3 * AFPS and np.abs(steps - np.median(steps)).max() <= 0.14 * np.median(steps) + 1:
            mask[max(0, onset[i] - 5): onset[i + 7] + 20] = True
    return mask


def bass(a, ref):
    low, mid, lfe = a["low"], a["mid"], a["lfe"]
    music = music_mask(a, ref)
    top = max(float(np.percentile(low, 99.8)), ref + 6)
    # Effects sit on the effects channel, film music mostly in the front speakers.
    has_lfe = lfe.max() > -60
    strong = float(np.percentile(lfe, 99.8)) - 7
    rise = lambda x, i: x[i:i + 4].max() - x[max(0, i - 8):max(1, i - 1)].min()
    out = []
    for s, e in runs((low > max(-40, ref - 10)) & (low > mid - 6), gap=8, shortest=4):
        level = lambda loud: np.clip(0.35 + (loud - (ref - 10)) / (top - ref + 10) * 0.65, 0.3, 1)
        if music[s:e].mean() > 0.3:
            conf, why = 0.2, MUSIC
        elif not has_lfe:
            conf, why = 0.6, "Tiefbass"
        elif lfe[s:e].max() > strong or low[s:e].max() > ref + 5:
            conf, why = 0.9, "Tiefbass"
        else:
            conf, why = 0.3, "Bass, aber kaum auf dem Effektkanal, vielleicht Filmmusik"
        if rise(low, s) > 12 and rise(mid, s) > 10:
            out.append(event(at(s) - 0.04, 0.4, "hit", level(low[s:s + 10].max()), why=MUSIC if conf == 0.2 else "Schlagartiger Knall", conf=max(conf, 0.6) if conf > 0.2 else conf))
        if e - s > 0.6 * AFPS:
            out.append(event(at(s), (e - s) / AFPS, "rumble", level(np.percentile(low[s:e], 80)), why=why, conf=conf))
    return out


def tint(now, before):
    color = np.maximum(now - before, 0)
    return "#" + "".join(f"{round(255 * c):02x}" for c in color / max(color.max(), 1e-6))


def flashes(v):
    luma, thumb, rgb = v["luma"], v["thumb"], v["rgb"]
    out, skip = [], 0
    for i in range(3, len(luma) - 3):
        if i < skip or luma[i] - luma[i - 2] < 0.1:
            continue
        base = float(np.median(luma[max(0, i - 8):i - 1]))
        peak = i + int(np.argmax(luma[i:i + 4]))
        jump = float(luma[peak] - base)
        if jump < 0.12:
            continue
        tail = luma[peak:peak + FPS]
        back = np.flatnonzero(tail < base + 0.35 * jump)
        end = peak + (int(back[0]) if len(back) else len(tail))
        after = min(end + 3, len(thumb) - 1)
        if len(back) and alike(thumb[i - 3], thumb[after]) > 0.75:
            out.append(event((i - 1) / FPS, max(0.1, min(0.8, (end - i + 1) / FPS)), "flash", 0.3 + jump * 1.1,
                             color=tint(rgb[peak], np.median(rgb[max(0, i - 8):i - 1], axis=0)), why="Kurzer Lichtblitz", conf=0.9))
            skip = end + 2
        else:
            skip = i + 3          # a cut to a brighter shot
    return out


def flames(v, a, ref):
    """Fire that bursts into the picture: orange area out of nothing, flickering, and loud.
    A sunset is orange as well, but it neither flickers nor roars."""
    fire, luma, rgb, out = v["fire"], v["luma"], v["rgb"], []
    before = np.array([np.median(fire[max(0, i - 2 * FPS):i]) if i else 0 for i in range(0, len(fire), 6)]).repeat(6)[:len(fire)]
    for s, e in runs((fire > before + 0.02) & (fire > 0.02), gap=FPS // 3, shortest=FPS // 4):
        part = fire[s:e]
        if part.max() < 0.06 or part.std() < 0.35 * part.mean():
            continue
        loud = a["low"][max(0, int(s / FPS * AFPS) - 6):int(e / FPS * AFPS) + 1]
        growth = max(fire[min(len(fire) - 1, i + FPS // 2)] - fire[i] for i in range(max(0, s - 6), e))
        if not len(loud) or loud.max() < ref + 3 or growth < 0.06:
            continue
        start = max(3, s)
        early = luma[max(0, s - 6):s + 3]
        if len(early) > 2 and np.diff(early).max() > 0.08:      # light may hit a moment before the flames fill the picture
            start = max(0, s - 6) + int(np.argmax(np.diff(early))) + 1
        t, dur, level = (start - 1) / FPS, max(1.0, (e - start) / FPS), np.clip(0.55 + part.max() * 1.5, 0.6, 1)
        glare = tint(rgb[start:start + 6].max(0), np.median(rgb[max(0, start - 10):start], axis=0))
        add = lambda dt, d, fx, lv, why, **k: out.append(event(t + dt, d, fx, lv, why=why, conf=0.75, **k))
        add(0, 0.25, "flash", level, "Feuer schlägt auf", color=glare)
        add(0.1, dur + 0.5, "glow", 0.8 * level, "Feuerschein", color="#ff7a2a")
        add(0.15, min(dur, 2.5), "wind", 0.9 * level, "Heiße Druckwelle", frm="front")
        add(0.3, dur + 1.0, "warmth", level, "Hitze des Feuers")
    return out


def camera(v, a, ref):
    """Sustained movement through space becomes head wind from where we are going."""
    zoom, pan, fit = (smooth(v[k], 13) for k in ("zoom", "pan", "fit"))
    out = []
    for s, e in runs((zoom > 0.22) & (fit > 0.2), gap=FPS // 2, shortest=int(1.2 * FPS)):
        pieces, step = [], 2 * FPS
        for p in range(s, e, step):
            q = e if e - p < 1.5 * step else p + step
            degrees = float(np.rad2deg(np.arctan2(-1.5 * np.median(pan[p:q]), np.median(zoom[p:q]))))
            if pieces and abs(pieces[-1][2] - degrees) < 20:
                pieces[-1][1] = q
            else:
                pieces.append([p, q, degrees])
            if q == e:
                break
        for p, q, degrees in pieces:
            speed = float(np.median(zoom[p:q]))
            level, conf, why = np.clip(0.3 + 0.55 * speed, 0.3, 1), 0.8, "Schnelle Vorwärtsbewegung"
            heard = a["mid"][int(p / FPS * AFPS):int(q / FPS * AFPS)] if a is not None else []
            if len(heard) and np.median(heard) < ref - 15 or speed < 0.35:
                level, conf, why = level * 0.7, 0.3, "Ruhige Kamerafahrt nach vorne"
            out.append(event(p / FPS, (q - p) / FPS, "wind", level, frm=degrees, why=why, conf=conf))
    return out


def passes(a, ref):
    """Something loud crosses from one side to the other."""
    az, mid, w, out, last = a["azimuth"], a["mid"], 15, [], -99
    for i in range(w, len(az) - w):
        if i - last < 2 * w or az[i - 1] * az[i] > 0 or mid[i - 2:i + 3].max() < ref - 15:
            continue
        pre, post = np.mean(az[i - w:i]), np.mean(az[i:i + w])
        edges = (mid[i - w] + mid[i + w - 1]) / 2
        if pre * post < 0 and min(abs(pre), abs(post)) > 10 and a["direct"][i - w:i + w].mean() > 0.5 and mid[i - 2:i + 3].max() > edges + 2:
            sides = ("left", "right") if pre < 0 else ("right", "left")
            level = np.clip(0.75 + (mid[i - 2:i + 3].max() - ref) / 30, 0.4, 0.9)
            out.append(event(at(i) - 0.7, 1.4, "wind", level, frm=sides[0], to=sides[1], why="Etwas rast vorbei", conf=0.85))
            last = i
    return out


def hiss(a, ref):
    flat = smooth(a["flat"], 25)
    return [event(at(s), (e - s) / AFPS, "wind", 0.3, why="Anhaltendes Rauschen (Regen, Wind, Meer?)", conf=0.4)
            for s, e in runs((flat > 0.3) & (smooth(a["mid"], 25) > ref - 20), gap=25, shortest=int(3 * AFPS))]


def candidates(v, a):
    found = flashes(v)
    ref = 0.0
    if a is not None:
        boom, ref = loudness(a)
        found += bass(a, boom) + passes(a, ref) + hiss(a, ref) + flames(v, a, boom)
    found += camera(v, a, ref)
    found.sort(key=lambda c: c["t"])
    # ids say what and when, so answers stay valid when the detection learns something new
    return [{"id": f"{c['effect']}@{c['t']:.2f}", **c} for c in found]
