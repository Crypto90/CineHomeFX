import json
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cinehomefx import ai, cues, detect, director, planner, signals  # noqa: E402

DEMO = os.path.join(ROOT, "demo", "demo.mp4")


def room(*devices, **limits):
    return {"size": {"w": 4, "d": 5}, "seats": [{"x": 2, "y": 3}], "limits": limits,
            "devices": [{"id": f"d{i}", "name": "", **d} for i, d in enumerate(devices)]}


def doc(*events):
    return cues.document("t", 100, list(events))


def steps(result, i=0):
    return result["devices"][i]["steps"]


@unittest.skipUnless(os.path.exists(DEMO), "run demo/make_demo.py first")
class DetectionAgainstTruth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        info = signals.probe(DEMO)
        cls.found = director.direct(detect.candidates(signals.picture(DEMO), signals.sound(DEMO, info["channels"])))
        with open(DEMO[:-4] + ".truth.json", encoding="utf-8") as f:
            cls.truth = json.load(f)

    def test_every_real_event_is_found_on_time(self):
        for want in self.truth["events"]:
            near = [e for e in self.found if e["effect"] == want["effect"] and abs(e["t"] - want["t"]) < 0.25
                    and (want.get("from") is None or cues.azimuth(e.get("from")) == want["from"])]
            self.assertTrue(near, want)

    def test_nothing_happens_in_quiet_scenes_cuts_and_music(self):
        for a, b in self.truth["quiet"]:
            self.assertEqual([e for e in self.found if e["t"] < b and e["t"] + e["dur"] > a], [])

    def test_explosion_brings_light_pressure_and_heat(self):
        near = {e["effect"] for e in self.found if 53.8 < e["t"] < 54.6}
        self.assertLessEqual({"hit", "flash", "glow", "wind", "warmth"}, near)

    def test_candidate_ids_do_not_depend_on_their_order(self):
        info = signals.probe(DEMO)
        for c in detect.candidates(signals.picture(DEMO), signals.sound(DEMO, info["channels"])):
            self.assertEqual(c["id"], f"{c['effect']}@{c['t']:.2f}")

    def test_no_invented_flashes(self):
        real = [e["t"] for e in self.truth["events"] if e["effect"] == "flash"]
        for e in self.found:
            if e["effect"] == "flash":
                self.assertTrue(any(-0.1 < e["t"] - t < 0.4 for t in real), e)


