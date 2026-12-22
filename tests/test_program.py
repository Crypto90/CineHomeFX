"""The program behind the window: AI services, rooms, films, secrets and a whole evening, all against stand-ins."""
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.dirname(os.path.abspath(__file__))]

from cinehomefx import ai, collection, cues, discover, outputs, planner, program, providers, server  # noqa: E402
from test_follow import FakeHome  # noqa: E402


class Service:
    """A web server whose answers the test decides: answer(method, path, body, headers) -> data or (status, headers, data)."""

    def __init__(self, answer):
        self.seen = []
        me = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def handle_one(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body, headers = json.loads(raw) if raw else None, {k.lower(): v for k, v in self.headers.items()}
                me.seen.append((self.command, self.path, body, headers))
                out = answer(self.command, self.path, body, headers)
                status, more, data = out if isinstance(out, tuple) else (200, {}, out)
                data = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(status)
                for k, v in {**more, "Content-Length": str(len(data))}.items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):      # the program had seen enough
                    self.close_connection = True

            do_GET = do_POST = do_PUT = handle_one

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.url = "http://" + self.host

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def verdicts(*numbers):
    return json.dumps({"scenes": [{"scene": n, "setting": f"s{n}", "drop": [], "keep": [], "add": []} for n in numbers]})


def chat(text, **more):
    return {"choices": [{"finish_reason": "stop", "message": {"content": text}, **more}], "usage": {"prompt_tokens": 100, "completion_tokens": 10}}


SCHEMA, PARTS = {"type": "object"}, [("scene one", b"\xff\xd8one"), ("scene two", b"\xff\xd8two")]


class AiServices(unittest.TestCase):
    def serve(self, answer):
        s = Service(answer)
        self.addCleanup(s.close)
        return s

    def test_openai_dialect(self):
        s = self.serve(lambda *_: chat(verdicts(1)))
        p = providers.Provider("openai", "k", "m", s.url)
        self.assertEqual(p.judge("brief", SCHEMA, PARTS)["scenes"][0]["setting"], "s1")
        method, path, body, headers = s.seen[0]
        self.assertEqual((method, path, headers["authorization"]), ("POST", "/chat/completions", "Bearer k"))
        self.assertEqual([c["type"] for c in body["messages"][1]["content"]], ["text", "image_url"] * 2)
        self.assertTrue(body["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,/9"))
        self.assertEqual(body["response_format"]["json_schema"]["schema"], SCHEMA)
        self.assertNotIn("max_tokens", body)                  # newer OpenAI models refuse it
        self.assertEqual(p.used, [100, 10])

    def test_mistral_wants_the_picture_as_plain_text(self):
        s = self.serve(lambda *_: chat(verdicts(1)))
        providers.Provider("mistral", "k", "m", s.url).judge("brief", SCHEMA, PARTS)
        self.assertIsInstance(s.seen[0][2]["messages"][1]["content"][1]["image_url"], str)

    def test_server_without_schema_support_gets_it_in_the_prompt(self):
        s = self.serve(lambda m, p, body, h: (400, {}, {"error": "unknown field"}) if "response_format" in body else chat("Sure!\n```json\n" + verdicts(1) + "\n```"))
        p = providers.Provider("custom", "", "m", s.url)
        for _ in range(2):
            self.assertEqual(len(p.judge("brief", SCHEMA, PARTS)["scenes"]), 1)
        self.assertEqual(len(s.seen), 3)                      # tried once, then remembered
        self.assertIn("JSON schema", s.seen[-1][2]["messages"][0]["content"])
        self.assertNotIn("authorization", s.seen[0][3])

    def test_busy_services_are_asked_again_and_wrong_keys_are_not(self):
        waits, answers = [], [(429, {"Retry-After": "7"}, {}), (503, {}, {}), chat(verdicts(1))]
        s = self.serve(lambda *_: answers.pop(0))
        providers.Provider("openai", "k", "m", s.url, sleep=waits.append).judge("brief", SCHEMA, PARTS)
        self.assertEqual(waits, [7, 10])
        s = self.serve(lambda *_: (401, {}, {"error": {"message": "Incorrect API key"}}))
        with self.assertRaisesRegex(ConnectionError, "OpenAI: Incorrect API key"):
            providers.Provider("openai", "k", "m", s.url, sleep=waits.append).judge("brief", SCHEMA, PARTS)
        self.assertEqual((len(s.seen), len(waits)), (1, 2))

    def test_ollama_gets_pictures_and_enough_context(self):
        s = self.serve(lambda m, path, *_: {"models": [{"name": "b"}, {"name": "a"}]} if path == "/api/tags" else {"message": {"content": "<think>{hm}</think>" + verdicts(1)}, "prompt_eval_count": 5, "eval_count": 6})
        p = providers.Provider("ollama", "", "a", s.url)
        self.assertEqual(p.models(), ["a", "b"])
        self.assertEqual(len(p.judge("brief", SCHEMA, PARTS[:1])["scenes"]), 1)
        body = s.seen[-1][2]
        self.assertEqual((len(body["messages"][1]["images"]), body["format"], body["stream"]), (1, SCHEMA, False))
        self.assertGreater(body["options"]["num_ctx"], 4096)
        self.assertEqual(p.used, [5, 6])

    def test_clear_messages(self):
        with self.assertRaisesRegex(ConnectionError, "Is it running"):
            providers.Provider("ollama", "", "a", "http://127.0.0.1:9").judge("", SCHEMA, PARTS)
        with self.assertRaisesRegex(ValueError, "no model"):
            providers.Provider("ollama").judge("", SCHEMA, PARTS)
        with self.assertRaisesRegex(ValueError, "key is missing"):
            providers.from_setup({"ai": {"use": "openai"}}, environ={})
        for text in ("", "no idea", '{"scenes": [{"sce'):
            with self.assertRaises(providers.Unusable):
                providers.read_json(text)

    def test_only_addresses_at_home_count_as_local(self):
        for url, local in (("http://localhost:1/v1", True), ("http://192.168.1.5:80", True), ("http://pc.local/v1", True), ("https://ai.example.com/v1", False), ("http://172.99.0.1", False)):
            self.assertEqual(providers.Provider("custom", url=url).local, local, url)

    def test_every_service_is_complete(self):
        for name, info in providers.PROVIDERS.items():
            self.assertIn(info["api"], ("anthropic", "openai", "ollama"), name)
            self.assertTrue(info["label"] and info["per_request"] >= 1, name)


