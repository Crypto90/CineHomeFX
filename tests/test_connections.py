"""Every connection against a stand-in device that records exactly what arrives."""
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cinehomefx import follow, outputs, planner, sources  # noqa: E402


class Device:
    """A web server that notes every request and answers with whatever the test prepared."""

    def __init__(self, answers=None):
        self.seen, self.answers = [], answers or {}
        me = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def handle_one(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size).decode() if size else ""
                me.seen.append((self.command, self.path, body, {k.lower(): v for k, v in self.headers.items()}))
                answer = me.answers.get(self.path.split("?")[0], b"{}")
                answer = answer(body) if callable(answer) else answer
                self.send_response(200)
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            do_GET = do_POST = do_PUT = handle_one

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.url = "http://" + self.host

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def last(self):
        method, path, body, _ = self.seen[-1]
        return method, path, json.loads(body) if body[:1] in "{[" and body else body


def dev(kind, via, target, **more):
    return {**planner.settings({"id": "d", "name": "d", "type": kind}), "via": via, "target": target, **more}


FIRE = {"value": 0.8, "effect": "glow", "color": "#ff8000"}


class OverHttp(unittest.TestCase):
    def setUp(self):
        self.d = Device()
        self.addCleanup(self.d.close)
        self.hub = outputs.Hub({"connections": {
            "amb": {"type": "hyperion", "url": self.d.url}, "oh": {"type": "openhab", "url": self.d.url},
            "hue": {"type": "hue", "url": self.d.url, "secret_env": "K"}, "ha": {"type": "homeassistant", "url": self.d.url, "secret_env": "K"}}}, {"K": "geheim"})

    def sent(self, device, step):
        self.hub.send(device, step)
        return self.d.last()

    def test_shelly_switch_and_its_own_off_timer(self):
        fan = dev("fan_plug", "shelly", self.d.host)
        self.assertEqual(self.sent(fan, {"value": 1.0, "effect": "wind"}), ("GET", "/rpc/Switch.Set?id=0&on=true", ""))
        self.assertEqual(self.sent(fan, None), ("GET", "/rpc/Switch.Set?id=0&on=false", ""))
        heater = dev("heater", "shelly", self.d.host + "/1")
        self.assertEqual(self.sent(heater, {"value": 1.0, "effect": "warmth"})[1], "/rpc/Switch.Set?id=1&on=true&toggle_after=46")

    def test_dimmed_infrared_lamp_always_carries_a_timer(self):
        lamp = dev("ir_lamp", "shelly-dimmer", self.d.host)
        self.assertEqual(self.sent(lamp, {"value": 0.6, "effect": "warmth"})[1], "/rpc/Light.Set?id=0&on=true&brightness=60&toggle_after=31")

    def test_heaters_are_refused_without_a_timer(self):
        self.assertEqual(self.hub.can(dev("heater", "shelly", "x"))[0], True)
        for via in ("tasmota", "ha", "wled"):
            self.assertEqual(self.hub.can(dev("heater", via, "x"))[0], False, via)
        self.hub.send(dev("heater", "tasmota", self.d.host), {"value": 1.0, "effect": "warmth"})
        self.assertEqual(self.d.seen, [])                        # even if somebody tries anyway

    def test_shelly_first_generation(self):
        self.assertEqual(self.sent(dev("fan_plug", "shelly1", self.d.host), {"value": 1.0})[1], "/relay/0?turn=on")

    def test_tasmota(self):
        self.assertEqual(self.sent(dev("fan_plug", "tasmota", self.d.host + "/2"), {"value": 1.0})[1], "/cm?cmnd=Power2%20On")
        self.assertEqual(self.sent(dev("fan", "tasmota", self.d.host), {"value": 0.4})[1], "/cm?cmnd=Dimmer%2040")
        self.assertEqual(self.sent(dev("fan", "tasmota", self.d.host), None)[1], "/cm?cmnd=Power%20Off")

    def test_wled(self):
        self.assertEqual(self.sent(dev("bulb", "wled", self.d.host), FIRE),
                         ("POST", "/json/state", {"on": True, "bri": 204, "tt": 0, "seg": [{"col": [[255, 128, 0]]}]}))
        self.assertEqual(self.sent(dev("bulb", "wled", self.d.host), None)[2], {"on": False, "tt": 0})

    def test_hyperion_overlays_and_hands_back(self):
        amb = dev("ambilight", "amb", "")
        self.assertEqual(self.sent(amb, FIRE), ("POST", "/json-rpc", {"command": "color", "color": [204, 102, 0], "priority": 50, "origin": "CineHomeFX"}))
        self.assertEqual(self.sent(amb, None)[2], {"command": "clear", "priority": 50})

    def test_hue(self):
        method, path, body = self.sent(dev("bulb", "hue", "abc-123"), FIRE)
        self.assertEqual((method, path), ("PUT", "/clip/v2/resource/light/abc-123"))
        self.assertEqual(body["dimming"], {"brightness": 80})
        self.assertEqual(body["dynamics"], {"duration": 0})
        self.assertAlmostEqual(body["color"]["xy"]["x"], 0.55, delta=0.03)        # orange
        self.assertEqual(self.d.seen[-1][3]["hue-application-key"], "geheim")

    def test_esphome_names_with_spaces(self):
        path = self.sent(dev("bulb", "esphome-light", self.d.host + "/Sofa Licht"), FIRE)[1]
        self.assertEqual(path, "/light/Sofa%20Licht/turn_on?brightness=204&r=255&g=128&b=0&transition=0")

    def test_openhab(self):
        self.assertEqual(self.sent(dev("fan", "oh", "Kino_Ventilator"), {"value": 0.5}), ("POST", "/rest/items/Kino_Ventilator", "50"))
        self.assertEqual(self.d.seen[-1][3]["content-type"], "text/plain")

    def test_home_assistant_is_just_one_more(self):
        self.assertEqual(self.sent(dev("fan", "ha", "fan.decke"), {"value": 0.5}), ("POST", "/api/services/fan/set_percentage", {"entity_id": "fan.decke", "percentage": 50}))
        self.assertEqual(self.d.seen[-1][3]["authorization"], "Bearer geheim")

    def test_webhook(self):
        self.assertEqual(self.sent(dev("fan", "webhook", self.d.host + "/kino/fan"), {"value": 0.3})[1], "/kino/fan?state=on&level=30")

    def test_secret_from_a_file(self):
        path = os.path.join(tempfile.mkdtemp(), "token")
        with open(path, "w") as f:
            f.write("ausdatei\n")
        hub = outputs.Hub({"connections": {"ha": {"type": "homeassistant", "url": self.d.url, "secret_file": path}}}, {})
        hub.send(dev("fan", "ha", "fan.x"), None)
        self.assertEqual(self.d.seen[-1][3]["authorization"], "Bearer ausdatei")
        with self.assertRaises(ValueError):
            outputs.Hub({"connections": {"ha": {"type": "homeassistant", "url": "http://x", "secret_file": path + ".fehlt"}}}, {})

    def test_clear_messages_for_wrong_setups(self):
        with self.assertRaises(ValueError):
            outputs.Hub({"connections": {"x": {"type": "gibtsnicht"}}})
        with self.assertRaises(ValueError):
            outputs.Hub({"connections": {"x": {"type": "hue", "url": "https://x", "secret_env": "FEHLT"}}}, {})
        with self.assertRaises(ValueError):
            self.hub.send(dev("bulb", "hyperion", ""), FIRE)          # hub drivers need an entry in the setup
        with self.assertRaises(ConnectionError):
            self.hub.send(dev("fan", "shelly", "127.0.0.1:9"), None)

    def test_every_driver_can_switch_off_and_every_template_fills(self):
        for name, driver in outputs.DRIVERS.items():
            self.assertTrue(driver["transport"] == "homeassistant" or "off" in driver, name)
            for key in ("on", "off", "level", "color", "on_guarded"):
                if key in driver:
                    v = outputs.values(dev("bulb", name, "h/1"), FIRE, {"url": "http://u", "_secret": "s"})
                    for part in driver[key][1:]:
                        json.dumps(outputs.fill(part, v))


