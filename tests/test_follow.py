import json
import os
import random
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cinehomefx import android, cues, follow, library, outputs, sources  # noqa: E402


def dump(*sessions, uptime=5000.0):
    """Same shape as real `dumpsys media_session` output, filtered by android.COMMAND."""
    lines = []
    for s in sessions:
        state = s.get("state", "PLAYING(3)")
        lines += [f"      package={s['app']}", f"      active={str(s.get('active', True)).lower()}",
                  f"      state=PlaybackState {{state={state}, position={s.get('position', 0)}, buffered position=99000, speed={s.get('speed', 1.0)}, "
                  f"updated={s.get('updated', 0)}, actions=1018, custom actions=[], active item id=0, error=null}}"]
        if "meta" in s:
            lines.append(f"      metadata: size=5, description={s['meta']}")
    return "\n".join(lines) + ("" if uptime is None else f"\n{uptime:.2f} 9000.00")


def film(title="Testfilm", *events, **more):
    return {**cues.document(title, 600, list(events)), **more}


class Reading(unittest.TestCase):
    def one(self, **s):
        return android.pick(android.parse(dump({"app": "x", **s}))[0])

    def test_old_and_new_android_notation(self):
        self.assertEqual(self.one(state="3")["state"], 3)
        self.assertEqual(self.one(state="PAUSED(2)")["state"], 2)

    def test_position_is_not_the_buffered_position(self):
        self.assertEqual(self.one(position=13584)["position"], 13584)

    def test_titles(self):
        for meta, want in {"Supergirl, , null": ("Supergirl", ""), "Folge 3, Dark, null": ("Folge 3", "Dark"), "null": ("", "")}.items():
            s = self.one(meta=meta)
            self.assertEqual((s["title"], s["subtitle"]), want)

    def test_playing_app_wins_over_paused_and_inactive(self):
        sessions, _ = android.parse(dump({"app": "a", "state": "PAUSED(2)"}, {"app": "b", "active": False}, {"app": "c"}))
        self.assertEqual(android.pick(sessions)["app"], "c")

    def test_clock_calculates_between_reports(self):
        c = android.Clock()
        s = {**self.one(position=60000, updated=4990000), "app": "x"}       # reported 10 s before uptime 5000
        c.observe(100.0, 100.2, 5000.0, s)
        self.assertAlmostEqual(c.at(100.1), 70.0, places=3)
        self.assertAlmostEqual(c.at(103.1), 73.0, places=3)

    def test_fast_answers_beat_slow_ones(self):
        c, s = android.Clock(), self.one(position=0, updated=0)
        c.observe(10, 12, 100.0, s)            # somewhere within 2 s
        c.observe(20, 20.02, 109.5, s)         # exact
        self.assertAlmostEqual(c.at(20.01), 109.5, places=2)

    # Measured on an Nvidia Shield 2017: how far each Plex report was off (seconds), one report every 3 s.
    PLEX = [0.87, -0.17, -0.11, -0.15, -0.2, 0.77, 0.73, 0.04, 0.0, -0.04, -0.08, 0.76, 0.72]

    def feed(self, clock, errors, film=lambda device: device - 1000.0):
        worst = []
        for i, error in enumerate(errors):
            device = 5000.0 + 3 * i
            report = {"app": "plex", "title": "x", "state": 3, "speed": 1.0, "position": (film(device) + error) * 1000, "updated": device * 1000}
            clock.observe(device - 4000, device - 4000, device, report)
            worst.append(abs(clock.at(device - 4000 + 1.0) - film(device + 1.0)))
        return worst

    def test_sloppy_reports_are_evened_out(self):
        c = android.Clock()
        worst = self.feed(c, self.PLEX)
        self.assertGreater(max(worst[:2]), 0.5)                    # the raw reports really are that bad
        self.assertLess(max(worst[6:]), 0.2)                       # after seven reports they no longer matter
        self.assertLessEqual(c.jitter, 0.25)

    def test_exact_apps_stay_exact_and_are_trusted_at_once(self):
        c = android.Clock()
        self.assertLess(max(self.feed(c, [0.0] * 5)), 0.001)       # Netflix, measured: no deviation at all
        self.assertEqual(c.jitter, 0.05)

    def test_sloppy_app_is_not_trusted_for_flashes_at_first(self):
        c = android.Clock()
        self.feed(c, self.PLEX[:3])
        self.assertGreater(c.jitter, 0.25)

    def test_skipping_is_followed_immediately(self):
        c = android.Clock()
        self.feed(c, self.PLEX)
        self.assertLess(self.feed(c, [0.0], film=lambda device: device + 400.0)[0], 0.01)     # jumped 23 minutes ahead

    def test_live_and_paused_have_no_running_position(self):
        for s in ({"position": -1, "speed": 0.0}, {"state": "PAUSED(2)"}):
            c = android.Clock()
            c.observe(0, 0, 10.0, self.one(**s))
            self.assertIsNone(c.at(1))


