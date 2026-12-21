"""Measure picture and sound. Streams through ffmpeg, so full-length films fit in memory."""
import json
import re
import subprocess

import numpy as np

FPS = 24                 # analysis rate for the picture
W, H = 96, 54
TW, TH = 16, 9           # thumbnails for "is this still the same shot?"
SR, HOP, NFFT = 16000, 640, 1024
AFPS = SR / HOP          # 25 sound frames per second

# ffmpeg channel order per layout, as degrees around the viewer. None = no direction.
LAYOUTS = {
    1: [0], 2: [-45, 45],
    6: [-30, 30, 0, "LFE", -110, 110],
    8: [-30, 30, 0, "LFE", -150, 150, -90, 90],
}


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
        capture_output=True, text=True)
    if out.returncode:
        raise ValueError(f"cannot read {path}: {out.stderr.strip()}")
    info = json.loads(out.stdout)
    streams = info["streams"]
    video = next((s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    if video is None:
        raise ValueError(f"{path}: no video track")
    text = {"subrip", "ass", "ssa", "mov_text", "webvtt"}
    subs = [i for i, s in enumerate(s for s in streams if s["codec_type"] == "subtitle") if s["codec_name"] in text]
    return {
        "duration": float(info["format"]["duration"]),
        "channels": int(audio["channels"]) if audio else 0,
        "subtitle": subs[0] if subs else None,
    }


def _read(cmd, size):
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-nostdin", *cmd, "-"], stdout=subprocess.PIPE)
    try:
        while chunk := proc.stdout.read(size):
            yield chunk
    finally:
        proc.stdout.close()
        if proc.wait() not in (0, -13, 255):
            raise RuntimeError("ffmpeg could not decode the file")


def picture(path, progress=lambda seconds: None):
    """Brightness, colour, thumbnails and camera motion for every frame."""
    xs = (np.arange(W, dtype=np.float32) - (W - 1) / 2)[None, None, 1:-1]
    ys = (np.arange(H, dtype=np.float32) - (H - 1) / 2)[None, 1:-1, None]
    keep = {k: [] for k in ("rgb", "thumb", "pan", "zoom", "fit", "change", "fire")}
    last, done, frame = None, 0, W * H * 3
    for raw in _read(["-i", path, "-map", "0:v:0", "-vf", f"fps={FPS},scale={W}:{H}:flags=area",
                      "-pix_fmt", "rgb24", "-f", "rawvideo"], frame * 240):
        rgb = np.frombuffer(raw[: len(raw) // frame * frame], np.uint8).reshape(-1, H, W, 3)
        if not len(rgb):
            break
        f = rgb.astype(np.float32) / 255
        gray = f @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        keep["rgb"].append(f.mean((1, 2)))
        red, green, blue = f[..., 0], f[..., 1], f[..., 2]
        keep["fire"].append(((red > 0.75) & (red - blue > 0.3) & (red >= green) & (green > 0.3)).mean((1, 2)))   # share of the picture
        keep["thumb"].append((gray.reshape(-1, TH, H // TH, TW, W // TW).mean((2, 4)) * 255).astype(np.uint8))

        soft = gray.copy()
        for axis in (1, 2):
            soft = (np.roll(soft, 1, axis) + 2 * soft + np.roll(soft, -1, axis)) / 4
        seq = np.concatenate([soft[:1] if last is None else last, soft])
        last = soft[-1:]
        a, b = seq[:-1], seq[1:]
        # brightness changes must not look like motion
        a, b = a - a.mean((1, 2), keepdims=True), b - b.mean((1, 2), keepdims=True)
        mid, dt = (a + b) / 2, (b - a)[:, 1:-1, 1:-1]
        gx = (mid[:, 1:-1, 2:] - mid[:, 1:-1, :-2]) / 2
        gy = (mid[:, 2:, 1:-1] - mid[:, :-2, 1:-1]) / 2
        basis = np.stack([gx, gy, gx * xs + gy * ys], 1).reshape(len(a), 3, -1)
        target = -dt.reshape(len(a), -1, 1)
        ata = basis @ basis.transpose(0, 2, 1) + np.eye(3, dtype=np.float32) * 1e-4
        sol = np.linalg.solve(ata, basis @ target)[..., 0]
        left = target[..., 0] - np.einsum("nk,nkp->np", sol, basis)
        energy = (target[..., 0] ** 2).sum(1)
        keep["pan"].append(sol[:, 0] / W * FPS)              # screen widths per second
        keep["zoom"].append(sol[:, 2] * FPS)                 # growth per second, + = moving forward
        keep["fit"].append(np.where(energy > 0.02, 1 - (left ** 2).sum(1) / np.maximum(energy, 1e-9), 0))
        keep["change"].append(np.abs(b - a).mean((1, 2)))
        done += len(rgb)
        progress(done / FPS)
    out = {k: np.concatenate(v) for k, v in keep.items()}
    out["luma"] = out["rgb"] @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    return out


def sound(path, channels, progress=lambda seconds: None):
    """Bass, mid level, noisiness and direction, 25 times per second."""
    if not channels:
        return None
    layout = LAYOUTS.get(channels)
    downmix = [] if layout else ["-ac", "2"]
    layout, channels = (layout, channels) if layout else (LAYOUTS[2], 2)
    freq = np.fft.rfftfreq(NFFT, 1 / SR)
    low, mid = (freq >= 20) & (freq <= 120), (freq >= 250) & (freq <= 5000)
    window = np.hanning(NFFT).astype(np.float32)
    scale = 2 / window.sum()
    angles = np.array([np.deg2rad(a) if a != "LFE" else 0 for a in layout])
    speakers = np.array([a != "LFE" for a in layout])
    weight = np.where(speakers, 1.0, 10 ** (10 / 10))   # cinemas play LFE 10 dB louder
    keep = {k: [] for k in ("low", "mid", "flat", "azimuth", "direct", "lfe")}
    rest, done = np.zeros((0, channels), np.float32), 0
    for raw in _read(["-i", path, "-map", "0:a:0", *downmix, "-ar", str(SR), "-f", "f32le"], HOP * 4 * channels * 1000):
        x = np.frombuffer(raw[: len(raw) // (4 * channels) * 4 * channels], np.float32).reshape(-1, channels)
        x = np.concatenate([rest, x])
        n = (len(x) - NFFT) // HOP + 1
        if n <= 0:
            rest = x
            continue
        rest = x[n * HOP:]
        idx = np.arange(NFFT)[None] + HOP * np.arange(n)[:, None]
        power = np.abs(np.fft.rfft(x[idx] * window[None, :, None], axis=1) * scale) ** 2   # time, freq, channel
        keep["low"].append((power[:, low].sum(1) * weight).sum(1))
        keep["lfe"].append(power[:, low][..., ~speakers].sum((1, 2)))      # effects channel alone, 0 if there is none
        m = power[:, mid][..., speakers]
        per_channel = m.sum(1)
        total = per_channel.sum(1)
        keep["mid"].append(total)
        spec = m.sum(2) + 1e-14
        keep["flat"].append(np.exp(np.log(spec).mean(1)) / spec.mean(1))
        vec = (per_channel * np.exp(1j * angles[speakers])).sum(1)
        keep["azimuth"].append(np.rad2deg(np.angle(vec)))
        keep["direct"].append(np.abs(vec) / np.maximum(total, 1e-12))
        # in plain stereo the balance is all there is: stretch it to the full left-right range
        if channels == 2:
            keep["azimuth"][-1] = 90 * (per_channel[:, 1] - per_channel[:, 0]) / np.maximum(total, 1e-12)
        done += n
        progress(done / AFPS)
    if not done:
        return None
    out = {k: np.concatenate(v) for k, v in keep.items()}
    for k in ("low", "mid", "lfe"):
        out[k] = 10 * np.log10(out[k] + 1e-12)
    return out


def subtitles(path, stream):
    """Sound descriptions such as "[thunder rumbling]" from an embedded text track."""
    if stream is None:
        return []
    srt = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-map", f"0:s:{stream}", "-f", "srt", "-"],
                         capture_output=True, text=True, errors="replace").stdout
    cues = []
    for block in re.split(r"\n\s*\n", srt):
        m = re.search(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->", block)
        if m:
            h, mi, s, ms = map(int, m.groups())
            for note in re.findall(r"\[([^\]]{3,80})\]|\(([^)]{3,80})\)", block):
                cues.append((h * 3600 + mi * 60 + s + ms / 1000, (note[0] or note[1]).strip()))
    return cues