def made_up_sound(seconds, lfe_db):
    """Bass swells from the front speakers, with or without support from the effects channel."""
    import numpy as np
    n = int(seconds * signals.AFPS)
    swell = (np.arange(n) // 75) % 4 == 1
    return {"low": np.where(swell, -8.0, -60.0), "mid": np.where(swell, -14.0, -45.0), "flat": np.zeros(n), "azimuth": np.zeros(n),
            "direct": np.ones(n), "lfe": np.where(swell & (np.arange(n) < 150), -5.0, np.where(swell, lfe_db, -120.0))}


class MusicOrEffect(unittest.TestCase):
    def test_bass_without_effects_channel_needs_confirmation(self):
        sound = made_up_sound(60, -30.0)
        found = [c for c in detect.bass(sound, detect.loudness(sound)[0]) if c["effect"] == "rumble"]
        self.assertGreaterEqual(found[0]["conf"], director.KEEP)                  # the one with LFE
        self.assertTrue(all(c["conf"] < director.KEEP for c in found[1:]), found)  # film music

    def test_two_quick_hits_stay_two_hits(self):
        hits = [{"id": i, **cues.event(t, 0.4, "hit", 0.8)} for i, t in (("a", 10), ("b", 10.6))]
        self.assertEqual(len(director.direct(hits)), 2)


class Planning(unittest.TestCase):
    def test_slow_fan_starts_early(self):
        p = planner.plan(doc(cues.event(30, 20, "wind", 0.6, frm="front")), room({"type": "fan_plug", "x": 2, "y": 1}))
        self.assertEqual(steps(p)[0]["from"], 28.0)

    def test_wind_comes_from_the_right_side(self):
        p = planner.plan(doc(cues.event(30, 6, "wind", 0.8, frm="left")),
                         room({"type": "fan", "x": 0.3, "y": 3}, {"type": "fan", "x": 3.7, "y": 3}))
        self.assertTrue(steps(p, 0))
        self.assertFalse(steps(p, 1))

    def test_moving_a_fan_changes_its_job(self):
        cue = doc(cues.event(30, 6, "wind", 0.8, frm="left"))
        right = room({"type": "fan", "x": 3.7, "y": 3})
        left = room({"type": "fan", "x": 0.3, "y": 3})
        self.assertLess(planner.plan(cue, right)["coverage"], planner.plan(cue, left)["coverage"])

    def test_pass_by_travels_from_left_to_right(self):
        p = planner.plan(doc(cues.event(30, 1.5, "wind", 0.7, frm="left", to="right")),
                         room({"type": "fan_plug", "x": 0.3, "y": 3}, {"type": "fan_plug", "x": 3.7, "y": 3}))
        self.assertLess(steps(p, 0)[0]["from"], steps(p, 1)[0]["from"])

    def test_plug_stays_off_for_a_breeze_and_is_only_ever_on_or_off(self):
        breeze, storm = (planner.plan(doc(cues.event(30, 10, "wind", lv)), room({"type": "fan_plug", "x": 2, "y": 1})) for lv in (0.2, 0.7))
        self.assertEqual(steps(breeze), [])
        self.assertEqual({s["value"] for s in steps(storm)}, {1.0})

    def test_ceiling_fan_skips_a_short_gust(self):
        p = planner.plan(doc(cues.event(30, 1, "wind", 1)), room({"type": "ceiling_fan", "x": 2, "y": 3}))
        self.assertEqual(steps(p), [])
        self.assertEqual(p["cues"]["e0001"]["how"], "slow")

    def test_never_more_than_three_flashes_per_second(self):
        burst = doc(*[cues.event(10 + i * 0.1, 0.05, "flash", 1) for i in range(40)])
        p = planner.plan(burst, room({"type": "bulb", "x": 1, "y": 1}, max_flashes_per_s=3))
        times = [e["t"] for e in burst["events"] if e["id"] in p["cues"]]
        self.assertTrue(all(sum(t <= u < t + 1 for u in times) <= 3 for t in times))
        self.assertEqual(p["flashes_removed"] + len(times), 40)

    def test_flashes_can_be_switched_off(self):
        p = planner.plan(doc(cues.event(10, 0.1, "flash", 1)), room({"type": "bulb", "x": 1, "y": 1}, flash=False))
        self.assertEqual(steps(p), [])

    def test_mist_stays_within_budget(self):
        p = planner.plan(doc(*[cues.event(i * 100, 50, "mist", 0.5) for i in range(1, 10)]),
                         room({"type": "humidifier", "x": 1, "y": 1}, mist_seconds=120))
        self.assertLessEqual(sum(s["to"] - s["from"] for s in steps(p)), 120)

    def test_heater_never_runs_longer_than_allowed(self):
        p = planner.plan(doc(cues.event(10, 500, "warmth", 1)), room({"type": "heater", "x": 1, "y": 1}))
        self.assertLessEqual(max(s["to"] - s["from"] for s in steps(p)), 45)

    def test_strength_scales_and_switches_effects_off(self):
        film = doc(cues.event(10, 10, "wind", 0.8), cues.event(40, 5, "scent", 0.5))
        r = room({"type": "fan", "x": 2, "y": 1}, {"type": "diffuser", "x": 1, "y": 1})
        self.assertEqual(steps(planner.plan(film, r))[0]["value"], 0.8)
        half = planner.plan(film, {**r, "strength": {"wind": 0.5, "scent": 0}})
        self.assertEqual(steps(half)[0]["value"], 0.4)
        self.assertEqual(steps(half, 1), [])
        self.assertEqual(half["cues"]["e0002"]["how"], "off")
        self.assertGreater(half["coverage"], 0.9)                    # switched off on purpose is not a gap
        self.assertEqual(steps(planner.plan(film, {**r, "strength": {"wind": 2}}))[0]["value"], 1.0)

    def test_no_stand_in_through_an_effect_that_is_switched_off(self):
        film, r = doc(cues.event(10, 5, "warmth", 1)), room({"type": "bulb", "x": 2, "y": 1})
        self.assertEqual(planner.plan(film, {**r, "strength": {"glow": 0}})["cues"]["e0001"]["how"], "missing")

    def test_broken_room_profiles_are_explained(self):
        good = room({"type": "fan", "x": 2, "y": 1})
        planner.validate(good)
        for bad in ({"size": {"w": 0, "d": 5}}, {"seats": []}, {"devices": [{"id": "a", "type": "laserkanone", "x": 1, "y": 1}]},
                    {"devices": [{"id": "a", "type": "fan", "x": 99, "y": 1}]}, {"devices": [{"id": "a", "type": "fan", "x": 1, "y": 1}] * 2},
                    {"strength": {"wind": 9}}, {"strength": {"laser": 1}}, {"seats": [{"x": "links", "y": 1}]}):
            with self.assertRaises(ValueError, msg=bad):
                planner.validate({**good, **bad})

    def test_missing_device_gets_a_stand_in(self):
        p = planner.plan(doc(cues.event(10, 5, "warmth", 1)), room({"type": "bulb", "x": 2, "y": 1}))
        self.assertEqual(p["cues"]["e0001"]["how"], "stand-in")
        self.assertEqual(steps(p)[0]["effect"], "glow")

    def test_every_catalog_device_can_be_planned_and_more_devices_never_hurt(self):
        everything = doc(*[cues.event(60 + 40 * i, 20, fx, 0.8) for i, fx in enumerate(cues.EFFECTS) if fx != "clear"])
        base = room({"type": "bulb", "x": 1, "y": 1})
        before = planner.plan(everything, base)["coverage"]
        for kind in planner.CATALOG:
            more = {**base, "devices": base["devices"] + [{"id": "n", "type": kind, "x": 2, "y": 1}]}
            self.assertGreaterEqual(planner.plan(everything, more)["coverage"], before, kind)


class SceneJudgement(unittest.TestCase):
    scenes = [{"scene": 1, "start": 0.0, "end": 10.0}]

    def test_bad_answers_are_ignored_and_times_clamped(self):
        good = {"t": 8, "dur": 50, "effect": "mist", "level": 3, "from": "around", "color": "", "why": "x"}
        answer = {"scenes": [{"scene": 1, "setting": "s", "drop": ["c0001", "c9999"], "keep": [], "add": [
            good, {**good, "effect": "flash"}, {**good, "t": "soon"}, {**good, "color": "red", "effect": "glow"}]}, {"scene": 99}]}
        v = ai.verdict(answer, self.scenes, [{"id": "c0001"}])
        self.assertEqual(v["drop"], ["c0001"])
        self.assertEqual([(c["t"], c["dur"], c["level"]) for c in v["add"]], [(8.0, 2.0, 1.0)])
        self.assertEqual(v["ignored"], 4)

    def test_request_and_reply_handling(self):
        import tempfile
        sent = []

        class Messages:
            def create(self, **kw):
                sent.append(kw)
                if len(sent) == 2:
                    return types.SimpleNamespace(stop_reason="refusal", content=[])
                text = json.dumps({"scenes": [{"scene": 1, "setting": "", "drop": [], "keep": [], "add": []}]})
                return types.SimpleNamespace(stop_reason="end_turn", content=[
                    types.SimpleNamespace(type="thinking"), types.SimpleNamespace(type="text", text=text)])

        client = types.SimpleNamespace(beta=types.SimpleNamespace(messages=Messages()))
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "s.jpg"), "wb").close()
            out = ai.ask(tmp, [{"scene": i, "sheet": "s.jpg"} for i in range(1, 11)], client)
        self.assertEqual(len(sent), 2)                    # 10 scenes, 8 per request
        self.assertEqual(len(out["scenes"]), 1)           # the refused group is skipped, not fatal
        self.assertEqual(sum(b["type"] == "image" for b in sent[0]["messages"][0]["content"]), 8)

    def test_ai_can_rescue_and_drop(self):
        c = [{"id": "c1", **cues.event(1, 2, "rumble", 0.8, conf=0.2)}, {"id": "c2", **cues.event(5, 2, "wind", 0.8)}]
        self.assertEqual([e["effect"] for e in director.direct(c)], ["wind"])
        self.assertEqual([e["effect"] for e in director.direct(c, {"keep": ["c1"], "drop": ["c2"]})], ["rumble"])


class Files(unittest.TestCase):
    def test_round_trip_and_validation(self):
        import tempfile
        d = doc(cues.event(1, 2, "glow", 0.5, color="#FF0000", why="Ümlaut"))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.fx.json")
            cues.save(path, d)
            self.assertEqual(cues.load(path), d)
        for bad in ({"effect": "laser"}, {"dur": 0}, {"level": float("nan")}, {"color": "red"}):
            with self.assertRaises(ValueError):
                cues.event(**{"t": 1, "dur": 1, "effect": "glow", "level": 1, **bad})

    def test_room_profiles_load(self):
        for name in os.listdir(os.path.join(ROOT, "rooms")):
            with open(os.path.join(ROOT, "rooms", name), encoding="utf-8") as f:
                planner.plan(doc(cues.event(1, 2, "wind", 0.5)), json.load(f))


if __name__ == "__main__":
    unittest.main()