class PictureSync(unittest.TestCase):
    """Lights that mirror the television picture are left alone."""

    def setUp(self):
        self.d = Device({"/api/states/switch.lampen_tv_sync": b'{"state": "on"}', "/api/states/switch.decke_sync": b'{"state": "unavailable"}'})
        self.addCleanup(self.d.close)
        self.hub = outputs.Hub({"connections": {"ha": {"type": "homeassistant", "url": self.d.url, "secret_env": "K"}}}, {"K": "geheim"})
        self.addCleanup(self.hub.close)

    def lamp(self, entity, **more):
        return dev("bulb", "ha", "light.x", leave_when={"via": "ha", "entity": entity, "is": "on"}, **more)

    def test_sync_on_means_hands_off(self):
        self.assertTrue(self.hub.follows_picture(self.lamp("switch.lampen_tv_sync")))
        self.assertEqual(self.d.seen[0][:2], ("GET", "/api/states/switch.lampen_tv_sync"))
        self.assertEqual(self.d.seen[0][3]["authorization"], "Bearer geheim")

    def test_box_without_power_or_unknown_switch_means_the_lamp_is_ours(self):
        self.assertFalse(self.hub.follows_picture(self.lamp("switch.decke_sync")))        # unavailable
        self.assertFalse(self.hub.follows_picture(self.lamp("switch.gibtsnicht")))
        self.assertFalse(self.hub.follows_picture(dev("bulb", "ha", "light.x")))

    def test_ambilight_always_follows_the_picture(self):
        self.assertTrue(self.hub.follows_picture(dev("ambilight", "ha", "light.tv_backlight")))
        self.assertEqual(self.d.seen, [])                                                  # no need to ask anybody

    def test_two_lamps_behind_one_switch_ask_only_once(self):
        for _ in range(3):
            self.hub.follows_picture(self.lamp("switch.lampen_tv_sync"))
        self.assertEqual(len(self.d.seen), 1)

    def test_room_lets_go_when_the_sync_is_switched_on_during_a_pause(self):
        from cinehomefx import cues
        sent, synced = [], {"on": False}
        profile = {"size": {"w": 4, "d": 5}, "seats": [{"x": 2, "y": 3}], "limits": {}, "devices": [
            {"id": "l", "type": "bulb", "name": "Kugel", "x": 1, "y": 1, "via": "ha", "target": "light.k"},
            {"id": "a", "type": "ambilight", "name": "Ambilight", "x": 2, "y": 0, "via": "ha", "target": "light.tv"}]}
        doc = cues.document("t", 100, [cues.event(10, 20, "glow", 0.8, color="#ff8000")])
        room = follow.Room(doc, profile, lambda d, s, t: sent.append((d["name"], s and s["effect"])),
                           follows_picture=lambda d: d.get("follows_picture") or (d["id"] == "l" and synced["on"]))
        room.at(15)
        self.assertEqual(sent, [("Kugel", "glow")])                  # the Ambilight never gets a command
        self.assertEqual(room.left_alone, ["Ambilight"])
        synced["on"] = True
        room.refresh()
        self.assertEqual(sent[-1], ("Kugel", None))                  # handed back at once
        room.at(16)
        self.assertEqual(len(sent), 2)                               # and left alone from then on
        synced["on"] = False
        room.refresh()
        room.at(17)
        self.assertEqual(sent[-1], ("Kugel", "glow"))