class Direction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        with open(os.path.join(self.tmp.name, "s.jpg"), "wb") as f:
            f.write(b"\xff\xd8")

    def scenes(self, n):
        return [{"scene": i, "start": i, "end": i + 1, "candidates": [], "sheet": "s.jpg"} for i in range(1, n + 1)]

    def test_claude_one_declined_scene_does_not_cost_the_others(self):
        sent = []

        class Messages:
            def create(self, **kw):
                numbers = [json.loads(b["text"])["scene"] for b in kw["messages"][0]["content"] if b["type"] == "text"]
                sent.append(numbers)
                if 3 in numbers:
                    return types.SimpleNamespace(stop_reason="refusal", content=[])
                return types.SimpleNamespace(stop_reason="end_turn", usage=types.SimpleNamespace(input_tokens=1, output_tokens=2),
                                             content=[types.SimpleNamespace(type="thinking"), types.SimpleNamespace(type="text", text=verdicts(*numbers))])

        client, said = types.SimpleNamespace(beta=types.SimpleNamespace(messages=Messages())), []
        out = ai.ask(self.tmp.name, self.scenes(10), providers.Provider("claude", client=client), tell=said.append)
        self.assertEqual(sent[0], list(range(1, 9)))          # eight scenes at once
        self.assertEqual(sorted(s["scene"] for s in out["scenes"]), [1, 2, 4, 5, 6, 7, 8, 9, 10])
        self.assertEqual(len(said), 1)
        self.assertIn("Scene 3", said[0])

    def test_interrupted_run_goes_on_where_it_stopped(self):
        class Provider:
            name, model, per_request, asked = "x", "m", 1, []

            def judge(self, system, schema, parts):
                n = json.loads(parts[0][0])["scene"]
                self.asked.append(n)
                if self.asked == [1, 2, 3]:
                    raise ConnectionError("gone")
                return json.loads(verdicts(99))               # small models lose count; the number is corrected

        p, keep = Provider(), os.path.join(self.tmp.name, "part.json")
        with self.assertRaises(ConnectionError):
            ai.ask(self.tmp.name, self.scenes(4), p, keep=keep)
        out = ai.ask(self.tmp.name, self.scenes(4), p, keep=keep)
        self.assertEqual(p.asked, [1, 2, 3, 3, 4])
        self.assertEqual([s["scene"] for s in out["scenes"]], [1, 2, 3, 4])


def packet(*records):
    """An mDNS answer: [(name, type, data)]"""
    out = struct.pack("!6H", 0, 0x8400, 0, len(records), 0, 0)
    for name, kind, data in records:
        out += b"".join(bytes([len(p.encode())]) + p.encode() for p in discover.split(name)) + b"\0" + struct.pack("!HHIH", kind, 1, 60, len(data)) + data
    return out


class NetworkSearch(unittest.TestCase):
    def test_answers_are_read(self):
        data = packet(("TV. Room._hue._tcp.local", discover.SRV, struct.pack("!3H", 0, 0, 443) + b"\0"), ("TV. Room._hue._tcp.local", discover.TXT, b"\x0bmodelid=BSB"))
        self.assertEqual(discover.read_answer(data), [("TV. Room._hue._tcp.local", discover.SRV, 443), ("TV. Room._hue._tcp.local", discover.TXT, {"modelid": "BSB"})])

    def test_findings_have_what_the_setup_needs(self):
        e = lambda service, **text: discover.entry(f"_{service}._tcp.local", "n", "10.0.0.5", 80, text)  # noqa: E731
        self.assertEqual(e("home-assistant", internal_url="http://ha.local:8123/", location_name="Home")["url"], "http://ha.local:8123")
        self.assertEqual(e("hue")["url"], "https://10.0.0.5")
        self.assertEqual(e("shelly")["target"], "10.0.0.5")
        self.assertIsNone(e("http"))                           # any web server is not a device
        self.assertTrue(e("plexmediasvr")["player"])

    def test_broken_answers_do_not_stop_the_search(self):
        with self.assertRaises((ValueError, IndexError, struct.error)):
            discover.read_answer(struct.pack("!6H", 0, 0, 0, 1, 0, 0) + b"\xc0\x0c")