class Finding(unittest.TestCase):
    docs = [film("Sintel", aka=["Sintel - Open Movie by Blender Foundation"]), film("Geheimnisse", series="Dark"), film("Geheimnisse", series="Lost")]

    def test_exact_titles_start_and_similar_ones_only_suggest(self):
        self.assertEqual(library.find(self.docs, "SINTEL")[0]["title"], "Sintel")
        self.assertEqual(library.find(self.docs, "Sintel – Open Movie by Blender Foundation")[0]["title"], "Sintel")
        exact, maybe = library.find(self.docs, "Sintel Trailer 4K")
        self.assertIsNone(exact)
        self.assertEqual([d["title"] for d in maybe], ["Sintel"])

    def test_episode_needs_its_series(self):
        self.assertEqual(library.find(self.docs, "Geheimnisse", "Dark")[0]["series"], "Dark")
        self.assertIsNone(library.find(self.docs, "Geheimnisse")[0])

    def test_no_title_finds_nothing(self):
        self.assertEqual(library.find(self.docs, ""), (None, []))

    def test_other_cuts_and_speeds(self):
        self.assertEqual(library.film_time(film(), "x", 50), 50)
        shifted = film(timing={"n": [[0, 4]], "pal": [[0, 0], [100, 96]]})
        self.assertEqual(library.film_time(shifted, "n", 50), 46)
        self.assertAlmostEqual(library.film_time(shifted, "pal", 48), 50)
        self.assertAlmostEqual(library.film_time(shifted, "pal", 192), 200)


class Switching(unittest.TestCase):
    def test_off_is_repeated_until_it_works(self):
        calls = []

        def flaky(device, step):
            calls.append(step)
            if len(calls) < 3:
                raise ConnectionError("weg")

        s = follow.Switcher(flaky, tell=lambda _: None, pause=0.01)
        s({"id": "a", "name": "a"}, None, None)
        s.close()
        self.assertEqual(calls, [None] * 3)

    def test_slow_devices_end_in_the_right_state(self):
        calls = []

        def slow(device, step):
            time.sleep(0.03)
            calls.append(step)

        s, d = follow.Switcher(slow), {"id": "a", "name": "a"}
        for i in range(20):
            s(d, {"value": 1.0} if i % 2 == 0 else None, i)
        s.close()
        self.assertIsNone(calls[-1])
        self.assertLess(len(calls), 20)


class FakeHome:
    """Home Assistant plus television: plays, pauses, seeks and answers with realistic delays."""

    def __init__(self):
        self.calls, self.base, self.down = [], 7200.0 - time.monotonic(), False
        self.app, self.meta = "com.netflix.ninja", None
        self.set(0, True)
        home = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                service = self.path.split("?")[0].removeprefix("/api/services/").replace("/", ".")
                if home.down or self.headers["Authorization"] != "Bearer t":
                    self.send_response(503 if home.down else 401)
                    self.end_headers()
                    return
                body = []
                if service == "androidtv.adb_command":
                    time.sleep(random.uniform(0.02, 0.15))
                    text = home.dump()
                    time.sleep(random.uniform(0.02, 0.15))
                    body = {"changed_states": [], "service_response": {data["entity_id"]: {"adb_response": text}}}
                else:
                    home.calls.append((home.position(), service, data["entity_id"]))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def uptime(self):
        return time.monotonic() + self.base

    def set(self, position, playing):
        self.start, self.since, self.playing = position, self.uptime(), playing

    def position(self):
        return self.start + (self.uptime() - self.since if self.playing else 0)

    def dump(self):
        s = {"app": self.app, "state": "PLAYING(3)" if self.playing else "PAUSED(2)", "position": int(self.start * 1000), "updated": int(self.since * 1000)}
        return dump({**s, **({"meta": self.meta} if self.meta else {})}, uptime=self.uptime())