class OverUdp(unittest.TestCase):
    """A stand-in Govee light: answers status questions and notes what it is told."""

    def setUp(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port, self.got = self.sock.getsockname()[1], []
        self.state = {"onOff": 1, "brightness": 1, "color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": 2400}
        self.addCleanup(self.sock.close)
        threading.Thread(target=self.light, daemon=True).start()
        self.hub = outputs.Hub()
        self.addCleanup(self.hub.close)
        self.lamp = dev("ceiling_light", "govee", f"127.0.0.1/{self.port}")

    def light(self):
        while True:
            try:
                data, sender = self.sock.recvfrom(4096)
            except OSError:
                return
            message = json.loads(data)["msg"]
            if message["cmd"] == "devStatus":
                self.sock.sendto(json.dumps({"msg": {"cmd": "devStatus", "data": self.state}}).encode(), (sender[0], outputs.GOVEE_ANSWERS))
            else:
                self.got.append((message["cmd"], message["data"]))

    def told(self, n):
        for _ in range(100):
            if len(self.got) >= n:
                return self.got
            time.sleep(0.01)
        self.fail(self.got)

    def test_flash_and_plain_off(self):
        self.hub.send(self.lamp, FIRE)
        self.hub.send(self.lamp, None)
        self.assertEqual(self.told(4), [("turn", {"value": 1}), ("brightness", {"value": 80}),
                                        ("colorwc", {"color": {"r": 255, "g": 128, "b": 0}, "colorTemInKelvin": 0}), ("turn", {"value": 0})])

    def test_a_light_that_was_on_gets_its_setting_back(self):
        self.hub.prepare(self.lamp)                                # dim warm light at 1 %, as found on the real fan
        self.hub.send(self.lamp, FIRE)
        self.hub.send(self.lamp, None)
        self.assertEqual(self.told(5)[3:], [("brightness", {"value": 1}), ("colorwc", {"color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": 2400})])

    def test_a_light_that_was_off_goes_off_again(self):
        self.state = {"onOff": 0, "brightness": 50, "color": {"r": 1, "g": 2, "b": 3}, "colorTemInKelvin": 0}
        self.hub.prepare(self.lamp)
        self.hub.send(self.lamp, FIRE)
        self.hub.send(self.lamp, None)
        self.assertEqual(self.told(4)[3], ("turn", {"value": 0}))

    def test_silent_light_is_simply_switched_off(self):
        self.hub.prepare(dev("ceiling_light", "govee", "127.0.0.1/9"))      # nobody answers there
        self.hub.send(self.lamp, None)
        self.assertEqual(self.told(1), [("turn", {"value": 0})])


class Broker:
    """A minimal MQTT broker that keeps what was published."""

    def __init__(self, accept=True):
        self.got, self.logins = [], []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self.serve, args=(accept,), daemon=True).start()

    def packet(self, conn):
        head = conn.recv(1)
        if not head:
            return None, b""
        size, shift = 0, 0
        while True:
            digit = conn.recv(1)[0]
            size |= (digit & 127) << shift
            shift += 7
            if not digit & 128:
                break
        body = b""
        while len(body) < size:
            body += conn.recv(size - len(body))
        return head[0], body

    def serve(self, accept):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            kind, body = self.packet(conn)
            fields, at = [], 10                                   # after name, level, flags, keep-alive
            while at < len(body):
                n = struct.unpack("!H", body[at:at + 2])[0]
                fields.append(body[at + 2:at + 2 + n].decode())
                at += 2 + n
            self.logins.append((kind, body[:7], body[7], fields))
            conn.sendall(bytes([0x20, 2, 0, 0 if accept else 5]))
            while True:
                kind, body = self.packet(conn)
                if kind is None:
                    conn.close()
                    break
                n = struct.unpack("!H", body[:2])[0]
                self.got.append((kind, body[2:2 + n].decode(), body[2 + n:].decode()))


