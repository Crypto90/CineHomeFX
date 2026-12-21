"""Talk to devices. Every kind of connection is described in drivers.json; adding one needs no code.

A device in a room profile says how it is reached:  "via": "shelly", "target": "192.168.1.40"
Hubs with an address or a secret are named in the setup file under "connections".
"""
import json
import os
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from .mqtt import Publisher

with open(os.path.join(os.path.dirname(__file__), "drivers.json"), encoding="utf-8") as _f:
    DRIVERS = {k: v for k, v in json.load(_f).items() if not k.startswith("_")}


def fill(template, values, quote=False):
    """Replace {name}. A value that is exactly one placeholder keeps its type (number, list)."""
    if isinstance(template, dict):
        return {k: fill(v, values) for k, v in template.items()}
    if isinstance(template, list):
        return [fill(v, values) for v in template]
    if not isinstance(template, str):
        return template
    if template.startswith("{") and template.endswith("}") and template[1:-1] in values:
        return values[template[1:-1]]
    safe = {k: urllib.parse.quote(str(v), safe="/:" if k in ("target", "url") else "") if quote else v for k, v in values.items()}
    return template.format_map(safe)


def color_xy(rgb):
    """sRGB -> CIE xy, as colour lamps expect it."""
    r, g, b = [((c / 255 + 0.055) / 1.055) ** 2.4 if c / 255 > 0.04045 else c / 255 / 12.92 for c in rgb]
    x, y, z = 0.4124 * r + 0.3576 * g + 0.1805 * b, 0.2126 * r + 0.7152 * g + 0.0722 * b, 0.0193 * r + 0.1192 * g + 0.9505 * b
    total = x + y + z
    return {"x": round(x / total, 4), "y": round(y / total, 4)} if total else {"x": 0.3127, "y": 0.329}


def values(device, step, connection):
    host, _, channel = str(device.get("target", "")).partition("/")
    color = (step or {}).get("color") or "#ffffff"
    level = (step or {}).get("value", 0.0)
    rgb = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    return {
        "url": str(connection.get("url", "")).rstrip("/"), "target": device.get("target", ""), "host": host, "channel": channel or "0",
        "percent": max(1, round(level * 100)), "byte": max(1, round(level * 255)), "level": round(level, 3),
        "rgb": rgb, "r": rgb[0], "g": rgb[1], "b": rgb[2], "rgb_scaled": [round(c * level) for c in rgb],
        "seconds": int(device.get("max_on") or 0) + 1, "secret": connection.get("_secret", ""),
        "index": channel, "xy": color_xy(rgb), "hsb": ",".join(str(round(c)) for c in hsb(rgb, level)),
    }


def hsb(rgb, level):
    import colorsys
    h, s, _ = colorsys.rgb_to_hsv(*[c / 255 for c in rgb])
    return h * 360, s * 100, level * 100


def choose(driver, device, step):
    """Which of the driver's commands fits this step. None = the driver cannot do it."""
    if step is None:
        return driver.get("off")
    if device.get("needs_watchdog"):
        return driver.get("on_guarded")                 # only ever switched with the device's own timer running
    if "color" in driver and (step.get("color") or step.get("effect") in ("flash", "glow")):
        return driver["color"]
    if "level" in driver and device.get("control") != "onoff":
        return driver["level"]
    return driver.get("on") or driver.get("level")