class EndToEnd(unittest.TestCase):
    room = {"size": {"w": 4, "d": 5}, "seats": [{"x": 2, "y": 3}], "limits": {}, "devices": [
        {"id": "l", "type": "bulb", "name": "Lampe", "x": 2, "y": 1, "via": "ha", "target": "light.l"},
        {"id": "f", "type": "fan", "name": "Ventilator", "x": 2, "y": 1, "via": "ha", "target": "fan.f"},
        {"id": "h", "type": "heater", "name": "Heizer", "x": 2, "y": 1, "via": "ha", "target": "switch.h"}]}

    def play(self, home, script, doc, title=None):
        stop, said = threading.Event(), []
        hub = outputs.Hub({"connections": {"ha": {"type": "homeassistant", "url": home.url, "secret_env": "T"}}}, {"T": "t"})
        source = sources.make({"type": "android", "via": "ha", "device": "media_player.tv"}, hub)
        switch = follow.Switcher(hub.send, tell=said.append, pause=0.1)
        worker = threading.Thread(target=follow.run, args=(source.read, lambda d, s, t: switch(d, s, t), [doc], self.room, title),
                                  kwargs={"stop": stop.is_set, "tell": said.append, "can": hub.can})
        worker.start()
        script()
        stop.set()
        worker.join()
        switch.close()
        home.server.shutdown()
        home.server.server_close()
        return said

    def test_resume_seek_and_pause(self):
        home = FakeHome()
        home.set(100, True)                                  # somebody resumes in the middle
        doc = film("Testfilm", cues.event(102, 0.3, "flash", 1), cues.event(203, 0.3, "flash", 1), cues.event(203, 60, "wind", 0.8, frm="front"),
                   cues.event(205, 10, "warmth", 1))

        def script():
            time.sleep(2.8)
            home.set(200, True)                              # skips ahead
            time.sleep(4.5)
            home.set(home.position(), False)                 # pause in the middle of the wind
            time.sleep(2.6)

        said = self.play(home, script, doc, title="Testfilm")
        on = [p for p, s, e in home.calls if s == "light.turn_on"]
        self.assertEqual(len(on), 2)
        for got, want in zip(on, (101.9, 202.9)):            # bulbs start 0.1 s early
            self.assertLess(abs(got - want), 0.15)
        self.assertEqual([s for _, s, e in home.calls if e == "fan.f"][-1], "fan.turn_off")
        self.assertLess(abs([p for p, s, e in home.calls if s == "fan.set_percentage"][0] - 201.5), 0.8)
        self.assertFalse([c for c in home.calls if c[2] == "switch.h"])      # heaters need a watchdog first
        self.assertTrue(any("Heizer" in t for t in said))

    def test_netflix_without_title_does_nothing_but_explains(self):
        home = FakeHome()
        said = self.play(home, lambda: time.sleep(0.8), film("Testfilm", cues.event(0, 50, "wind", 1)))
        self.assertEqual(home.calls, [])
        self.assertTrue(any("verrät den Titel nicht" in t for t in said), said)

    def test_youtube_title_starts_by_itself(self):
        home = FakeHome()
        home.app, home.meta = "com.teamsmart.smarttube", "Testfilm, Irgendein Kanal • 5 Aufrufe, null"
        self.play(home, lambda: time.sleep(1.0), film("Testfilm", cues.event(0, 50, "wind", 1)))
        self.assertIn("fan.set_percentage", [s for _, s, _ in home.calls])
        self.assertEqual(home.calls[-1][1], "fan.turn_off")


if __name__ == "__main__":
    unittest.main()