class OverMqtt(unittest.TestCase):
    def hub(self, broker):
        return outputs.Hub({"connections": {
            "z2m": {"type": "zigbee2mqtt", "host": "127.0.0.1", "port": broker.port, "user": "kino", "secret_env": "P"},
            "tas": {"type": "tasmota-mqtt", "host": "127.0.0.1", "port": broker.port, "user": "kino", "secret_env": "P"}}}, {"P": "pw"})

    def wait(self, broker, n):
        for _ in range(100):
            if len(broker.got) >= n:
                return broker.got
            time.sleep(0.01)
        self.fail(broker.got)

    def test_login_and_messages_follow_the_protocol(self):
        broker = Broker()
        hub = self.hub(broker)
        hub.send(dev("bulb", "z2m", "Sofa Lampe"), FIRE)
        hub.send(dev("fan", "tas", "ventilator"), {"value": 0.4})
        hub.send(dev("fan", "tas", "ventilator"), None)
        got = self.wait(broker, 3)
        self.assertEqual(broker.logins[0][:3], (0x10, b"\x00\x04MQTT\x04", 0xC2))       # MQTT 3.1.1, clean session, user + password
        self.assertEqual(broker.logins[0][3], ["cinehomefx", "kino", "pw"])
        self.assertEqual(got[0][:2], (0x30, "zigbee2mqtt/Sofa Lampe/set"))
        payload = json.loads(got[0][2])
        self.assertEqual((payload["state"], payload["brightness"]), ("ON", 204))
        self.assertEqual(set(payload["color"]), {"x", "y"})
        self.assertEqual(got[1:], [(0x30, "cmnd/ventilator/Dimmer", "40"), (0x30, "cmnd/ventilator/Power", "Off")])
        hub.close()

    def test_long_messages_and_refused_logins(self):
        from cinehomefx.mqtt import Publisher
        broker = Broker()
        publisher = Publisher("127.0.0.1", broker.port)
        self.addCleanup(publisher.close)
        publisher.publish("t", "x" * 300)                                               # needs a two-byte length
        self.assertEqual(self.wait(broker, 1)[0][2], "x" * 300)
        with self.assertRaises(ConnectionError):
            Publisher("127.0.0.1", Broker(accept=False).port).publish("t", "x")
        with self.assertRaises(ConnectionError):
            Publisher("127.0.0.1", 9).publish("t", "x")


