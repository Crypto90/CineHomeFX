"""Where is the film right now? One small class per player; all answer with the same Report."""
import base64
import json
import os
import socket
import subprocess
import time
import xml.etree.ElementTree as ET
from typing import NamedTuple, Optional

from . import android
from .outputs import request, secret_of


class Report(NamedTuple):
    app: str                      # shown to the user
    source: str                   # key for "timing" in the effect file
    title: str
    subtitle: str
    playing: bool
    position: Optional[float]     # seconds, valid at the moment `at`
    at: float                     # time.monotonic()
    jitter: float                 # how far off the position may be, in seconds


class Stepped:
    """For players whose position only moves in steps. A reported value is never ahead of
    the truth, so the freshest-looking report of the last seconds is the best anchor."""

    def __init__(self, step):
        self.step, self.seen = step, []

    def at(self, value, now, playing):
        if not playing:
            self.seen = []
            return value
        if self.seen:
            guess = now + max(v - t for t, v in self.seen)
            if value > guess + 0.5 or value < guess - self.step - 1:        # somebody skipped
                self.seen = []
        self.seen = [(t, v) for t, v in self.seen if now - t < 2 * self.step + 2] + [(now, value)]
        return now + max(v - t for t, v in self.seen)


def _json(method, url, body=None, headers=None):
    return json.loads(request(method, url, body, headers) or b"null")


def _basic(user, password):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


class Android:
    """Android TV and Fire TV through `dumpsys media_session`: Netflix, YouTube, Disney+ and the rest."""

    def __init__(self, dump):
        self.dump, self.clock = dump, android.Clock()

    def read(self):
        sent = time.monotonic()
        text = self.dump()
        received = time.monotonic()
        sessions, uptime = android.parse(text)
        s = android.pick(sessions)
        if not s:
            return None
        self.clock.observe(sent, received, uptime, s)
        here = self.clock.at(received)
        return Report(android.app_name(s["app"]), s["app"], s["title"], s["subtitle"], here is not None,
                      here if here is not None else max(0.0, s["position"] / 1000), received, self.clock.jitter)


def adb_dump(host, port=5555):
    """Straight to the device with the `adb` program; no hub in between."""
    address = f"{host}:{port}"

    def dump():
        try:
            out = subprocess.run(["adb", "-s", address, "shell", android.COMMAND], capture_output=True, text=True, timeout=6)
            if out.returncode:
                subprocess.run(["adb", "connect", address], capture_output=True, timeout=6)
                out = subprocess.run(["adb", "-s", address, "shell", android.COMMAND], capture_output=True, text=True, timeout=6)
        except FileNotFoundError:
            raise ConnectionError("The adb program is missing (install the Android Platform Tools)") from None
        except subprocess.TimeoutExpired:
            raise ConnectionError(f"{address} does not answer over ADB") from None
        if out.returncode:
            raise ConnectionError(f"ADB to {address}: {out.stderr.strip() or 'no connection. Allowed on the device?'}")
        return out.stdout
    return dump


def home_assistant_dump(connection, entity):
    url = f"{connection['url'].rstrip('/')}/api/services/androidtv/adb_command?return_response"
    headers = {"Authorization": f"Bearer {connection['_secret']}"}

    def dump():
        answer = _json("POST", url, {"entity_id": entity, "command": android.COMMAND}, headers)
        return (answer.get("service_response", {}).get(entity) or {}).get("adb_response", "")
    return dump


class Kodi:
    def __init__(self, url, user=None, password=""):
        self.url, self.headers = url.rstrip("/") + "/jsonrpc", _basic(user, password) if user else {}

    def call(self, method, **params):
        answer = _json("POST", self.url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, self.headers)
        if "error" in answer:
            raise ConnectionError(f"Kodi: {answer['error'].get('message', 'error')}")
        return answer["result"]

    def read(self):
        video = [p for p in self.call("Player.GetActivePlayers") if p.get("type") == "video"]
        if not video:
            return None
        sent = time.monotonic()
        now = self.call("Player.GetProperties", playerid=video[0]["playerid"], properties=["time", "speed"])
        at = (sent + time.monotonic()) / 2
        item = self.call("Player.GetItem", playerid=video[0]["playerid"], properties=["title", "showtitle", "file"])["item"]
        t = now["time"]
        title = item.get("title") or item.get("label") or os.path.splitext(os.path.basename(item.get("file", "")))[0]
        return Report("Kodi", "kodi", title, item.get("showtitle", ""), now["speed"] > 0,
                      t["hours"] * 3600 + t["minutes"] * 60 + t["seconds"] + t["milliseconds"] / 1000, at, 0.05)


class Jellyfin:
    def __init__(self, url, key, device=None):
        self.url, self.device, self.steps = url.rstrip("/") + "/Sessions", device, Stepped(12)
        self.headers = {"Authorization": f'MediaBrowser Token="{key}"'}

    def read(self):
        now = time.monotonic()
        for s in _json("GET", self.url, headers=self.headers):
            item = s.get("NowPlayingItem")
            if item and self.device in (None, s.get("DeviceName")):
                state = s.get("PlayState", {})
                playing = not state.get("IsPaused", False)
                return Report("Jellyfin", "jellyfin", item.get("Name", ""), item.get("SeriesName") or "", playing,
                              self.steps.at((state.get("PositionTicks") or 0) / 1e7, now, playing), now, 1.5)   # 10 000 000 ticks = 1 s
        return None


