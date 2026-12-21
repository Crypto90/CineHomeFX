"""Render a 90 s test clip with 5.1 sound and a list of what really happens in it.

It contains traps on purpose: hard cuts to bright shots (not flashes), club music
(bass, but no rumble) and a quiet scene in which nothing must happen.
"""
import json
import os
import subprocess
import sys
import tempfile
import wave

import numpy as np

W, H, FPS, DUR, SR = 640, 360, 24, 90, 48000
rng = np.random.default_rng(7)
Y, X = np.mgrid[0:H, 0:W].astype(np.float32)
HORIZON = 250 + 18 * np.sin(X[0] / 70) + 9 * np.sin(X[0] / 23 + 1)
GROUND = Y > HORIZON

LIGHTNING = [(15.0, 1.0, 1.3), (21.5, 0.7, 1.0), (27.0, 1.0, 0.6)]  # time, strength, thunder delay
FLIGHT, BANK = (32.0, 50.0), (40.0, 44.0)
BOOM = 54.0
CLUB = (64.0, 78.0)
PASSES = [(82.0, 83.6, -1), (86.5, 88.1, 1)]  # start, end, starting side

TRUTH = [
    *[{"effect": "flash", "t": t, "why": "Lightning"} for t, _, _ in LIGHTNING],
    *[{"effect": "rumble", "t": t + d, "why": "Thunder"} for t, _, d in LIGHTNING],
    {"effect": "wind", "t": FLIGHT[0], "dur": FLIGHT[1] - FLIGHT[0], "why": "Flight"},
    {"effect": "flash", "t": BOOM, "why": "Explosion"},
    {"effect": "hit", "t": BOOM, "why": "Explosion"},
    *[{"effect": "wind", "t": a, "dur": b - a, "from": side * 90, "why": "Drive-by"} for a, b, side in PASSES],
]
QUIET = [(0.0, 11.5), (65.0, 77.5)]  # nothing may be triggered here


def fractal(n, octaves):
    spectrum = np.zeros((n, n), np.float32)
    for o in range(octaves):
        c = 4 * 2 ** o
        g = rng.random((c, c), dtype=np.float32)
        idx = np.arange(n) * c / n
        i = idx.astype(int)
        f = idx - i
        f = f * f * (3 - 2 * f)
        j = (i + 1) % c
        top = g[np.ix_(i, i)] * (1 - f) + g[np.ix_(i, j)] * f
        bot = g[np.ix_(j, i)] * (1 - f) + g[np.ix_(j, j)] * f
        spectrum += (top * (1 - f[:, None]) + bot * f[:, None]) / 2 ** o
    spectrum -= spectrum.min()
    return spectrum / spectrum.max()


CLOUD = fractal(1024, 6)
STARS = [(rng.integers(0, W), rng.integers(0, 220), rng.random()) for _ in range(90)]


def sample(u, v):
    return CLOUD[v.astype(int) % 1024, u.astype(int) % 1024]


def tint(gray, dark, bright):
    d, b = np.array(dark, np.float32), np.array(bright, np.float32)
    return d + gray[..., None] * (b - d)


def night(t):
    img = tint(Y / H, (4, 8, 24), (22, 34, 64))
    for x, y, s in STARS:
        img[y, x] += 110 * s * (0.8 + 0.2 * np.sin(t * 2 + x))
    img[(X - 500) ** 2 + (Y - 80) ** 2 < 22 ** 2] = (214, 214, 196)
    img[GROUND] = (5, 7, 10)
    return img


def storm(t):
    img = tint(sample(X + t * 14, Y * 1.6 + 300), (14, 18, 26), (62, 70, 84))
    flash = 0.0
    for start, power, _ in LIGHTNING:
        age = t - start
        if 0 <= age < 0.34:
            flash = power * (1.0 if age < 0.1 else 0.3 if age < 0.16 else 0.85 * (1 - (age - 0.16) / 0.18))
    img += flash * np.array([165, 180, 215], np.float32)
    img[GROUND] = np.array((9, 11, 13)) + flash * np.array([26, 30, 38])
    drops = rng.integers(0, W * (H - 16), 420)
    for k in range(14):
        img.reshape(-1, 3)[drops + k * (W - 0)] += 20
    return img


def flight(t):
    age, rate = t - FLIGHT[0], 0.75
    bank = np.clip(t - BANK[0], 0, BANK[1] - BANK[0])
    shift = bank * 170 + (0.5 * np.sin(bank * np.pi / 2))
    gray = 0
    for layer in range(2):
        phase = (age * rate / np.log(3) + layer / 2) % 1
        s = 3 ** phase
        gray = gray + sample((X - W / 2 + shift * s) * 2.2 / s + 4000 + layer * 377, (Y - H / 2) * 2.2 / s + 4000) * np.sin(phase * np.pi) ** 2
    return tint(gray, (34, 74, 138), (240, 244, 250))


def desert(t):
    img = tint(Y / H, (70, 52, 66), (150, 98, 62))
    img[GROUND] = (46, 32, 24)
    age = t - BOOM
    flicker = 0.85 + 0.15 * np.sin(t * 23) * np.sin(t * 9.1)
    if age >= 0:
        r = np.hypot(X - 400, (Y - 235) * 1.2)
        size = 30 + 190 * (1 - np.exp(-age * 3.2))
        heat = np.exp(-age / 1.7)
        ball = np.clip(1.25 - r / size, 0, 1) * heat * (0.6 + 0.6 * sample(X * 2, Y * 2 - t * 120))
        fire = np.clip(1 - r / 60, 0, 1) * flicker * min(1, age)
        img += (ball * 1.7 + fire * 0.8)[..., None] * np.array([255, 150, 50], np.float32)
        img += 190 * np.exp(-age / 0.12) * np.array([1.0, 0.86, 0.6], np.float32)
    elif t > 51:
        img[225:250, 385:415] = (28, 22, 20)
    return img