class InTemporaryHome(unittest.TestCase):
    def setUp(self):
        self.tmp, here = tempfile.TemporaryDirectory(), os.getcwd()
        path = list(sys.path)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(os.chdir, here)
        self.addCleanup(lambda: sys.path.__setitem__(slice(None), path))
        self.p = program.Program(self.tmp.name, tell=lambda text: None)
        self.addCleanup(self.p.close)

    def room(self, *devices):
        return {**program.EMPTY_ROOM, "devices": [{"id": f"d{i}", "name": d["type"], "x": 1, "y": 1, **d} for i, d in enumerate(devices)]}

    def finished(self, seconds=60):
        end = time.monotonic() + seconds
        while any(j["state"] in ("waiting", "running") for j in self.p.do_jobs()):
            self.assertLess(time.monotonic(), end, "the job does not end")
            time.sleep(0.02)
        return self.p.do_jobs()[-1]


class Settings(InTemporaryHome):
    def test_secrets_never_leave_their_files(self):
        self.p.do_save_ai("openai", "m", secret="sk-very-secret")
        self.p.do_save_connection("homeassistant", {"url": "10.0.0.2:8123"}, "ha-very-secret")
        with open("setup.json", encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("very-secret", text)
        self.assertNotIn("very-secret", json.dumps(self.p.state()))
        self.assertTrue(self.p.state()["connections"]["ha"]["has_secret"])
        self.assertEqual(self.p.state()["connections"]["ha"]["url"], "http://10.0.0.2:8123")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat("secrets/ai-openai").st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat("secrets").st_mode), 0o700)
        self.p.do_save_connection("homeassistant", {"url": "http://10.0.0.3:8123"}, "", "ha")        # empty = keep the token
        self.assertEqual(outputs.secret_of(self.p.setup()["connections"]["ha"], "ha"), "ha-very-secret")
        self.p.do_forget_connection("ha")
        self.assertFalse(os.path.exists("secrets/connection-ha"))

    def test_rooms(self):
        name = self.p.do_new_room(name="Größe & Käse")["room"]
        self.assertEqual(name, "groesse-kaese")
        self.p.do_save_room(name, {**self.room({"type": "fan"}), "name": "x"})
        self.assertEqual(len(self.p.state()["rooms"][name]["devices"]), 1)
        for bad in ("starter", "../x", ""):
            with self.assertRaises(ValueError):
                self.p.do_save_room(bad, self.room())
        self.p.do_delete_room(name)
        self.assertEqual(self.p.state()["rooms"], {})

    def test_pairing_a_hue_bridge(self):
        pressed = []

        def bridge(method, path, body, headers):
            if path == "/api":
                return [{"success": {"username": "key-1"}}] if pressed else [{"error": {"type": 101}}]
            return {"data": [{"id": "abc", "metadata": {"name": "Globe"}}]} if headers.get("hue-application-key") == "key-1" else {}
        s = Service(bridge)
        self.addCleanup(s.close)
        with self.assertRaisesRegex(ValueError, "Press the round button"):
            self.p.do_pair_hue(s.url)
        pressed.append(1)
        self.assertEqual(self.p.do_pair_hue(s.url), {"name": "hue"})
        self.assertEqual(self.p.do_targets("hue", "bulb"), [{"value": "abc", "label": "Globe"}])
        self.assertIn("1 lamp", self.p.do_check("connection", "hue")["text"])

    def test_trying_a_device(self):
        s = Service(lambda *_: {})
        self.addCleanup(s.close)
        real, program.time.sleep = time.sleep, lambda seconds: None
        self.addCleanup(setattr, program.time, "sleep", real)
        self.p.do_try_device({"id": "h", "name": "Heater", "type": "heater", "via": "shelly", "target": s.host})
        self.assertEqual(len(s.seen), 2)
        self.assertIn("toggle_after=4", s.seen[0][1])          # off again even if this computer dies now
        self.assertIn("on=false", s.seen[1][1])
        for wrong in ({"type": "heater", "via": "webhook", "target": s.url}, {"type": "bulb", "via": "shelly", "target": ""},
                      {"type": "bulb", "via": "shelly", "target": s.host, "follows_picture": True}):
            with self.assertRaises(ValueError):
                self.p.do_try_device({"id": "x", "name": "x", **wrong})
        self.assertEqual(len(s.seen), 2)

    def test_check_of_an_ai_service_uses_a_real_scene(self):
        s = Service(lambda m, path, body, h: {"data": [{"id": "models/v"}]} if path == "/models" else chat(verdicts(4)))
        self.addCleanup(s.close)
        self.p.do_save_ai("custom", "v", s.url)
        self.assertEqual(self.p.do_models(), {"models": ["v"]})
        self.assertIn("It sees: s4", self.p.do_check("ai")["text"])

    def test_installing_a_library_without_admin_rights(self):
        called = []
        real, program.subprocess.run = subprocess.run, lambda command, **kw: called.append(command) or types.SimpleNamespace(returncode=1, stderr="x\nno network")
        self.addCleanup(setattr, program.subprocess, "run", real)
        self.p.do_install_claude()
        job = self.finished()
        self.assertEqual((job["state"], job["notes"]), ("failed", ["Installing did not work: no network"]))
        self.assertEqual(called[0][called[0].index("--target") + 1], os.path.join(self.p.home, "packages"))


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class Films(InTemporaryHome):
    def test_from_film_file_to_directed_effects(self):
        path = os.path.join(self.tmp.name, "My.Film.2020.mp4")
        shutil.copy(os.path.join(ROOT, "demo", "demo.mp4"), path)
        self.p.do_add_film(path)
        self.assertEqual(self.finished()["state"], "done")
        card = next(c for c in self.p.cards() if c["id"] == "my-film")
        self.assertEqual((card["title"], card["directed"], card["there"]), ("My Film", False, True))
        with open("films.json", encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"my-film": "My.Film.2020.mp4"})         # the folder may move
        with self.assertRaisesRegex(ValueError, "already in the library"):
            self.p.do_add_film(path)

        cold = {"t": 2, "dur": 5, "effect": "cool", "level": 0.4, "from": "around", "color": "", "why": "Snow"}
        s = Service(lambda m, p, body, h: chat(json.dumps({"scenes": [{"scene": 1, "setting": "Snow", "drop": [], "keep": [], "add": [cold]}]})))
        self.addCleanup(s.close)
        self.p.do_save_ai("custom", "v", s.url)
        self.p.do_direct("my-film", "ai")
        self.assertEqual(self.finished()["state"], "done", self.p.do_jobs())
        self.assertIn("Snow", [e.get("why") for e in self.p.document("my-film")["events"]])
        self.assertEqual(self.p.do_preview("my-film"), {"ready": True})

        self.p.do_edit_film("my-film", "Other", ["Alias"], "")
        self.p.do_same_title("my-film", "Seen on TV")
        self.assertEqual(self.p.document("my-film")["aka"], ["Alias", "Seen on TV"])
        self.p.do_forget_film("my-film")
        self.assertTrue(os.path.exists(path))                  # the film itself is never touched
        with self.assertRaises(ValueError):
            self.p.do_forget_film("demo")

    def test_effect_file_first_film_later(self):
        fx = os.path.join(self.tmp.name, "gift.fx.json")
        cues.save(fx, cues.document("Gift", 90, [cues.event(1, 2, "wind", 0.5)]))
        self.assertEqual(self.p.do_add_film(fx), {"film": "gift"})
        with self.assertRaisesRegex(ValueError, "film file is needed"):
            self.p.do_direct("gift", "measure")
        self.assertEqual(self.p.do_link_film("gift", os.path.join(ROOT, "demo", "demo.mp4")), {"note": ""})
        self.assertTrue(next(c for c in self.p.cards() if c["id"] == "gift")["there"])

    def test_a_job_can_be_stopped(self):
        going = threading.Event()

        def work(job):
            while True:
                job.progress("Turning", 1, 2)
                going.set()
                time.sleep(0.01)
        number = self.p.job("x", "Endless", work)["job"]
        going.wait(5)
        self.p.do_cancel(number)
        self.assertEqual(self.finished(5)["state"], "stopped")