class Plex:
    def __init__(self, url, token, device=None):
        self.url, self.device, self.steps = url.rstrip("/") + "/status/sessions", device, Stepped(12)
        self.headers = {"X-Plex-Token": token}

    def read(self):
        now = time.monotonic()
        for video in ET.fromstring(request("GET", self.url, headers=self.headers)):
            player = video.find("Player")
            if video.get("viewOffset") is None or player is None or self.device not in (None, player.get("title")):
                continue
            playing = player.get("state") == "playing"
            if player.get("state") not in ("playing", "paused"):
                continue
            return Report("Plex", "plex", video.get("title", ""), video.get("grandparentTitle") or "", playing,
                          self.steps.at(int(video.get("viewOffset")) / 1000, now, playing), now, 1.5)
        return None


class Vlc:
    def __init__(self, url, password):
        self.url, self.headers, self.steps = url.rstrip("/") + "/requests/status.json", _basic("", password), Stepped(1.5)

    def read(self):
        now = time.monotonic()
        s = _json("GET", self.url, headers=self.headers)
        if s.get("state") not in ("playing", "paused") or not s.get("length"):
            return None
        meta = (s.get("information") or {}).get("category", {}).get("meta", {})
        title = meta.get("title") or os.path.splitext(meta.get("filename", ""))[0]
        playing = s["state"] == "playing"
        return Report("VLC", "vlc", title, meta.get("showName", ""), playing, self.steps.at(s["position"] * s["length"], now, playing), now, 0.4)


class Mpv:
    """mpv started with --input-ipc-server=/path/to/socket (macOS and Linux)."""

    def __init__(self, path):
        self.path = path

    def read(self):
        wanted = ["time-pos", "pause", "speed", "media-title"]
        try:
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(3)
                sock.connect(self.path)
                sent = time.monotonic()
                sock.sendall(b"".join(json.dumps({"command": ["get_property", p], "request_id": i + 1}).encode() + b"\n" for i, p in enumerate(wanted)))
                got, buffer = {}, b""
                while len(got) < len(wanted):
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    buffer += chunk
                    *lines, buffer = buffer.split(b"\n")
                    for line in lines:
                        answer = json.loads(line)
                        if answer.get("request_id"):                     # everything else is an event
                            got[wanted[answer["request_id"] - 1]] = answer.get("data")
                at = (sent + time.monotonic()) / 2
        except OSError as e:
            raise ConnectionError(f"mpv cannot be reached at {self.path}: {e}") from e
        if got.get("time-pos") is None:
            return None
        playing = not got.get("pause")
        return Report("mpv", "mpv", os.path.splitext(got.get("media-title") or "")[0], "", playing, float(got["time-pos"]), at, 0.05)


URL = {"key": "url", "label": "Address"}
PLAYERS = {
    "android": {"label": "Android TV, Google TV, Fire TV, Nvidia Shield", "fields": [
        {"key": "host", "label": "IP address of the device", "example": "192.168.1.50"}],
        "note": "Works with Netflix, YouTube, Disney+, Plex and most other apps. On the device: open the developer options and switch on network debugging. "
                "On the first try the television asks once for permission"},
    "kodi": {"label": "Kodi", "fields": [{**URL, "example": "http://192.168.1.51:8080"}, {"key": "user", "label": "User name", "optional": True},
        {"key": "secret", "label": "Password", "optional": True}], "note": "In Kodi: Settings, Services, Control, allow remote control via HTTP"},
    "plex": {"label": "Plex server", "fields": [{**URL, "example": "http://192.168.1.10:32400"}, {"key": "secret", "label": "Plex token"},
        {"key": "device", "label": "Name of the player, if there are several", "optional": True}], "note": "Coarse position: flashes and impacts stay off"},
    "jellyfin": {"label": "Jellyfin server", "fields": [{**URL, "example": "http://192.168.1.10:8096"}, {"key": "secret", "label": "API key"},
        {"key": "device", "label": "Name of the player, if there are several", "optional": True}], "note": "Coarse position: flashes and impacts stay off"},
    "vlc": {"label": "VLC", "fields": [{**URL, "example": "http://localhost:8080"}, {"key": "secret", "label": "Password of the web interface"}],
        "note": "In VLC: Settings, Interface, switch on the HTTP web interface and set a password"},
    "mpv": {"label": "mpv", "fields": [{"key": "socket", "label": "Path of the socket", "example": "/tmp/mpv"}], "note": "Start mpv with --input-ipc-server=/tmp/mpv"},
}


def make(player, hub, environ=os.environ):
    kind = player.get("type")
    secret = secret_of(player, "Player", environ)
    if kind == "android":
        if player.get("via"):
            connection = hub.connections.get(player["via"])
            if not connection or connection["type"] != "homeassistant" or not player.get("device"):
                raise ValueError("Android through Home Assistant needs via (a Home Assistant connection) and device (media_player)")
            return Android(home_assistant_dump(connection, player["device"]))
        if not player.get("host"):
            raise ValueError("Android needs host (the device's IP address)")
        return Android(adb_dump(player["host"], player.get("port", 5555)))
    if kind == "mpv":
        return Mpv(player["socket"])
    if kind in ("kodi", "jellyfin", "plex", "vlc") and not str(player.get("url", "")).startswith(("http://", "https://")):
        raise ValueError(f"{kind} needs url with http:// or https://")
    if kind == "kodi":
        return Kodi(player["url"], player.get("user"), secret)
    if kind == "jellyfin":
        return Jellyfin(player["url"], secret, player.get("device"))
    if kind == "plex":
        return Plex(player["url"], secret, player.get("device"))
    if kind == "vlc":
        return Vlc(player["url"], secret)
    raise ValueError(f"Unknown player {kind!r}. Known: {', '.join(PLAYERS)}")
