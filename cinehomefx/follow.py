"""Follow a running player and switch the room. Players and devices are interchangeable:
see sources.py for where the position comes from and outputs.py for how devices are reached."""
import bisect
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import library, planner

POLL = 2.0              # seconds between questions to the player
LOST = 7.0              # without an answer for this long, everything goes off


class Switcher:
    """Sends in order per device. If Home Assistant is slow, outdated settings are skipped;
    switching off is repeated until it worked or something newer is due."""

    def __init__(self, send, tell=print, retries=5, pause=1.0):
        self.send, self.tell, self.retries, self.pause = send, tell, retries, pause
        self.slots, self.lock = {}, threading.Lock()

    def __call__(self, device, step, _t):
        with self.lock:
            slot = self.slots.get(device["id"])
            if slot:
                slot["next"] = (device, step)
                return
            slot = self.slots[device["id"]] = {"next": (device, step)}
            slot["thread"] = threading.Thread(target=self._work, args=(device["id"], slot))
            slot["thread"].start()

    def _work(self, key, slot):
        tries = 0
        while True:
            with self.lock:
                job, slot["next"] = slot["next"], None
                if job is None:
                    del self.slots[key]
                    return
            device, step = job
            try:
                self.send(device, step)
                tries = 0
            except ConnectionError as e:
                self.tell(f"  {device['name']}: {e}")
                tries += 1
                if step is None and tries <= self.retries:
                    time.sleep(self.pause)
                    with self.lock:
                        slot["next"] = slot["next"] or job

    def close(self):
        for thread in [s["thread"] for s in list(self.slots.values()) if "thread" in s]:
            thread.join(30)


PRECISE = 0.25             # flashes and impacts need the position at least this exact


class Room:
    """Keeps every device in the state the film wants right now, and only sends changes."""

    def __init__(self, doc, room, send, can=lambda device: (True, ""), prepare=None, follows_picture=None):
        self.send, self.can, self.prepare, self.follows_picture = send, can, prepare, follows_picture
        self.state, self.skipped, self.left_alone, self.devices, self.all = {}, [], [], [], []
        planned = {d["id"]: d["steps"] for d in planner.plan(doc, room)["devices"]}
        for d in room["devices"]:
            if d["id"] in planned and planned[d["id"]] and not d.get("live_audio"):
                self.all.append((planner.settings(d), planned[d["id"]], [s["from"] for s in planned[d["id"]]]))
        self.refresh()

    def refresh(self):
        """Decide which devices are ours right now. Called at the start and whenever playback resumes,
        because somebody may have switched the television sync on or off in between."""
        before = {dev["id"] for dev, _, _ in self.devices}
        self.devices, self.skipped, self.left_alone = [], [], []
        for dev, steps, starts in self.all:
            usable, why = self.can(dev)
            if not usable:
                self.skipped.append(f"{dev['name']} ({why})")
            elif self.follows_picture and self.follows_picture(dev):
                self.left_alone.append(dev["name"])
                if self.state.get(dev["id"]) is not None:           # it was ours a moment ago: let go
                    self.state[dev["id"]] = None
                    self.send(dev, None, None)
            else:
                if self.prepare and dev["id"] not in before:
                    self.prepare(dev)
                self.devices.append((dev, steps, starts))

    def at(self, t, precise=True):
        for dev, steps, starts in self.devices:
            i = bisect.bisect_right(starts, t) - 1 if t is not None else -1
            step = steps[i] if i >= 0 and t < steps[i]["to"] else None
            if step and not precise and step["effect"] in ("flash", "hit"):
                step = None                 # a flash at the wrong moment is worse than none
            want = step and (step["value"], step.get("color"))
            if want != self.state.get(dev["id"]):
                self.state[dev["id"]] = want
                self.send(dev, step, t)


def run(read, send, docs, profile, title=None, trim=0.0, can=lambda device: (True, ""), prepare=None, follows_picture=None, tell=print, stop=lambda: False, now=time.monotonic, sleep=time.sleep, hint=" Give it with --title."):
    """read() -> sources.Report or None. send(device, step, film_time). trim > 0 switches earlier;
    a function instead of a number can change it while the film runs. hint: how to name the film by hand."""
    early = trim if callable(trim) else lambda: trim
    chosen = None
    if title:
        chosen, maybe = library.find(docs, title)
        if not chosen:
            raise ValueError(f"\"{title}\" is not in the database." + (f" Similar: {', '.join(d['title'] for d in maybe)}" if maybe else ""))
    report, room, playing, said, pending, answered, asked, coarse, was_playing, told = None, None, None, None, None, now(), -1e9, None, False, None
    pool = ThreadPoolExecutor(1)

    def say(text):
        nonlocal said
        if text != said:
            said = text
            tell(text)

    try:
        while not stop():
            t = now()
            if pending is None and t - asked >= POLL:
                asked = t
                pending = pool.submit(read)
            if pending is not None and pending.done():
                try:
                    report = pending.result()
                    answered = t
                    doc, maybe = chosen, []
                    if report and not chosen:
                        doc, maybe = library.find(docs, report.title, report.subtitle)
                    if not report:
                        doc = None
                    if doc is not playing:
                        if room:
                            room.at(None)
                        playing, room, coarse = doc, Room(doc, profile, send, can, prepare, follows_picture) if doc else None, None
                        was_playing, told = False, None
                    if room and report and report.playing and not was_playing and playing is doc and told is not None:
                        room.refresh()          # resumed after a pause: the sync may have been switched meanwhile
                    was_playing = bool(report and report.playing)
                    if room and (room.skipped, room.left_alone) != told:
                        told = (list(room.skipped), list(room.left_alone))
                        if room.skipped:
                            tell("Staying off: " + ", ".join(room.skipped))
                        if room.left_alone:
                            tell("Following the TV picture, left alone: " + ", ".join(room.left_alone))
                    if room and report and (report.jitter > PRECISE) != coarse:
                        coarse = report.jitter > PRECISE
                        if coarse:
                            tell(f"{report.app} only reports a coarse position right now. Flashes and impacts stay off until that changes.")
                    if not report:
                        say("Nothing is playing.")
                    elif doc:
                        say(f"{report.app}: {doc['title']}" + (", playing" if report.playing else ", paused"))
                    elif maybe:
                        say(f"{report.app} reports \"{report.title}\". Is it {' or '.join(d['title'] for d in maybe)}?{hint}")
                    elif report.title:
                        say(f"{report.app}: \"{report.title}\" is not in the database yet.")
                    else:
                        say(f"{report.app} does not reveal the title.{hint}")
                except ConnectionError as e:
                    say(str(e))
                pending = None
            if room:
                live = report and report.playing and report.position is not None and t - answered < LOST
                room.at(library.film_time(playing, report.source, report.position + (t - report.at)) + early() if live else None, report.jitter <= PRECISE if live else True)
            sleep(0.02)
    finally:
        if room:
            room.at(None)
        pool.shutdown(wait=False)