class Players(unittest.TestCase):
    def serve(self, answers):
        d = Device(answers)
        self.addCleanup(d.close)
        return d

    def test_kodi(self):
        def rpc(body):
            call = json.loads(body)
            result = {"Player.GetActivePlayers": [{"playerid": 1, "type": "video"}],
                      "Player.GetProperties": {"time": {"hours": 1, "minutes": 2, "seconds": 3, "milliseconds": 500}, "speed": 1},
                      "Player.GetItem": {"item": {"title": "Geheimnisse", "showtitle": "Dark", "file": "/x/y.mkv", "label": "y"}}}[call["method"]]
            return json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
        d = self.serve({"/jsonrpc": rpc})
        r = sources.make({"type": "kodi", "url": d.url, "user": "kodi", "secret_env": "P"}, None, {"P": "pw"}).read()
        self.assertEqual((r.title, r.subtitle, r.playing, r.position, r.source), ("Geheimnisse", "Dark", True, 3723.5, "kodi"))
        self.assertLessEqual(r.jitter, follow.PRECISE)
        asked = json.loads(d.seen[1][2])
        self.assertEqual((asked["method"], asked["params"]), ("Player.GetProperties", {"playerid": 1, "properties": ["time", "speed"]}))
        self.assertTrue(d.seen[0][3]["authorization"].startswith("Basic "))

    def test_jellyfin(self):
        sessions = [{"DeviceName": "Küche"}, {"DeviceName": "Kino", "NowPlayingItem": {"Name": "Sintel", "SeriesName": None},
                                              "PlayState": {"PositionTicks": 6_005_000_000, "IsPaused": False}}]
        d = self.serve({"/Sessions": json.dumps(sessions).encode()})
        r = sources.make({"type": "jellyfin", "url": d.url, "secret_env": "K", "device": "Kino"}, None, {"K": "abc"}).read()
        self.assertEqual((r.title, r.playing, round(r.position, 1)), ("Sintel", True, 600.5))
        self.assertEqual(d.seen[0][3]["authorization"], 'MediaBrowser Token="abc"')
        self.assertGreater(r.jitter, follow.PRECISE)              # too coarse for flashes

    def test_plex(self):
        xml = b'<MediaContainer size="1"><Video title="Folge 3" grandparentTitle="Dark" viewOffset="754000"><Player state="paused" title="Kino"/></Video></MediaContainer>'
        d = self.serve({"/status/sessions": xml})
        r = sources.make({"type": "plex", "url": d.url, "secret_env": "K"}, None, {"K": "tok"}).read()
        self.assertEqual((r.title, r.subtitle, r.playing, r.position), ("Folge 3", "Dark", False, 754.0))
        self.assertEqual(d.seen[0][3]["x-plex-token"], "tok")

    def test_mpv_ignores_events_between_answers(self):
        path = os.path.join(tempfile.mkdtemp(), "mpv.sock")
        server = socket.socket(socket.AF_UNIX)
        server.bind(path)
        server.listen()
        self.addCleanup(server.close)

        def mpv():
            conn, _ = server.accept()
            asked = [json.loads(line) for line in conn.recv(65536).split(b"\n") if line]
            data = {"time-pos": 12.345, "pause": False, "speed": 1.0, "media-title": "Sintel.mkv"}
            conn.sendall(b'{"event":"playback-restart"}\n' + b"".join(
                json.dumps({"data": data[a["command"][1]], "error": "success", "request_id": a["request_id"]}).encode() + b"\n" for a in asked))
            conn.close()
        threading.Thread(target=mpv, daemon=True).start()
        r = sources.make({"type": "mpv", "socket": path}, None).read()
        self.assertEqual((r.title, r.playing, r.position), ("Sintel", True, 12.345))

    def test_android_directly_through_adb(self):
        folder = tempfile.mkdtemp()
        fake = os.path.join(folder, "adb")
        with open(fake, "w") as f:
            f.write('#!/bin/sh\necho "$@" >> "$0.log"\n[ "$1" = connect ] && exit 0\ncat <<X\n      package=com.netflix.ninja\n      active=true\n'
                    '      state=PlaybackState {state=PLAYING(3), position=60000, buffered position=0, speed=1.0, updated=4990000, actions=1}\n5000.00 1.0\nX\n')
        os.chmod(fake, 0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = folder + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        r = sources.make({"type": "android", "host": "192.168.1.50"}, None).read()
        self.assertEqual((r.app, r.source, r.title, r.playing), ("Netflix", "com.netflix.ninja", "", True))
        self.assertAlmostEqual(r.position, 70.0, delta=0.2)
        with open(fake + ".log") as f:
            self.assertTrue(f.read().startswith("-s 192.168.1.50:5555 shell dumpsys media_session"))

    def test_stepped_positions_are_smoothed_and_seeks_noticed(self):
        s, true = sources.Stepped(1.5), lambda t: 100 + t
        worst = 0
        for i in range(1, 200):
            now = i * 0.37
            reported = int(true(now) * 2) / 2                     # the player only moves in half seconds
            worst = max(worst, abs(s.at(reported, now, True) - true(now))) if i > 6 else 0
        self.assertLess(worst, 0.1)
        self.assertAlmostEqual(s.at(500.0, 80.0, True), 500.0)    # jump ahead
        self.assertAlmostEqual(s.at(20.0, 80.5, True), 20.0)      # jump back
        self.assertEqual(s.at(33.0, 90.0, False), 33.0)           # paused: taken as it is

    def test_unknown_or_incomplete_players_are_explained(self):
        for bad in ({"type": "betamax"}, {"type": "kodi"}, {"type": "android"}, {"type": "plex", "url": "http://x", "secret_env": "FEHLT"}):
            with self.assertRaises(ValueError):
                sources.make(bad, outputs.Hub(), {})


VLC = "/Applications/VLC.app/Contents/MacOS/VLC"
DEMO = os.path.join(ROOT, "demo", "demo.mp4")


@unittest.skipUnless(os.path.exists(VLC) and os.path.exists(DEMO), "needs VLC and the demo clip")
class RealVlc(unittest.TestCase):
    """Not a stand-in: the VLC installed on this computer plays the demo clip."""

    def test_position_pause_and_seek(self):
        import subprocess
        port = 8094
        vlc = subprocess.Popen([VLC, "-I", "http", "--http-host", "127.0.0.1", "--http-port", str(port), "--http-password", "test",
                                "--no-video", "--aout", "dummy", DEMO], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(vlc.wait)
        self.addCleanup(vlc.terminate)
        source = sources.make({"type": "vlc", "url": f"http://127.0.0.1:{port}", "secret_env": "P"}, None, {"P": "test"})
        r = None
        for _ in range(60):
            try:
                r = source.read()
            except ConnectionError:
                pass
            if r and r.playing and r.position > 1:
                break
            time.sleep(0.2)
        self.assertTrue(r and r.playing, r)
        self.assertEqual(r.title, "demo")
        first = [(time.monotonic(), source.read()) for _ in range(12) if not time.sleep(0.3)]
        drift = [(b.position - a.position) - (tb - ta) for (ta, a), (tb, b) in zip(first[4:], first[5:])]
        self.assertLess(max(abs(x) for x in drift), 0.35, drift)          # advances with the clock
        control = f"http://127.0.0.1:{port}/requests/status.json?command="
        outputs.request("GET", control + "seek&val=60", headers=sources._basic("", "test"))
        time.sleep(1.2)
        self.assertAlmostEqual(source.read().position, 61.2, delta=1.0)
        outputs.request("GET", control + "pl_pause", headers=sources._basic("", "test"))
        time.sleep(0.6)
        self.assertFalse(source.read().playing)


if __name__ == "__main__":
    unittest.main()
