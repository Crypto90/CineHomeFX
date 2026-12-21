"""Local preview server. Reachable from this computer only."""
import json
import mimetypes
import os
import re
import subprocess
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import cues, outputs, planner

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "index.html")
ROOM = re.compile(r"^[a-z0-9-]{1,40}$")


def rooms(folder):
    out = {}
    for name in sorted(os.listdir(folder)):
        if name.endswith(".json") and ROOM.match(name[:-5]):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                out[name[:-5]] = json.load(f)
    return out


def connect(setup_path):
    """(hub or None, {connection name: type}). A setup that cannot be opened only costs the suggestions."""
    if not setup_path or not os.path.exists(setup_path):
        return None, {}
    with open(setup_path, encoding="utf-8") as f:
        setup = json.load(f)
    names = {name: c.get("type") for name, c in setup.get("connections", {}).items() if c.get("type") in outputs.DRIVERS}
    try:
        return outputs.Hub(setup), names
    except ValueError as e:
        print(f"Hinweis: {e}. Zielvorschläge aus den Verbindungen gibt es deshalb nicht.", flush=True)
        return None, names


def fitting(kind):
    """Which kinds of Home Assistant entities make sense for a device type."""
    can = set(planner.CATALOG[kind]["provides"])
    if can & {"flash", "glow", "dark"}:
        return ["light", "switch"]
    if can & {"mist", "cool", "scent"}:
        return ["humidifier", "fan", "switch", "climate"]
    if can & {"wind", "clear"}:
        return ["fan", "switch"]
    return ["switch", "light", "fan"]


def targets(hub, names, via, kind):
    """Suggestions for the target field: what is really there, so nobody has to type addresses."""
    if kind not in planner.CATALOG:
        return []
    if via == "govee":
        return [{"value": d["ip"], "label": f'{d.get("sku", "Govee")} unter {d["ip"]}'} for d in outputs.govee_find(3.0) if d.get("ip")]
    if hub and names.get(via) == "homeassistant":
        c = hub.connections[via]
        try:
            states = json.loads(outputs.request("GET", f"{str(c['url']).rstrip('/')}/api/states", headers={"Authorization": f"Bearer {c['_secret']}"}, timeout=10))
        except (ConnectionError, ValueError):
            return []
        wanted = fitting(kind)
        found = [{"value": s["entity_id"], "label": str(s.get("attributes", {}).get("friendly_name") or s["entity_id"])}
                 for s in states if s.get("entity_id", "").split(".")[0] in wanted]
        return sorted(found, key=lambda f: (wanted.index(f["value"].split(".")[0]), f["label"].casefold()))[:600]
    return []


def playable(film):
    """Browsers play neither MKV nor AC3: make a small copy once and reuse it."""
    codecs = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "csv=p=0", film],
                            capture_output=True, text=True).stdout.split()
    sound = {c.split(",")[0] for c in codecs if c.endswith(",audio")}
    if film.lower().endswith((".mp4", ".m4v", ".webm")) and "hevc,video" not in codecs and sound <= {"aac", "mp3", "opus", "vorbis"}:
        return film
    copy = os.path.splitext(film)[0] + ".preview.mp4"
    if not os.path.exists(copy) or os.path.getmtime(copy) < os.path.getmtime(film):
        print("Kleine Kopie für den Browser erstellen ...", flush=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", film, "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=854:-2",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", "-b:a", "128k",
                        "-movflags", "+faststart", "-f", "mp4", copy + ".part"], check=True)
        os.replace(copy + ".part", copy)
    return copy


def serve(film, folder, port, setup_path="setup.json"):
    fx = os.path.splitext(film)[0] + ".fx.json"
    if not os.path.exists(fx):
        raise ValueError(f"{fx} fehlt. Erst: python3 -m cinehomefx analyze {film}")
    cues.load(fx)
    film = playable(film)
    hub, names = connect(setup_path)
    drivers = {k: {"label": d["label"], "target": d["target"], "needs_connection": bool(d.get("needs_connection"))} for k, d in outputs.DRIVERS.items()}
    hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def reply(self, body, kind="application/json", status=200, **headers):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def media(self):
            size = os.path.getsize(film)
            m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
            start, stop = 0, size - 1
            if m and (m[1] or m[2]):
                start, stop = (int(m[1]), min(int(m[2] or size - 1), size - 1)) if m[1] else (max(0, size - int(m[2])), size - 1)
            if start > stop:
                return self.reply({"error": "range"}, status=416)
            self.send_response(206 if m else 200)
            self.send_header("Content-Type", mimetypes.guess_type(film)[0] or "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(stop - start + 1))
            if m:
                self.send_header("Content-Range", f"bytes {start}-{stop}/{size}")
            self.end_headers()
            left = stop - start + 1
            with open(film, "rb") as f:
                f.seek(start)
                while left > 0 and (chunk := f.read(min(left, 1 << 18))):
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        self.close_connection = True
                        return
                    left -= len(chunk)

        def do_GET(self):
            if self.headers.get("Host") not in hosts:
                return self.reply({"error": "host"}, status=403)
            if self.path == "/":
                with open(WEB, "rb") as f:
                    return self.reply(f.read(), "text/html; charset=utf-8")
            if self.path == "/media":
                return self.media()
            if self.path == "/api/state":
                return self.reply({"doc": cues.load(fx), "rooms": rooms(folder), "catalog": planner.CATALOG, "effects": cues.EFFECTS,
                                   "drivers": drivers, "connections": names})
            url = urllib.parse.urlsplit(self.path)
            if url.path == "/api/targets":
                query = urllib.parse.parse_qs(url.query)
                return self.reply(targets(hub, names, query.get("via", [""])[0], query.get("type", [""])[0]))
            self.reply({"error": "not found"}, status=404)

        def do_POST(self):
            # JSON content type forces a CORS preflight, so other websites cannot post here
            length = int(self.headers.get("Content-Length") or 0)
            if self.headers.get("Host") not in hosts or self.headers.get("Content-Type") != "application/json" or length > 1_000_000:
                self.close_connection = True
                return self.reply({"error": "refused"}, status=403)
            try:
                room = planner.validate(json.loads(self.rfile.read(length)))
                result = planner.plan(cues.load(fx), room)
                if self.path == "/api/plan":
                    return self.reply(result)
                if self.path == "/api/advice":
                    return self.reply(planner.advice(cues.load(fx), room))
                m = re.match(r"^/api/rooms/([a-z0-9-]{1,40})$", self.path)
                if m:
                    with open(os.path.join(folder, m[1] + ".json"), "w", encoding="utf-8") as f:
                        json.dump(room, f, ensure_ascii=False, indent=2)
                    return self.reply({"saved": m[1]})
                self.reply({"error": "not found"}, status=404)
            except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
                self.reply({"error": f"{type(e).__name__}: {e}"}, status=400)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Vorschau: http://localhost:{port}  (Ende mit Strg+C)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