def club(t):
    shot = int((t - CLUB[0]) / 2.4)
    if shot % 2 == 0:
        img = tint(X / W, (16, 12, 22), (40, 22, 48))
        img[np.hypot((X - 250) * 1.3, Y - 170) < 75] = (84, 58, 52)
    else:
        img = tint(1 - np.abs(X / W - 0.5), (150, 142, 128), (226, 218, 200))
        img[np.hypot((X - 420) * 1.3, Y - 180) < 70] = (120, 84, 70)
    return img


def road(t):
    img = tint(Y / H, (96, 118, 142), (164, 170, 172))
    img[Y > 230] = (64, 64, 66)
    img[(np.abs(Y - 300) < 3) & ((X // 40) % 2 == 0)] = (200, 200, 190)
    for a, b, side in PASSES:
        if a - 0.2 <= t <= b + 0.2:
            c = W / 2 + side * (W / 2 + 130) * (1 - 2 * (t - a) / (b - a))
            img[(np.abs(X - c) < 110) & (Y > 180) & (Y < 280)] = (150, 34, 30)
    return img


SCENES = [(0, night), (12, storm), (32, flight), (50, desert), (64, club), (78, road)]


def picture(t):
    draw = [fn for start, fn in SCENES if t >= start][-1]
    return np.clip(draw(t) + rng.normal(0, 1.2, (H, W, 1)), 0, 255).astype(np.uint8)


def noise(n, lo, hi):
    f = np.fft.rfftfreq(n, 1 / SR)
    spec = np.fft.rfft(rng.normal(0, 1, n)) * ((f > lo) & (f < hi)) / np.maximum(f, 60) ** 0.35
    x = np.fft.irfft(spec, n)
    return x / np.abs(x).max()


def sound():
    n = DUR * SR
    t = np.arange(n) / SR
    FL, FR, FC, LFE, BL, BR = range(6)
    mix = np.zeros((6, n))
    ramp = lambda a, b, f=0.6: np.clip((t - a) / f, 0, 1) * np.clip((b - t) / f, 0, 1)
    mix[[FL, FR]] += 0.004 * noise(n, 3000, 6000)
    rain, wind = noise(n, 400, 7000), noise(n, 80, 1800)
    for ch in (FL, FR, BL, BR):
        mix[ch] += 0.09 * np.roll(rain, ch * 9001) * ramp(12, 32)
        gain = 0.34 if ch in (FL, FR) else 0.16
        mix[ch] += gain * np.roll(wind, ch * 7001) * ramp(*FLIGHT)
    low = noise(n, 24, 90)
    for start, power, delay in LIGHTNING:
        age = t - start - delay
        env = np.where(age > 0, np.minimum(age / 0.08, 1) * np.exp(-np.maximum(age, 0) / 1.3), 0) * power
        mix[LFE] += 0.5 * low * env
        for ch in (BL, BR):
            mix[ch] += 0.35 * low * env
    age = np.maximum(t - BOOM, 0)
    env = np.where(t >= BOOM, np.exp(-age / 0.9), 0)
    mix[LFE] += 0.95 * low * env
    mix[[FL, FC, FR]] += 0.6 * noise(n, 30, 3000) * np.where(t >= BOOM, np.exp(-age / 0.45), 0)
    beat = (t - CLUB[0]) % 0.5
    kick = np.sin(2 * np.pi * 55 * beat) * np.exp(-beat / 0.09)
    melody = np.sin(2 * np.pi * 440 * 2 ** (np.floor(t * 4) % 5 / 12) * t) * 0.12
    mix[[FL, FR]] += (0.5 * kick + melody) * ramp(*CLUB, 0.02)
    mix[LFE] += 0.25 * kick * ramp(*CLUB, 0.02)
    whoosh = noise(n, 90, 2500)
    for a, b, side in PASSES:
        p = np.clip((t - a) / (b - a), 0, 1)
        env = np.sin(p * np.pi) ** 0.7 * 0.5
        right = p if side < 0 else 1 - p
        mix[FL] += whoosh * env * np.cos(right * np.pi / 2)
        mix[FR] += whoosh * env * np.sin(right * np.pi / 2)
    return (np.clip(mix, -1, 1) * 32000).astype("<i2").T


def main(out):
    with tempfile.TemporaryDirectory() as tmp:
        wav = os.path.join(tmp, "demo.wav")
        with wave.open(wav, "wb") as f:
            f.setnchannels(6)
            f.setsampwidth(2)
            f.setframerate(SR)
            f.writeframes(sound().tobytes())
        ff = subprocess.Popen(
            ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
             "-i", "-", "-channel_layout", "5.1", "-i", wav, "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p",
             "-g", "48", "-c:a", "aac", "-b:a", "384k", "-movflags", "+faststart", "-shortest", out],
            stdin=subprocess.PIPE)
        for i in range(DUR * FPS):
            ff.stdin.write(picture(i / FPS).tobytes())
        ff.stdin.close()
        if ff.wait():
            sys.exit("ffmpeg failed")
    with open(os.path.splitext(out)[0] + ".truth.json", "w", encoding="utf-8") as f:
        json.dump({"events": TRUTH, "quiet": QUIET}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo.mp4"))
