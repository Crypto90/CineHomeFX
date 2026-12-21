"""What is an Android TV playing, and where exactly? Reads `dumpsys media_session`."""
import re

# One shell line, so that position and device clock belong together.
COMMAND = 'dumpsys media_session | grep -E "package=|active=|state=|metadata:"; cat /proc/uptime'
PLAYING, PAUSED = 3, 2
NAMES = {
    "com.netflix.ninja": "Netflix", "com.netflix.mediaclient": "Netflix", "com.disney.disneyplus": "Disney+",
    "com.amazon.amazonvideo.livingroom": "Prime Video", "com.google.android.youtube.tv": "YouTube",
    "com.plexapp.android": "Plex", "org.jellyfin.androidtv": "Jellyfin", "com.wbd.stream": "HBO Max",
}


def app_name(package):
    return NAMES.get(package) or ("SmartTube" if "smarttube" in package else package)


def parse(dump):
    """-> (sessions, uptime in seconds or None)"""
    sessions, current = [], None
    for line in dump.splitlines():
        line = line.strip()
        if m := re.match(r"package=(\S+)", line):
            current = {"app": m[1], "active": False, "state": 0, "position": 0, "updated": 0, "speed": 0.0, "title": "", "subtitle": ""}
            sessions.append(current)
        elif current is None:
            continue
        elif m := re.match(r"active=(\w+)", line):
            current["active"] = m[1] == "true"
        elif line.startswith("state=PlaybackState"):
            # older versions print state=3, newer ones state=PLAYING(3)
            if m := re.search(r"\{state=(?:\w+\()?(\d+)", line):
                current["state"] = int(m[1])
            for key in ("position", "updated", "speed"):
                if m := re.search(rf"[ ,]{key}=(-?[\d.]+)", line.replace("buffered position", "buffered")):
                    current[key] = float(m[1])
        elif m := re.match(r"metadata: ?size=\d+, description=(.*)", line):
            # "title, subtitle, description"; titles may contain commas themselves
            parts = re.sub(r", null$", "", m[1]).rsplit(", ", 1)
            parts = [p.strip(" ,") for p in parts if p.strip(" ,") not in ("", "null")]
            current["title"], current["subtitle"] = (parts + ["", ""])[:2]
    up = re.findall(r"^(\d+\.\d+) \d+\.\d+\s*$", dump, re.M)
    return sessions, float(up[-1]) if up else None


def pick(sessions, app=None):
    """The session that matters: playing before paused, in the order Android ranks them."""
    fitting = [s for s in sessions if s["active"] and app in (None, s["app"])]
    for wanted in (PLAYING, PAUSED):
        for s in fitting:
            if s["state"] == wanted:
                return s
    return None


class Clock:
    """Film position at any moment, exact between polls.

    Android reports "position P at device time U, speed S". With the device clock known,
    everything in between can be calculated; pausing and seeking produce a new report.
    Some apps stamp their reports sloppily (Plex: every third one is 0.8 s off), so the
    middle value of the last reports is used instead of the newest one.
    """
    REPORTS, SEEK = 7, 1.5

    def __init__(self):
        self.samples, self.session, self.reports, self.key, self.stamp = [], None, [], None, None

    def observe(self, sent, received, uptime, session):
        self.session = session
        if uptime is not None:
            # the faster the answer, the less uncertain the device clock
            self.samples = self.samples[-29:] + [(received - sent, uptime - (sent + received) / 2)]
        steady = session and session["state"] == PLAYING and session["position"] >= 0 and session["speed"] == 1
        key = (session["app"], session["title"]) if steady else None
        if not steady:
            self.reports = []
        else:
            offset = (session["position"] - session["updated"]) / 1000          # position minus device time
            if key != self.key or (self.reports and abs(offset - self._middle()) > self.SEEK):
                self.reports = []                                               # another film, or somebody skipped
            if not self.reports or session["updated"] != self.stamp:
                self.reports = (self.reports + [offset])[-self.REPORTS:]
            self.stamp = session["updated"]
        self.key = key

    def _middle(self):
        ordered = sorted(self.reports)
        return ordered[len(ordered) // 2] if len(ordered) % 2 else (ordered[len(ordered) // 2 - 1] + ordered[len(ordered) // 2]) / 2

    @property
    def uncertainty(self):
        return min(self.samples)[0] / 2 if self.samples else None

    @property
    def jitter(self):
        """How far off the position may be: exact apps 0.05 s, sloppy ones more until enough reports are in."""
        if len(self.reports) < 2 or max(self.reports) - min(self.reports) < 0.1:
            return 0.05
        return 0.2 if len(self.reports) >= 5 else 0.6

    def at(self, now):
        s = self.session
        if not s or s["state"] != PLAYING or s["position"] < 0 or s["speed"] <= 0 or not self.samples:
            return None                         # paused, live television or nothing at all
        device_now = now + min(self.samples)[1]
        if self.reports:
            return self._middle() + device_now
        return s["position"] / 1000 + (device_now - s["updated"] / 1000) * s["speed"]


def judge(observations):
    """Plain-language verdict per app from several (sent, received, dump) observations."""
    seen = {}
    for sent, received, dump in observations:
        sessions, uptime = parse(dump)
        for s in sessions:
            if s["active"] and s["state"] in (PLAYING, PAUSED):
                seen.setdefault(s["app"], []).append((s, uptime))
    out = []
    for app, found in seen.items():
        s, uptime = found[-1]
        clock = Clock()
        if uptime is not None:
            clock.observe(0, 0, uptime, s)
        here = clock.at(0) if s["state"] == PLAYING else s["position"] / 1000
        if s["position"] < 0 or (s["state"] == PLAYING and s["speed"] == 0):
            where = "no position (live channel?)"
        elif here is None:
            where = f"last report {s['position'] / 1000:.1f} s, device clock missing"
        else:
            where = f"position {int(here // 3600)}:{int(here % 3600 // 60):02d}:{here % 60:04.1f}"
            if s["position"] == 0:
                where += " (counted from 0, only right if playback started at the beginning)"
        title = f"title \"{s['title']}\"" + (f" / \"{s['subtitle']}\"" if s["subtitle"] else "") if s["title"] else "no title"
        out.append(f"{app_name(app)}: {'playing' if s['state'] == PLAYING else 'paused'}, {title}, {where}")
    return out
