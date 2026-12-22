"""Find players, hubs and devices on the home network, so nobody has to type addresses.
Only asks and listens (mDNS, Govee, Jellyfin); nothing is switched and nothing is changed."""
import json
import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor

from . import outputs

# service -> (what it is for us, name for the user)
SERVICES = {
    "_home-assistant._tcp.local": ("homeassistant", "Home Assistant"),
    "_hue._tcp.local": ("hue", "Philips Hue Bridge"),
    "_hyperiond-http._tcp.local": ("hyperion", "Hyperion"),
    "_openhab-server._tcp.local": ("openhab", "openHAB"),
    "_mqtt._tcp.local": ("mqtt", "MQTT broker"),
    "_shelly._tcp.local": ("shelly", "Shelly"),
    "_wled._tcp.local": ("wled", "WLED"),
    "_androidtvremote2._tcp.local": ("android", "Android TV"),
    "_amzn-wplay._tcp.local": ("android", "Fire TV"),
    "_xbmc-jsonrpc-h._tcp.local": ("kodi", "Kodi"),
    "_plexmediasvr._tcp.local": ("plex", "Plex server"),
    "_http._tcp.local": ("http", ""),                      # first-generation Shelly devices only show up here
}
PLAYERS = {"android", "kodi", "plex", "jellyfin"}
PTR, TXT, SRV, A = 12, 16, 33, 1
MDNS = ("224.0.0.251", 5353)


def question(name, kind):
    labels = b"".join(bytes([len(p)]) + p for p in (part.encode() for part in split(name)))
    return struct.pack("!6H", 0, 0, 1, 0, 0, 0) + labels + b"\0" + struct.pack("!2H", kind, 1)


def split(name):
    """Labels of a name. The first label of an instance may contain dots itself ("TV. Living room")."""
    for service in SERVICES:
        if name.endswith("." + service):
            return [name[:-len(service) - 1], *service.split(".")]
    return name.split(".")


def read_name(data, at):
    parts, end, jumps = [], None, 0
    while True:
        size = data[at]
        if size >= 0xC0:                                   # points to a name further up in the message
            end = end or at + 2
            at, jumps = struct.unpack("!H", data[at:at + 2])[0] & 0x3FFF, jumps + 1
            if jumps > 20:
                raise ValueError("endless name")
        elif size == 0:
            return ".".join(parts), end or at + 1
        else:
            parts.append(data[at + 1:at + 1 + size].decode("utf-8", "replace"))
            at += 1 + size


def read_answer(data):
    """-> [(name, type, value)] from one mDNS message"""
    _, _, questions, *counts = struct.unpack("!6H", data[:12])
    at, out = 12, []
    for _ in range(questions):
        at = read_name(data, at)[1] + 4
    for _ in range(sum(counts)):
        name, at = read_name(data, at)
        kind, _, _, size = struct.unpack("!HHIH", data[at:at + 10])
        at += 10
        if kind == PTR:
            out.append((name, kind, read_name(data, at)[0]))
        elif kind == SRV:
            out.append((name, kind, struct.unpack("!H", data[at + 4:at + 6])[0]))
        elif kind == TXT:
            text, pos = {}, at
            while pos < at + size:
                key, _, value = data[pos + 1:pos + 1 + data[pos]].decode("utf-8", "replace").partition("=")
                text[key.lower()] = value
                pos += 1 + data[pos]
            out.append((name, kind, text))
        elif kind == A and size == 4:
            out.append((name, kind, socket.inet_ntoa(data[at:at + 4])))
        at += size
    return out


def mdns(wait=3.0, where=MDNS):
    """-> {(service, instance): {"ip", "port", "text"}}"""
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.settimeout(0.2)
        start, rounds = time.monotonic(), 0
        while time.monotonic() - start < wait:
            if time.monotonic() - start >= rounds * wait / 3:
                for service in SERVICES:                    # asked again because single packets get lost
                    sock.sendto(question(service, PTR), where)
                for (service, instance), entry in list(found.items()):
                    if not entry["port"]:
                        sock.sendto(question(f"{instance}.{service}", SRV), where)
                rounds += 1
            try:
                data, sender = sock.recvfrom(9000)
                records = read_answer(data)
            except (TimeoutError, socket.timeout):
                continue
            except (ValueError, IndexError, struct.error):
                continue                                    # a broken answer must not stop the search
            for name, kind, value in records:
                full = value if kind == PTR else name
                service = next((s for s in SERVICES if full.endswith("." + s)), None)
                if not service or kind not in (PTR, SRV, TXT):
                    continue
                entry = found.setdefault((service, full[:-len(service) - 1]), {"ip": sender[0], "port": 0, "text": {}})
                if kind == SRV:
                    entry["port"] = value
                elif kind == TXT:
                    entry["text"].update(value)
    return found


def jellyfin(wait=1.5, where=("255.255.255.255", 7359)):
    found = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(wait)
        try:
            sock.sendto(b"Who is JellyfinServer?", where)
            end = time.monotonic() + wait
            while time.monotonic() < end:
                answer = json.loads(sock.recvfrom(4096)[0])
                found.append({"kind": "jellyfin", "name": answer.get("Name") or "Jellyfin", "what": "Jellyfin server", "url": answer["Address"], "player": True})
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return found


def entry(service, name, ip, port, text):
    """One finding in the shape the setup needs, or None."""
    kind, what = SERVICES[service]
    if kind == "http":
        if not name.lower().startswith("shelly") or text.get("gen", "1") != "1":
            return None
        return {"kind": "shelly1", "name": name, "what": "Shelly, first generation", "target": ip}
    out = {"kind": kind, "name": text.get("location_name") or name, "what": what}
    if kind == "homeassistant":
        out["url"] = (text.get("internal_url") or "").rstrip("/") or f"http://{ip}:{port or 8123}"
    elif kind == "hue":
        out["url"] = f"https://{ip}"
    elif kind == "mqtt":
        out.update(host=ip, port=port or 1883)
    elif kind in ("shelly", "wled"):
        out["target"] = ip
    elif kind == "android":
        out.update(host=ip, ready=port_open(ip, 5555))      # network debugging is on
    else:
        out["url"] = f"http://{ip}:{port or {'hyperion': 8090, 'openhab': 8080, 'kodi': 8080, 'plex': 32400}[kind]}"
    if kind in PLAYERS:
        out["player"] = True
    return out


def port_open(host, port, wait=0.7):
    try:
        with socket.create_connection((host, port), timeout=wait):
            return True
    except OSError:
        return False


def quiet(search):
    try:
        return search()
    except OSError:                                         # e.g. no network at all
        return [] if search is not mdns else {}


def everything():
    with ThreadPoolExecutor(3) as pool:
        services, lights, servers = pool.submit(quiet, mdns), pool.submit(quiet, outputs.govee_find), pool.submit(quiet, jellyfin)
        out = [entry(service, name, f["ip"], f["port"], f["text"]) for (service, name), f in services.result().items()]
        out += [{"kind": "govee", "name": d.get("sku", "Govee"), "what": "Govee light", "target": d["ip"]} for d in lights.result() if d.get("ip")]
        out += servers.result()
    seen, unique = set(), []
    for f in sorted((f for f in out if f), key=lambda f: (not f.get("player"), f["kind"], f["name"].casefold())):
        where = (f["kind"], f.get("target") or f.get("url") or f.get("host"))
        if where not in seen:
            seen.add(where)
            unique.append(f)
    return unique