class ByHand(InTemporaryHome):
    """Moving, deleting and strengthening effects in the timeline."""

    def setUp(self):
        super().setUp()
        cues.save(os.path.join("library", "gift.fx.json"), {**cues.document("Gift", 90, [cues.event(1, 2, "wind", 0.5, why="Breeze"), cues.event(30, 1, "hit", 0.6)]),
                                                            "aka": ["The Gift"], "timing": {"tv": [[0, 4]]}})

    def card(self, name="gift"):
        return next(c for c in self.p.cards() if c["id"] == name)

    def test_changes_are_kept(self):
        wind, hit = self.p.document("gift")["events"]
        self.assertFalse(self.card()["edited"])
        added = {"t": 5, "dur": 0.2, "effect": "flash", "level": 0.7, "color": "#FFFFFF", "src": "hand", "id": "h1", "junk": 1}
        self.assertEqual(self.p.do_save_effects("gift", [added, {**hit, "t": 12.34, "level": 0.9, "src": "hand"}]), {"film": "gift", "copy": False})
        doc = self.p.document("gift")
        self.assertEqual([(e["id"], e["t"], e["level"], e["src"]) for e in doc["events"]], [("h1", 5.0, 0.7, "hand"), (hit["id"], 12.34, 0.9, "hand")])
        self.assertNotIn("junk", doc["events"][0])
        self.assertEqual((doc["aka"], doc["timing"], self.card()["edited"]), (["The Gift"], {"tv": [[0, 4]]}, True))
        self.assertEqual(self.p.library()["gift"]["events"], doc["events"])          # the next evening uses them

    def test_nonsense_is_refused_and_changes_nothing(self):
        before = self.p.document("gift")
        for bad in ({"t": 95, "dur": 1, "effect": "wind", "level": 1}, {"t": 1, "dur": 0, "effect": "wind", "level": 1}, {"t": 1, "dur": 1, "effect": "laser", "level": 1},
                    {"t": 1, "dur": 1, "effect": "wind"}, {"t": float("nan"), "dur": 1, "effect": "wind", "level": 1}, {"t": 1, "dur": 1, "effect": "glow", "level": 1, "color": "red"},
                    {"t": 1, "dur": 1, "effect": "glow", "level": 1, "color": 7}, "wind", None):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.p.do_save_effects("gift", [bad])
        with self.assertRaises(ValueError):
            self.p.do_save_effects("gift", {"t": 1})
        self.assertEqual(self.p.document("gift"), before)

    def test_double_and_missing_ids_are_sorted_out(self):
        e = {"t": 1, "dur": 1, "effect": "wind", "level": 0.5}
        self.p.do_save_effects("gift", [{**e, "id": "h0"}, {**e, "id": "h0"}, e, {**e, "id": "<b>"}])
        ids = [x["id"] for x in self.p.document("gift")["events"]]
        self.assertEqual(len(set(ids)), 4)
        self.assertNotIn("<b>", ids)

    def test_the_example_is_copied_not_changed(self):
        example = self.p.document("demo")
        self.assertEqual(self.p.do_save_effects("demo", example["events"][:-1]), {"film": "demo-2", "copy": True})
        self.assertEqual(self.p.document("demo"), example)
        self.assertEqual(len(self.p.document("demo-2")["events"]), len(example["events"]) - 1)
        self.assertTrue(self.card("demo-2")["there"])
        self.assertTrue(self.p.folder("demo-2", self.p.film("demo-2")["path"]).startswith("work"))      # never into the example's folder

    def test_a_new_analysis_keeps_the_version_before(self):
        path = os.path.join(self.tmp.name, "Gift.mp4")
        shutil.copy(os.path.join(ROOT, "demo", "demo.mp4"), path)
        self.p.do_link_film("gift", path)
        mine = [{"t": 3, "dur": 4, "effect": "warmth", "level": 0.8, "why": "Mine"}]
        self.p.do_save_effects("gift", mine)
        with self.assertRaisesRegex(ValueError, "no version before"):
            self.p.do_swap_version("gift")
        self.p.do_direct("gift", "measure")
        with self.assertRaisesRegex(ValueError, "being analysed"):
            self.p.do_save_effects("gift", mine)
        self.assertEqual(self.finished()["state"], "done")
        self.assertEqual((self.card()["edited"], self.card()["before"]), (False, True))
        measured = self.p.document("gift")["events"]
        self.p.do_edit_film("gift", "The Present", [], "")
        self.p.do_swap_version("gift")
        doc = self.p.document("gift")
        self.assertEqual(([e["why"] for e in doc["events"]], doc["edited"], doc["title"], "aka" in doc), (["Mine"], True, "The Present", False))
        self.p.do_swap_version("gift")
        self.assertEqual(self.p.document("gift")["events"], measured)