def secret_of(entry, who, environ=os.environ):
    """Secrets never sit in the setup itself: either an environment variable or a file only the owner can read."""
    if entry.get("secret_env"):
        if not environ.get(entry["secret_env"]):
            raise ValueError(f"{who}: Umgebungsvariable {entry['secret_env']} ist nicht gesetzt")
        return environ[entry["secret_env"]]
    if entry.get("secret_file"):
        try:
            with open(entry["secret_file"], encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            raise ValueError(f"{who}: Datei {entry['secret_file']} ist nicht lesbar") from None
    return ""


GOVEE_FIND, GOVEE_ANSWERS, GOVEE_COMMANDS = ("239.255.255.250", 4001), 4002, 4003


def _govee_listen():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    sock.bind(("", GOVEE_ANSWERS))
    return sock


def govee_find(wait=4.5):
    """Govee devices that have local control switched on: [{"sku", "ip", ...}]"""
    found = {}
    with _govee_listen() as sock:
        sock.settimeout(0.3)
        start, asked = time.monotonic(), 0
        while time.monotonic() - start < wait:
            if time.monotonic() - start >= asked * 1.5:          # devices sometimes miss a single question
                sock.sendto(json.dumps({"msg": {"cmd": "scan", "data": {"account_topic": "reserve"}}}).encode(), GOVEE_FIND)
                asked += 1
            try:
                data = json.loads(sock.recvfrom(4096)[0])["msg"]["data"]
                found[data.get("device") or data["ip"]] = data
            except (socket.timeout, ValueError, KeyError):
                continue
    return list(found.values())


def govee_state(host, port=GOVEE_COMMANDS, wait=1.0):
    """How the light is set right now, or None if it does not answer."""
    try:
        with _govee_listen() as sock:
            sock.settimeout(wait)
            sock.sendto(json.dumps({"msg": {"cmd": "devStatus", "data": {}}}).encode(), (host, port))
            end = time.monotonic() + wait
            while time.monotonic() < end:
                data, sender = sock.recvfrom(4096)
                if sender[0] == host:
                    return json.loads(data)["msg"]["data"]
    except (OSError, ValueError, KeyError):
        pass
    return None


def govee_back(state):
    """Messages that put a light back the way it was found."""
    if not state or not state.get("onOff"):
        return [{"msg": {"cmd": "turn", "data": {"value": 0}}}]
    return [{"msg": {"cmd": "brightness", "data": {"value": state.get("brightness", 100)}}},
            {"msg": {"cmd": "colorwc", "data": {"color": state.get("color") or {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": state.get("colorTemInKelvin", 0)}}}]


class Hub:
    """All connections of one setup."""

    def __init__(self, setup=None, environ=os.environ):
        self.connections, self.brokers, self.before, self.read = {}, {}, {}, {}
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        for name, c in (setup or {}).get("connections", {}).items():
            if c.get("type") not in DRIVERS:
                raise ValueError(f"Verbindung „{name}“: unbekannter Typ {c.get('type')!r}. Bekannt: {', '.join(sorted(DRIVERS))}")
            self.connections[name] = {**c, "_secret": secret_of(c, f"Verbindung „{name}“", environ)}

    def resolve(self, device):
        via = device.get("via")
        connection = self.connections.get(via) or ({"type": via} if via in DRIVERS else None)
        if connection is None:
            raise ValueError(f"Verbindung „{via}“ fehlt im Setup")
        driver = DRIVERS[connection["type"]]
        if driver.get("needs_connection") and via not in self.connections:
            raise ValueError(f"„{via}“ braucht einen Eintrag unter connections im Setup")
        return connection, driver

    def can(self, device):
        """(usable, reason). Devices that could stay on after a crash need the driver's own timer."""
        if not device.get("via"):
            return False, "keine Anbindung"
        connection, driver = self.resolve(device)
        if device.get("needs_watchdog") and "on_guarded" not in driver:
            return False, "braucht eine Anbindung mit Abschalt-Timer im Gerät"
        return True, ""

    def state(self, via, entity):
        """Current state of something in a hub ("on", "off", ...), or None if it cannot be read."""
        connection = self.connections.get(via)
        if not connection or connection["type"] != "homeassistant" or not entity:
            return None
        known = self.read.get((via, entity))
        if known and time.monotonic() - known[0] < 2:             # several lamps often ask about the same switch
            return known[1]
        try:
            answer = json.loads(request("GET", f"{str(connection['url']).rstrip('/')}/api/states/{entity}",
                                        headers={"Authorization": f"Bearer {connection['_secret']}"}))
            value = answer.get("state")
        except (ConnectionError, ValueError):
            value = None
        self.read[(via, entity)] = (time.monotonic(), value)
        return value

    def follows_picture(self, device):
        """Lights that mirror the television picture already show every flash and every fire. Leave them alone."""
        if device.get("follows_picture"):
            return True
        when = device.get("leave_when")
        if not when:
            return False
        wanted = when.get("is", "on")
        return self.state(when.get("via"), when.get("entity")) in (wanted if isinstance(wanted, list) else [wanted])

    def prepare(self, device):
        """Note how a light is set before the film starts, so effects can hand it back afterwards."""
        _, driver = self.resolve(device)
        if driver.get("restore") == "govee":
            host, _, port = str(device.get("target", "")).partition("/")
            self.before[device["id"]] = govee_state(host, int(port or GOVEE_COMMANDS))

    def send(self, device, step):
        connection, driver = self.resolve(device)
        v = values(device, step, connection)
        if driver["transport"] == "udp":
            command = choose(driver, device, step)
            if command is None:
                return
            messages = fill(list(command[1:]), v)
            if step is None and device["id"] in self.before:
                messages = govee_back(self.before[device["id"]])
            try:
                for message in messages:
                    self.udp.sendto(json.dumps(message).encode(), (v["host"], int(v["channel"]) if "/" in str(device.get("target")) else command[0]))
            except OSError as e:
                raise ConnectionError(f"{v['host']} nicht erreichbar: {e}") from e
            return
        if driver["transport"] == "homeassistant":
            method, url, body = home_assistant(device, step, v)
        else:
            command = choose(driver, device, step)
            if command is None:
                return
            if driver["transport"] == "mqtt":
                return self.broker(connection).publish(fill(command[0], v), _payload(fill(command[1], v)))
            method, url, body = command[0], fill(command[1], v, quote=True), fill(command[2], v) if len(command) > 2 else None
        headers = {k: fill(h, v) for k, h in {**driver.get("headers", {}), **connection.get("headers", {})}.items()}
        request(method, url, body, headers, insecure=driver.get("self_signed", False))

    def broker(self, connection):
        key = (connection.get("host"), connection.get("port", 1883))
        if key not in self.brokers:
            if not connection.get("host"):
                raise ValueError("MQTT-Verbindung ohne host")
            self.brokers[key] = Publisher(key[0], key[1], connection.get("user"), connection["_secret"] or None)
        return self.brokers[key]

    def close(self):
        for b in self.brokers.values():
            b.close()
        self.udp.close()


def _payload(value):
    return value if isinstance(value, str) else json.dumps(value)


def home_assistant(device, step, v):
    """Home Assistant decides by the kind of entity."""
    entity = device["target"]
    kind, data = entity.split(".")[0], {"entity_id": entity}
    if step is None:
        if kind == "light":
            data["transition"] = 0          # for Hyperion this hands the picture back to Ambilight
        service = f"{kind}/turn_off" if kind in ("light", "fan", "switch", "humidifier") else "homeassistant/turn_off"
    elif kind == "light":
        data.update(brightness_pct=v["percent"], transition=0)
        if step.get("color"):
            data["rgb_color"] = v["rgb"]
        service = "light/turn_on"
    elif kind == "fan" and device.get("control") != "onoff":
        service, data = "fan/set_percentage", {**data, "percentage": v["percent"]}
    else:
        service = f"{kind}/turn_on" if kind in ("fan", "switch", "humidifier") else "homeassistant/turn_on"
    return "POST", f"{v['url']}/api/services/{service}", data


def request(method, url, body=None, headers=None, insecure=False, timeout=5):
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"Adresse muss mit http:// oder https:// beginnen: {url}")
    data = None if body is None else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
    head = dict(headers or {})
    if body is not None and not isinstance(body, str):
        head.setdefault("Content-Type", "application/json")
    context = ssl._create_unverified_context() if insecure and url.startswith("https://") else None
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, head, method=method), timeout=timeout, context=context) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        hint = {401: "Zugangsdaten ungültig", 403: "Zugriff verweigert", 404: "Adresse oder Ziel stimmt nicht"}.get(e.code, "")
        raise ConnectionError(f"{urllib.parse.urlsplit(url).netloc} antwortet mit {e.code}. {hint}".strip()) from e
    except OSError as e:
        raise ConnectionError(f"{urllib.parse.urlsplit(url).netloc} nicht erreichbar: {e}") from e
