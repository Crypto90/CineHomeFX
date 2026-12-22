"""One evening: follow the player and move the room, either for real or as a rehearsal that switches nothing."""
import collections
import subprocess
import sys
import threading
import time

from . import follow, library


class Session:
    def __init__(self, hub, source, docs, room, title=None, live=False, lead=0.1, tell=lambda text: None, hint=""):
        self.hub, self.source, self.docs, self.room, self.title, self.live = hub, source, docs, room, title, live
        self.lead, self.shift, self.tell, self.hint = lead, 0.0, tell, hint
        self.log, self.devices, self.report, self.error, self.trouble = collections.deque(maxlen=300), {}, None, "", ""
        self.unreachable, self.ending, self.thread, self.awake, self.count = set(), threading.Event(), None, None, 0
        self.switch = follow.Switcher(hub.send, tell=self.say) if live else None

    # ---- what the follower calls
    def say(self, text):
        self.note({"text": text.strip()})
        self.tell(text)

    def note(self, entry):
        self.count += 1
        self.log.append({"n": self.count, **entry})

    def can(self, device):
        try:
            return self.hub.can(device)
        except ValueError as e:
            if self.live:
                return False, str(e)
            self.unreachable.add(str(e))            # a rehearsal shows the plan even for devices not connected yet
            return True, ""

    def move(self, device, step, t):
        self.devices[device["id"]] = {"value": step["value"], "effect": step["effect"], "color": step.get("color"), "note": step["note"]} if step else None
        self.note({"t": t, "device": device["name"], "value": step["value"] if step else 0, "why": step["note"] if step else "", "back": self.live and bool(self.hub.before.get(device["id"]))})
        where = "      " if t is None else f"{int(t // 60)}:{t % 60:04.1f}"
        self.tell(f"  {where}  {device['name']}: " + (f"{round(step['value'] * 100)} %  ({step['note']})" if step else "off"))
        if self.switch:
            self.switch(device, step, t)

    def read(self):
        try:
            self.report, self.trouble = self.source.read(), ""
        except ConnectionError as e:
            self.trouble = str(e)
            raise
        return self.report

    # ---- running
    def run(self):
        for d in self.room["devices"]:
            if d.get("enabled", True):
                self.can({**d, "needs_watchdog": False})
        if self.unreachable:
            self.say("Not connected yet: " + "; ".join(sorted(self.unreachable)))
        if sys.platform == "darwin":                # the computer must not fall asleep in the middle of the film
            self.awake = subprocess.Popen(["caffeinate", "-i"])
        try:
            follow.run(self.read, self.move, self.docs, self.room, self.title, lambda: self.lead + self.shift, self.can,
                       self.hub.prepare if self.live else None, self.hub.follows_picture, self.say, self.ending.is_set, hint=self.hint)
        finally:
            if self.switch:
                self.switch.close()
            self.hub.close()
            if self.awake:
                self.awake.terminate()
                self.awake.wait()

    def start(self):
        def work():
            try:
                self.run()
            except Exception as e:                  # shown to the user instead of dying silently
                self.error = f"{e}" if isinstance(e, (ValueError, ConnectionError)) else f"{type(e).__name__}: {e}"
        self.thread = threading.Thread(target=work)
        self.thread.start()

    def stop(self):
        self.ending.set()
        if self.thread:
            self.thread.join(45)

    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def playing(self):
        """The effect file that belongs to what is running, or None."""
        if self.report is None:
            return None
        if self.title:
            return library.find(self.docs, self.title)[0]
        return library.find(self.docs, self.report.title, self.report.subtitle)[0]


def position(report):
    """Where the film is this very moment."""
    if report is None or report.position is None:
        return None
    return report.position + (time.monotonic() - report.at if report.playing else 0)