class SharedCollection(InTemporaryHome):
    """Effect files from other people, against a stand-in for the folder on GitHub."""

    def setUp(self):
        super().setUp()
        self.files = {"gift.fx.json": {**cues.document("Gift", 90, [cues.event(1, 2, "wind", 0.5, why="Breeze")]), "aka": ["Das Geschenk"], "scenes": [{"t": 0, "end": 90, "setting": "Beach"}]},
                      "gift-2.fx.json": cues.document("Gift", 300, [cues.event(1, 2, "wind", 0.5)])}
        self.broken = {}
        self.s = Service(self.answer)
        self.addCleanup(self.s.close)
        self.p.save_setup(lambda setup: setup.update(shared=self.s.url))

    def answer(self, method, path, body, headers):
        name = path.strip("/")
        if name in self.broken:
            return self.broken[name]
        if name == "index.json":
            return json.loads(collection.index([collection.entry(n, d) for n, d in self.files.items()]))
        return self.files[name] if name in self.files else (404, {}, {})

    def film(self, name="Gift.2020.1080p.mp4"):
        path = os.path.join(self.tmp.name, name)
        shutil.copy(os.path.join(ROOT, "demo", "demo.mp4"), path)
        return path

    def test_a_film_that_was_analysed_before_is_not_analysed_again(self):
        path = self.film()
        found = self.p.do_shared_for(path)
        self.assertEqual((found["title"], [(m["file"], m["differs"]) for m in found["matches"]]), ("Gift", [("gift.fx.json", 0.0), ("gift-2.fx.json", -210.0)]))
        self.assertEqual(self.p.do_take_shared("gift.fx.json", path), {"film": "gift", "note": ""})
        card = next(c for c in self.p.cards() if c["id"] == "gift")
        self.assertEqual((card["there"], card["directed"], card["edited"], self.p.do_jobs()), (True, True, False, []))
        self.assertTrue(all("Gift" not in seen[1] and seen[2] is None for seen in self.s.seen))     # no title leaves the computer
        self.assertEqual({e["file"]: e["mine"] for e in self.p.do_shared()}, {"gift.fx.json": True, "gift-2.fx.json": False})      # the other cut can still be added
        with self.assertRaisesRegex(ValueError, "already in the library"):
            self.p.do_shared_for(path)

    def test_another_cut_is_pointed_out(self):
        self.assertIn("another cut", self.p.do_take_shared("gift-2.fx.json", self.film())["note"])

    def test_without_internet_the_film_is_simply_measured(self):
        path = self.film()
        self.p.save_setup(lambda setup: setup.update(shared="http://127.0.0.1:9/"))
        found = self.p.do_shared_for(path)
        self.assertEqual(found["matches"], [])
        self.assertIn("cannot be reached", found["trouble"])
        with self.assertRaisesRegex(ConnectionError, "cannot be reached"):
            self.p.do_shared()

    def test_it_can_be_switched_off(self):
        self.p.do_shared_first(False)
        self.assertEqual(self.p.do_shared_for(self.film())["matches"], [])
        self.assertEqual(self.s.seen, [])

    def test_for_a_film_that_is_there(self):
        cues.save(os.path.join("library", "mine.fx.json"), {**cues.document("Das Geschenk", 91, [cues.event(5, 1, "hit", 1)]), "timing": {"tv": [[0, 4]]}})
        self.assertEqual([m["file"] for m in self.p.do_shared_for(film="mine")["matches"]], ["gift.fx.json"])
        self.p.do_take_shared("gift.fx.json", film="mine")
        doc = self.p.document("mine")
        self.assertEqual((doc["title"], doc["aka"], doc["timing"], [e["effect"] for e in doc["events"]]), ("Das Geschenk", ["Gift"], {"tv": [[0, 4]]}, ["wind"]))
        self.p.do_swap_version("mine")
        self.assertEqual([e["effect"] for e in self.p.document("mine")["events"]], ["hit"])

    def test_files_from_the_internet_are_not_trusted(self):
        good = self.files["gift.fx.json"]
        self.files["gift.fx.json"] = {**good, "path": "/etc/passwd", "events": [{**good["events"][0], "id": "../x", "run": "rm", "why": "x" * 5000, "src": "?"}]}
        self.p.do_take_shared("gift.fx.json")
        doc = self.p.document("gift")
        self.assertEqual(set(doc) - {"format", "title", "duration", "aka", "scenes", "events"}, set())
        self.assertEqual({k: v for k, v in doc["events"][0].items() if k in ("id", "src", "run")}, {"id": "h0", "src": "signal"})
        self.assertEqual(len(doc["events"][0]["why"]), 300)
        for name in ("../setup.json", "x.json", "https://example.com/a.fx.json", "A.fx.json", "gift.fx.json\n"):
            with self.assertRaises(ValueError, msg=name):
                self.p.do_take_shared(name)
        for bad in ({**good, "events": []}, {**good, "duration": -1}, {**good, "duration": True}, {**good, "title": 5}, {**good, "scenes": [1]}, {**good, "timing": {"tv": 3}}, {**good, "aka": 3},
                    {**good, "events": [{"t": 1}]}, {**good, "format": "other"}, [], "text"):
            self.files["gift.fx.json"] = bad
            with self.assertRaises((ValueError, ConnectionError), msg=str(bad)[:80]):
                self.p.do_take_shared("gift.fx.json")
        self.broken["gift.fx.json"] = b"[" + b"1," * collection.BIGGEST
        with self.assertRaisesRegex(ConnectionError, "far too big"):
            self.p.do_take_shared("gift.fx.json")
        self.assertEqual([n for n in self.p.films()], ["gift", "demo"])

    def test_a_strange_list_does_no_harm(self):
        self.broken["index.json"] = {"format": "cinehomefx/0.1", "films": [{"file": "../a.fx.json", "title": "Gift", "duration": 90}, {"file": "a.fx.json", "title": 5}, 7, {"file": "b.fx.json", "title": "B", "duration": "x"},
                                                                           {"file": "c.fx.json", "title": "C", "duration": 60, "aka": "no", "effects": 3}]}
        self.assertEqual([e["file"] for e in self.p.do_shared()], ["c.fx.json"])
        self.p.offered = (0.0, [])
        self.broken["index.json"] = {"format": "cinehomefx/9", "films": []}
        with self.assertRaisesRegex(ConnectionError, "Update CineHomeFX"):
            self.p.do_shared()

    def test_sharing(self):
        cues.save(os.path.join("library", "own.fx.json"), {**cues.document("Ünique Film", 60, [cues.event(5, 1, "hit", 1, why="Bang")]), "secret": "x"})
        r = self.p.do_share("own")
        self.assertEqual((r["file"], r["there"], r["address"]), ("uenique-film.fx.json", False, "https://github.com/Crypto90/CineHomeFX/new/main/shared?filename=uenique-film.fx.json"))
        self.assertEqual(cues.clean(json.loads(r["text"])), json.loads(r["text"]))
        self.assertNotIn("secret", r["text"])
        self.p.do_take_shared("gift.fx.json")
        self.assertTrue(self.p.do_share("gift")["same"])
        self.p.do_save_effects("gift", [{**self.p.document("gift")["events"][0], "level": 1}])
        r = self.p.do_share("gift")
        self.assertEqual((r["there"], r["same"], r["address"]), (True, False, "https://github.com/Crypto90/CineHomeFX/edit/main/shared/gift.fx.json"))
        self.p.save_setup(lambda setup: setup.update(shared="http://127.0.0.1:9/"))
        self.p.offered = (0.0, [])
        self.assertIn("cannot be reached", self.p.do_share("own")["trouble"])
        with self.assertRaises(ValueError):
            self.p.do_share("demo")

    def test_the_folder_in_this_project_is_in_order(self):
        entries, problems = collection.check(os.path.join(ROOT, "shared"))
        self.assertEqual(problems, [])
        with open(os.path.join(ROOT, "shared", "index.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), collection.index(entries), "run: python3 -m cinehomefx.collection shared")

    def test_problems_in_the_folder_are_found(self):
        os.makedirs("shelf")
        cues.save("shelf/a.fx.json", self.files["gift.fx.json"])
        cues.save("shelf/b.fx.json", self.files["gift.fx.json"])
        cues.save("shelf/c.fx.json", self.files["gift-2.fx.json"])
        cues.save("shelf/Bad Name.fx.json", self.files["gift-2.fx.json"])
        with open("shelf/d.fx.json", "w") as f:
            f.write("{")
        entries, problems = collection.check("shelf")
        self.assertEqual([e["file"] for e in entries], ["a.fx.json", "c.fx.json"])
        self.assertEqual([p.split(":")[0] for p in problems], ["Bad Name.fx.json", "b.fx.json", "d.fx.json"])


class Evening(InTemporaryHome):
    def setUp(self):
        super().setUp()
        self.home = FakeHome()
        self.addCleanup(self.home.server.server_close)
        self.addCleanup(self.home.server.shutdown)
        self.home.app, self.home.meta = "com.teamsmart.smarttube", "Testfilm, Some channel, null"
        self.home.set(10, True)
        cues.save("library/testfilm.fx.json", cues.document("Testfilm", 300, [cues.event(0, 250, "wind", 0.8)]))
        self.p.do_save_connection("homeassistant", {"url": self.home.url}, "t")
        self.p.do_save_player("android", {"via": "ha", "device": "media_player.tv"})
        self.name = self.p.do_new_room(self.room({"type": "fan", "via": "ha", "target": "fan.f"}), "Room")["room"]

    def until(self, true, seconds=8):
        end = time.monotonic() + seconds
        while not true():
            self.assertLess(time.monotonic(), end, self.p.do_now())
            time.sleep(0.05)

    def test_rehearsal_switches_nothing(self):
        self.p.do_start(self.name)
        self.until(lambda: any(e.get("value") for e in self.p.do_now()["log"]))
        self.p.do_stop()
        self.assertEqual(self.home.calls, [])

    def test_live_and_everything_off_at_the_end(self):
        self.p.do_start(self.name, live=True)
        with self.assertRaisesRegex(ValueError, "already running"):
            self.p.do_start(self.name)
        self.until(lambda: self.home.calls)
        now = self.p.do_now()
        self.assertEqual((now["film"], now["live"], now["report"]["title"]), ("testfilm", True, "Testfilm"))
        self.assertLess(abs(now["film_time"] - self.home.position()), 1)
        with self.assertRaisesRegex(ValueError, "Not while"):
            self.p.do_try_device({"id": "x", "name": "x", "type": "bulb", "via": "ha", "target": "light.x"})
        self.p.close()                                          # the window was closed
        self.assertEqual(self.home.calls[-1][1:], ("fan.turn_off", "fan.f"))

    def test_shift_is_remembered_for_this_app(self):
        self.p.do_start(self.name)
        self.until(lambda: self.p.do_now().get("film_time"))
        before = self.p.do_now()["film_time"] - self.home.position()
        self.p.do_shift(1.5)
        self.assertLess(abs(self.p.do_now()["film_time"] - self.home.position() - before - 1.5), 0.3)
        self.p.do_keep_shift()
        now = self.p.do_now()
        self.assertEqual(now["shift"], 0)
        self.assertLess(abs(now["film_time"] - self.home.position() - before - 1.5), 0.3)
        self.p.do_stop()
        self.assertTrue(self.p.document("testfilm")["timing"])

    def test_clear_messages(self):
        with self.assertRaisesRegex(ValueError, "Choose a room"):
            self.p.do_start("nowhere")
        self.p.do_save_player("", {})
        with self.assertRaisesRegex(ValueError, "No player"):
            self.p.do_start(self.name)


class HomeAssistantGetsItsLightBack(unittest.TestCase):
    def test_states(self):
        states = {"light.a": {"state": "on", "attributes": {"brightness": 120, "color_mode": "color_temp", "color_temp_kelvin": 2700, "rgb_color": [1, 2, 3]}},
                  "light.b": {"state": "off", "attributes": {}}, "fan.c": {"state": "on", "attributes": {"percentage": 33}},
                  "switch.h": {"state": "on", "attributes": {}}}
        s = Service(lambda m, path, *_: states.get(path.rsplit("/", 1)[1], {}) if m == "GET" else [])
        self.addCleanup(s.close)
        hub = outputs.Hub({"connections": {"ha": {"type": "homeassistant", "url": s.url, "secret_env": "K"}}}, {"K": "t"})
        self.addCleanup(hub.close)

        def after(kind, entity):
            dev = {**planner.settings({"id": entity, "name": "d", "type": kind}), "via": "ha", "target": entity}
            hub.prepare(dev)
            hub.send(dev, None)
            method, path, body, _ = s.seen[-1]
            return path.removeprefix("/api/services/"), {k: v for k, v in body.items() if k not in ("entity_id", "transition")}
        self.assertEqual(after("bulb", "light.a"), ("light/turn_on", {"brightness": 120, "color_temp_kelvin": 2700}))
        self.assertEqual(after("bulb", "light.b"), ("light/turn_off", {}))
        self.assertEqual(after("fan", "fan.c"), ("fan/set_percentage", {"percentage": 33}))
        self.assertEqual(after("heater", "switch.h"), ("switch/turn_off", {}))      # a heater is never switched back on


class OverTheWire(InTemporaryHome):
    def setUp(self):
        super().setUp()
        self.quit = threading.Event()
        self.httpd = server.make(self.p, 0, self.quit.set)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def ask(self, path, body=None, **headers):
        r = urllib.request.Request(f"http://127.0.0.1:{self.httpd.server_port}{path}", None if body is None else json.dumps(body).encode(),
                                   {"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in headers.items()}})
        try:
            with urllib.request.urlopen(r, timeout=10) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def test_pages_and_actions(self):
        for path in ("/", "/app.js", "/style.css", "/icon.png", "/api/hello", "/api/state", "/api/films/demo"):
            self.assertEqual(self.ask(path)[0], 200, path)
        status, body = self.ask("/api/start", {"room": "x"})
        self.assertEqual((status, json.loads(body)), (400, {"error": "Choose a room first"}))
        self.assertEqual(self.ask("/api/link", {"name": "x", "path": "y"})[0], 404)      # only do_... methods are actions
        self.assertEqual(self.ask("/../setup.json")[0], 404)

    def test_other_websites_are_refused(self):
        self.assertEqual(self.ask("/api/state", Sec_Fetch_Site="cross-site")[0], 403)
        self.assertEqual(self.ask("/api/state", Host="evil.example")[0], 403)
        self.assertEqual(self.ask("/api/quit", {}, Content_Type="text/plain")[0], 403)
        self.assertFalse(self.quit.is_set())
        self.assertEqual(self.ask("/api/quit", {})[0], 200)
        self.assertTrue(self.quit.wait(2))


class WindowProgram(unittest.TestCase):
    def test_closing_the_window_ends_the_program(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "CINEHOMEFX_HOME": home, "PYTHONPATH": ROOT}
            child = subprocess.Popen([sys.executable, "-m", "cinehomefx", "app", "--window", "host"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env, cwd=home)
            line = child.stdout.readline()
            self.assertTrue(line.startswith("READY http://127.0.0.1:"), line)
            with urllib.request.urlopen(line[6:].strip() + "api/state", timeout=10) as r:
                self.assertEqual(json.load(r)["home"], os.path.realpath(home) if sys.platform == "darwin" and home.startswith("/private") else home)
            child.stdin.close()                                 # what happens when the window is gone, even after a crash
            self.assertEqual(child.wait(10), 0)
            child.stdout.close()


@unittest.skipUnless(os.name == "posix", "needs signals")
class TerminalWindow(unittest.TestCase):
    def test_everything_goes_off_however_follow_is_ended(self):
        import signal
        for how in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            home = FakeHome()
            home.app, home.meta = "com.teamsmart.smarttube", "Testfilm, Some channel, null"
            home.set(10, True)
            with tempfile.TemporaryDirectory() as tmp:
                os.mkdir(os.path.join(tmp, "library"))
                os.mkdir(os.path.join(tmp, "rooms"))
                cues.save(os.path.join(tmp, "library", "t.fx.json"), cues.document("Testfilm", 300, [cues.event(0, 250, "wind", 0.8)]))
                room = {**program.EMPTY_ROOM, "devices": [{"id": "f", "name": "Fan", "type": "fan", "x": 1, "y": 1, "via": "ha", "target": "fan.f"}]}
                program.write(os.path.join(tmp, "rooms", "my-cinema.json"), room)
                program.write(os.path.join(tmp, "setup.json"), {"player": {"type": "android", "via": "ha", "device": "media_player.tv"},
                                                                "connections": {"ha": {"type": "homeassistant", "url": home.url, "secret_env": "T"}}})
                child = subprocess.Popen([sys.executable, "-m", "cinehomefx", "follow", "--live"], cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONPATH": ROOT, "T": "t"})
                end = time.monotonic() + 15
                while not home.calls and time.monotonic() < end:
                    time.sleep(0.05)
                child.stdout.close()                            # the window it printed into is gone
                child.send_signal(how)
                child.wait(20)
            home.server.shutdown()
            home.server.server_close()
            self.assertEqual([s for _, s, _ in home.calls][-1:], ["fan.turn_off"], how)


if __name__ == "__main__":
    unittest.main()
