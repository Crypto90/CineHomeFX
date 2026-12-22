"""Everything the program can do, without knowing how it looks. server.py passes the clicks on to the do_... methods."""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata

from . import analysis, collection, cues, discover, library, outputs, planner, providers, sources
from .session import Session, position

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))      # where the examples and the demo are
EXAMPLES = ("starter", "full-setup")
ROOM = re.compile(r"^[a-z0-9-]{1,40}$")
EMPTY_ROOM = {"name": "My cinema", "size": {"w": 4.5, "d": 5.0}, "seats": [{"x": 1.85, "y": 3.4}, {"x": 2.65, "y": 3.4}],
              "limits": {"flash": True, "max_flashes_per_s": 3, "mist_seconds": 300}, "devices": []}


def slug(text, taken=()):
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.lower().replace(a, b)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:34].strip("-") or "unnamed"
    name, n = base, 2
    while name in taken:
        name, n = f"{base}-{n}", n + 1
    return name


def read(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write(path, data):
    """Complete or not at all: a crash in the middle must not cost the settings."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(path + ".part", path)


def fitting(kind):
    """Which kinds of Home Assistant entities make sense for a device type."""
    can = set(planner.CATALOG[kind]["provides"])
    if can & {"flash", "glow", "dark"}:
        return ["light", "switch"]
    if can & {"mist", "cool", "scent"}:
        return ["humidifier", "fan", "switch", "climate"]
    if can & {"wind", "clear"}:
        return ["fan", "switch"]
    return ["switch", "light", "fan"]


def ready_copy(film, folder):
    """The file a browser can play: the film itself or a copy made earlier. None if there is neither."""
    for copy in (analysis.stem(film) + ".preview.mp4", os.path.join(folder, "preview.mp4")):
        if os.path.exists(copy) and os.path.getmtime(copy) >= os.path.getmtime(film):
            return copy
    codecs = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "csv=p=0", film],
                            capture_output=True, text=True).stdout.split()
    heard = {c.split(",")[0] for c in codecs if c.endswith(",audio")}
    return film if film.lower().endswith((".mp4", ".m4v")) and "h264,video" in codecs and heard <= {"aac", "mp3"} else None


def make_copy(film, folder, progress):
    """Browsers play neither MKV nor AC3: make a small copy once and reuse it."""
    os.makedirs(folder, exist_ok=True)
    out, length = os.path.join(folder, "preview.mp4"), analysis.signals.probe(film)["duration"]
    work = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-nostdin", "-progress", "-", "-i", film, "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=854:-2",
                             "-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", "-b:a", "128k",
                             "-movflags", "+faststart", "-f", "mp4", out + ".part"], stdout=subprocess.PIPE, text=True)
    try:
        for line in work.stdout:
            if line.startswith("out_time_us=") and line[12:].strip().isdigit():
                progress("Making a small copy for the preview", int(line[12:]) / 1e6, length)
    except BaseException:
        work.kill()
        raise
    finally:
        work.stdout.close()
        code = work.wait()
    if code:
        raise RuntimeError("ffmpeg could not make the preview copy")
    os.replace(out + ".part", out)


class Cancelled(Exception):
    pass


class Job:
    """Something that takes a while: one after the other, with progress, and it can be stopped."""

    def __init__(self, number, film, label, work, writes=False):
        self.id, self.film, self.label, self.work, self.writes = number, film, label, work, writes
        self.state, self.step, self.done, self.total, self.notes, self.cancel, self.began = "waiting", "", 0.0, 1.0, [], False, None
        self.first = 0.0

    def progress(self, step, done, total):
        if self.cancel:
            raise Cancelled
        if step != self.step:
            self.step, self.began, self.first = step, time.monotonic(), done
        self.done, self.total = done, total

    def left(self):
        """Seconds to go in this step, from the pace so far."""
        if self.state != "running" or not self.began or self.done <= self.first or time.monotonic() - self.began < 5:
            return None
        return round((time.monotonic() - self.began) / (self.done - self.first) * max(0, self.total - self.done))

    def shown(self):
        return {"id": self.id, "film": self.film, "label": self.label, "writes": self.writes, "state": self.state, "step": self.step,
                "share": min(1.0, self.done / self.total) if self.total else 0.0, "left": self.left(), "notes": self.notes[-5:]}


class Program:
    def __init__(self, home, tell=print):
        self.home, self.tell = os.path.abspath(home), tell
        os.makedirs(self.home, exist_ok=True)
        os.chdir(self.home)                                 # secret files in the setup are named relative to it
        sys.path.insert(0, os.path.join(self.home, "packages"))
        for folder in ("rooms", "library"):
            os.makedirs(folder, exist_ok=True)
        self.lock, self.jobs, self.line, self.extra, self.opened = threading.RLock(), [], queue.Queue(), {}, ""
        self.session, self.idle, self.found, self.trying = None, (0.0, None), None, threading.Lock()
        self.asking, self.shelf, self.offered = threading.Lock(), {}, (0.0, [])
        threading.Thread(target=self._worker, daemon=True).start()

    # ---- settings
    def setup(self):
        return read("setup.json", {})

    def save_setup(self, change):
        with self.lock:
            setup = self.setup()
            change(setup)
            write("setup.json", setup)
            self.idle = (0.0, None)

    def keep_secret(self, name, value):
        """Secrets go into files of their own that only the owner can read, never into the setup."""
        os.makedirs("secrets", mode=0o700, exist_ok=True)
        path = os.path.join("secrets", name)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(value.strip())
        os.chmod(path, 0o600)
        return path

    def entry(self, old, fields, secret, name):
        """New settings; an empty secret field means: keep the one that is there."""
        out = {k: str(v).strip() for k, v in fields.items() if v not in (None, "")}
        if out.get("url") and not out["url"].startswith(("http://", "https://")):
            out["url"] = "http://" + out["url"]
        if secret:
            out["secret_file"] = self.keep_secret(name, secret)
        else:
            out.update({k: old[k] for k in ("secret_file", "secret_env") if k in old})
        return out

    @staticmethod
    def without_secret(entry):
        return {**{k: v for k, v in entry.items() if k not in ("secret_file", "secret_env")}, "has_secret": bool(entry.get("secret_file") or entry.get("secret_env"))}

    def hub(self):
        return outputs.Hub(self.setup())

    # ---- what the interface shows
    def rooms(self):
        out = {}
        for name in sorted(os.listdir("rooms")):
            if name.endswith(".json") and ROOM.match(name[:-5]) and name[:-5] not in EXAMPLES:
                try:
                    out[name[:-5]] = planner.validate(read(os.path.join("rooms", name)))
                except ValueError as e:
                    self.tell(f"rooms/{name}: {e}")
        return out

    def films(self):
        paths, out = {k: os.path.join(self.home, v) for k, v in read("films.json", {}).items()}, []
        for name in sorted(os.listdir("library")):
            if name.endswith(".fx.json"):
                out.append((name[:-8], os.path.join("library", name), paths.get(name[:-8], ""), False))
        demo = os.path.join(ROOT, "demo")
        if os.path.exists(os.path.join(demo, "demo.fx.json")):
            out.append(("demo", os.path.join(demo, "demo.fx.json"), os.path.join(demo, "demo.mp4"), True))
        return {name: {"fx": fx, "path": path, "example": example} for name, fx, path, example in [*out, *((k, *v) for k, v in self.extra.items())]}

    def film(self, name):
        film = self.films().get(name)
        if not film:
            raise ValueError("This film is not in the library")
        return film

    def folder(self, name, path):
        """Where measurements and stills go: next to the film if there are some already, otherwise into our own folder."""
        beside = analysis.stem(path) + ".scenes" if path else ""
        ours = path.startswith(os.path.join(ROOT, "demo") + os.sep) and name != "demo"      # a copy of the example works in a folder of its own
        return beside if beside and not ours and os.path.isdir(beside) else os.path.join("work", name)

    @staticmethod
    def before(film):
        """The version before the last big change: a new analysis, a shared file."""
        return os.path.join("work", film, "before.fx.json")

    def cards(self):
        out = []
        for name, f in self.films().items():
            try:
                doc = cues.load(f["fx"])
            except (ValueError, KeyError, TypeError) as e:
                self.tell(f"{f['fx']}: {e}")
                continue
            folder = self.folder(name, f["path"])
            out.append({"id": name, "title": doc["title"], "aka": doc.get("aka", []), "series": doc.get("series", ""), "duration": doc["duration"],
                        "effects": len(doc["events"]), "directed": bool(doc.get("scenes")), "example": f["example"], "path": f["path"],
                        "edited": bool(doc.get("edited")), "before": os.path.exists(self.before(name)),
                        "there": bool(f["path"]) and os.path.exists(f["path"]), "scenes": len((read(os.path.join(folder, "measured.json")) or {}).get("scenes", [])),
                        "answer": os.path.exists(os.path.join(folder, "answer.json")), "stopped": os.path.exists(os.path.join(folder, "answer.part.json"))})
        return sorted(out, key=lambda c: (c["example"], c["title"].casefold()))

    def state(self):
        setup = self.setup()
        ai = setup.get("ai", {})
        return {
            "effects": cues.EFFECTS, "catalog": planner.CATALOG, "films": self.cards(), "rooms": self.rooms(),
            "examples": {n: read(os.path.join(ROOT, "rooms", n + ".json")) for n in EXAMPLES if os.path.exists(os.path.join(ROOT, "rooms", n + ".json"))},
            "drivers": {k: {"label": d["label"], "target": d["target"], "needs_connection": bool(d.get("needs_connection")), "connect": d.get("connect"),
                            "guarded": "on_guarded" in d} for k, d in outputs.DRIVERS.items()},
            "connections": {n: self.without_secret(c) for n, c in setup.get("connections", {}).items() if c.get("type") in outputs.DRIVERS},
            "players": sources.PLAYERS, "player": self.without_secret(setup["player"]) if setup.get("player", {}).get("type") else None,
            "services": {k: {x: p.get(x) for x in ("label", "local", "key", "key_optional", "ask_url", "url", "model", "per_request", "note")} for k, p in providers.PROVIDERS.items()},
            "ai": {"use": ai.get("use", ""), "services": {n: self.without_secret(s) for n, s in ai.get("services", {}).items()}},
            "claude_ready": self.claude_ready(), "tools": {t: bool(shutil.which(t)) for t in ("ffmpeg", "ffprobe", "adb")},
            "shared_first": setup.get("shared_first", True), "home": self.home, "found": self.found, "last_room": setup.get("room", ""), "opened": self.opened}

    @staticmethod
    def claude_ready():
        import importlib.util
        importlib.invalidate_caches()
        return importlib.util.find_spec("anthropic") is not None

    def document(self, name):
        return cues.load(self.film(name)["fx"])

    def media(self, name):
        f = self.film(name)
        if not f["path"] or not os.path.exists(f["path"]):
            raise ValueError("The film file is not there")
        return f["path"]

    def playable(self, name):
        path = self.media(name)
        return ready_copy(path, self.folder(name, path))

    def library(self):
        """{id: effect file}, read again only when a file has changed."""
        known, self.shelf = self.shelf, {}
        for name in sorted(os.listdir("library")):
            if name.endswith(".fx.json"):
                path = os.path.join("library", name)
                changed = os.path.getmtime(path)
                try:
                    self.shelf[name[:-8]] = known[name[:-8]] if known.get(name[:-8], (0,))[0] == changed else (changed, cues.load(path))
                except (ValueError, KeyError, TypeError) as e:
                    self.tell(f"{path}: {e}")
        return {name: doc for name, (_, doc) in self.shelf.items()}

    # ---- jobs
    def _worker(self):
        while True:
            job = self.line.get()
            if job.cancel:
                job.state = "stopped"
                continue
            job.state = "running"
            try:
                job.work(job)
                job.state = "done"
            except Cancelled:
                job.state = "stopped"
            except Exception as e:                          # a failed film must not stop the ones behind it
                job.state = "failed"
                job.notes.append(str(e) if isinstance(e, (ValueError, ConnectionError, RuntimeError)) else f"{type(e).__name__}: {e}")

    def busy(self, film):
        return any(j.film == film and j.writes and j.state in ("waiting", "running") for j in self.jobs)

    def job(self, film, label, work, writes=False):
        with self.lock:
            if any(j.film == film and j.label == label and j.state in ("waiting", "running") for j in self.jobs):
                raise ValueError("This is already running")
            job = Job(len(self.jobs) + 1, film, label, work, writes)
            self.jobs.append(job)
        self.line.put(job)
        return {"job": job.id}

    def do_jobs(self):
        return [j.shown() for j in self.jobs[-30:]]

    def do_cancel(self, job):
        for j in self.jobs:
            if j.id == job:
                j.cancel = True
        return {}

    # ---- films
    def need_ffmpeg(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise ValueError("The program ffmpeg is missing; it is needed to read films")

    def do_add_film(self, path):
        """A film gets measured; a finished effect file goes straight into the library."""
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isfile(path):
            raise ValueError(f"There is no file {path}")
        taken = set(self.films())
        if path.endswith(".json"):
            doc = cues.clean(read(path))
            doc.pop("edited", None)
            name = slug(doc["title"], taken)
            cues.save(os.path.join("library", name + ".fx.json"), doc)
            return {"film": name}
        self.need_ffmpeg()
        self.not_twice(path)
        title = analysis.nice_title(path)
        waiting = self.waiting(title)
        name = waiting or slug(title, taken | {j.film for j in self.jobs if j.state in ("waiting", "running")})
        folder = self.folder(name, path)

        def work(job):
            data = analysis.measure(path, folder, job.progress)
            job.progress("Writing the effect file", 0, 1)
            if not waiting:                                 # an effect file that came without a film stays as it is
                analysis.write(os.path.join("library", name + ".fx.json"), title, data)
            self.link(name, path)
            job.notes.append(analysis.summary(self.document(name)))
        return self.job(name, f"Measure {title}", work)

    def not_twice(self, path):
        same = next((n for n, f in self.films().items() if f["path"] and os.path.abspath(f["path"]) == path and not f["example"]), None)
        if same:
            raise ValueError(f"\"{self.document(same)['title']}\" is already in the library")

    def waiting(self, title):
        """An effect file with this title that came without its film."""
        return next((c["id"] for c in self.cards() if c["title"].casefold() == title.casefold() and not c["path"]), None)

    def do_link_film(self, film, path):
        """Give an effect file that came without a film its film file, or tell where a moved file is now."""
        self.own(film)
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isfile(path):
            raise ValueError(f"There is no file {path}")
        self.link(film, path)
        return {"note": self.other_cut(path, self.document(film)["duration"])}

    @staticmethod
    def other_cut(path, wanted):
        length = analysis.signals.probe(path)["duration"]
        return f"The film is {abs(length - wanted):.0f} s {'longer' if length > wanted else 'shorter'} than the effect file expects. It may be another cut" if abs(length - wanted) > collection.SAME_CUT else ""

    def link(self, name, path):
        with self.lock:
            films = read("films.json", {})
            inside = os.path.relpath(path, self.home) if os.path.commonprefix([path, self.home + os.sep]) == self.home + os.sep else path
            films[name] = inside                            # so the folder can move together with its films
            write("films.json", films)

    def own(self, name):
        film = self.film(name)
        if film["example"] or name in self.extra:
            raise ValueError("The example cannot be changed")
        return film

    def do_edit_film(self, film, title, aka, series):
        if not title.strip():
            raise ValueError("The film needs a title")
        with self.lock:
            doc = cues.load(self.own(film)["fx"])
            doc["title"] = title.strip()
            for key, value in (("aka", [a.strip() for a in aka if a.strip()]), ("series", series.strip())):
                doc.pop(key, None)
                if value:
                    doc[key] = value
            head = {k: doc[k] for k in ("format", "title", "aka", "series") if k in doc}
            cues.save(os.path.join("library", film + ".fx.json"), {**head, **doc})
        return {}

    def do_save_effects(self, film, events):
        """What was changed by hand in the timeline. Examples stay as they are: the first change makes a copy in the library."""
        with self.lock:
            f = self.film(film)
            if self.busy(film):
                raise ValueError("This film is being analysed right now. Change its effects when that is done")
            doc = cues.load(f["fx"])
            doc.update(events=cues.checked(events, doc["duration"]), edited=True)
            if not f["example"] and film not in self.extra:
                cues.save(f["fx"], doc)
                return {"film": film, "copy": False}
            name = slug(doc["title"], set(self.films()) | {"demo"})
            cues.save(os.path.join("library", name + ".fx.json"), doc)
            if f["path"]:
                self.link(name, os.path.abspath(f["path"]))
            return {"film": name, "copy": True}

    def do_swap_version(self, film):
        """Back to the version before the last analysis, and with the next click forward again."""
        with self.lock:
            f, before = self.own(film), self.before(film)
            if self.busy(film):
                raise ValueError("This film is being analysed right now")
            if not os.path.exists(before):
                raise ValueError("There is no version before this one")
            now, old = cues.load(f["fx"]), cues.load(before)
            for k in ("title", "aka", "series", "timing"):          # names and timing belong to the film, not to the version
                old.pop(k, None)
                if k in now:
                    old[k] = now[k]
            cues.save(before, now)
            cues.save(f["fx"], old)
        return {}

    # ---- sharing
    def shelf_address(self):
        return os.environ.get("CINEHOMEFX_SHARED") or self.setup().get("shared") or collection.ADDRESS

    def offers(self):
        """The list of the shared collection, asked for again after five minutes."""
        asked, entries = self.offered
        if not asked or time.monotonic() - asked > 300:
            entries = collection.listing(self.shelf_address())
            self.offered = (time.monotonic(), entries)
        return entries

    def do_shared(self):
        """Everything in the shared collection, and what of it is in the library already."""
        mine = list(self.library().values())
        return [{**e, "mine": any(collection.same_film([e], d) for d in mine)} for e in self.offers()]

    def do_shared_first(self, on):
        self.save_setup(lambda s: s.update(shared_first=bool(on)))
        return {}

    def do_shared_for(self, path="", film=""):
        """Has somebody shared effects for this film already? For a new film file or for one in the library."""
        if film:
            doc = cues.load(self.own(film)["fx"])
            found = {e["file"]: e for n in [doc["title"], *doc.get("aka", [])] for e in collection.matching(self.offers(), f"{doc.get('series', '')} {n}".strip(), doc["duration"])}
            return {"title": doc["title"], "matches": sorted(found.values(), key=lambda e: abs(e["differs"]))[:5], "trouble": ""}
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isfile(path):
            raise ValueError(f"There is no file {path}")
        title = analysis.nice_title(path)
        out = {"title": title, "matches": [], "trouble": ""}
        if path.endswith(".json") or not self.setup().get("shared_first", True):
            return out
        self.need_ffmpeg()
        self.not_twice(path)
        if not self.waiting(title):
            try:
                out["matches"] = collection.matching(self.offers(), title, analysis.signals.probe(path)["duration"])
            except ConnectionError as e:                    # without the internet the film is simply measured
                out["trouble"] = str(e)
        return out

    def do_take_shared(self, file, path="", film=""):
        """Put a shared effect file into the library: for a new film file, for a film that is there, or without a film yet."""
        doc = collection.fetch(file, self.shelf_address())
        if film:
            with self.lock:
                f = self.own(film)
                if self.busy(film):
                    raise ValueError("This film is being analysed right now")
                old = cues.load(f["fx"])
                os.makedirs(os.path.dirname(self.before(film)), exist_ok=True)
                cues.save(self.before(film), old)
                aka = {library.plain(n): n for n in [*doc.get("aka", []), doc["title"], *old.get("aka", [])]}
                aka.pop(library.plain(old["title"]), None)
                doc.update(title=old["title"], aka=list(aka.values()), timing={**doc.get("timing", {}), **old.get("timing", {})})
                if old.get("series"):
                    doc["series"] = old["series"]
                cues.save(f["fx"], {k: v for k, v in doc.items() if v})
            return {"film": film, "note": self.other_cut(f["path"], doc["duration"]) if f["path"] and os.path.exists(f["path"]) else ""}
        path = os.path.abspath(os.path.expanduser(path)) if path else ""
        note = ""
        if path:
            self.not_twice(path)
            note = self.other_cut(path, doc["duration"])
        with self.lock:
            name = slug(doc["title"], set(self.films()))
            cues.save(os.path.join("library", name + ".fx.json"), doc)
            if path:
                self.link(name, path)
        return {"film": name, "note": note}

    def do_share(self, film):
        """What becomes public, and where to propose it. Nothing is sent from here: the person does that on GitHub."""
        doc = cues.clean(cues.load(self.own(film)["fx"]))
        if not doc["events"]:
            raise ValueError("There are no effects to share yet")
        there, trouble, same = None, "", False
        try:
            entries = self.offers()
            there = collection.same_film(entries, doc)
            same = bool(there) and there["effects"] == len(doc["events"]) and collection.fetch(there["file"], self.shelf_address())["events"] == doc["events"]
        except (ConnectionError, ValueError) as e:
            entries, trouble = [], str(e)
        name = there["file"] if there else slug(f"{doc.get('series', '')} {doc['title']}", {e["file"][:-8] for e in entries}) + ".fx.json"
        return {"file": name, "text": cues.text(doc), "there": bool(there), "same": same, "trouble": trouble, "effects": len(doc["events"]), "timing": bool(doc.get("timing")),
                "address": collection.PROJECT + (f"edit/main/shared/{name}" if there else f"new/main/shared?filename={name}")}

    def do_forget_film(self, film):
        """Takes the effect file and our own working files away; the film itself is never touched."""
        self.own(film)
        os.remove(os.path.join("library", film + ".fx.json"))
        shutil.rmtree(os.path.join("work", film), ignore_errors=True)
        with self.lock:
            write("films.json", {k: v for k, v in read("films.json", {}).items() if k != film})
        return {}

    def do_direct(self, film, how):
        """how: ai = ask the chosen service, stills = prepare everything for any other AI, answer = use answer.json, measure = start over without AI"""
        f = self.own(film)
        path, folder, out, title = f["path"], self.folder(film, f["path"]), f["fx"], self.document(film)["title"]
        if not path or not os.path.exists(path):
            raise ValueError("The film file is needed for this")
        self.need_ffmpeg()
        provider = providers.from_setup(self.setup()) if how == "ai" else None
        if provider and not provider.model:
            raise ValueError("Choose a model in the setup first")
        if provider and provider.info["api"] == "anthropic" and not self.claude_ready():
            raise ValueError("Claude needs Anthropic's library. Install it in the setup first")

        def work(job):
            data = analysis.measure(path, folder, job.progress)
            if how in ("ai", "stills"):
                described = analysis.stills(path, folder, data, job.progress)
            if how == "stills":
                job.notes.append(f"{len(described)} pictures and request.json are in {os.path.abspath(folder)}")
                return
            if provider:
                analysis.ask(folder, described, provider, job.progress, job.notes.append)
                job.notes.append(f"{provider.model}: {provider.used[0]:,} tokens read, {provider.used[1]:,} written")
            judged = analysis.read_answer(folder, data, job.notes.append) if how in ("ai", "answer") else None
            job.notes.append(analysis.summary(analysis.write(out, title, data, judged, self.before(film))))
        return self.job(film, {"ai": "AI direction", "stills": "Stills", "answer": "Use the answer", "measure": "Measure again"}[how] + f" for {title}", work, writes=how != "stills")

    def do_preview(self, film):
        """Ready to play, or a job that makes a copy the window can play."""
        path = self.media(film)
        self.need_ffmpeg()
        folder = self.folder(film, path)
        if ready_copy(path, folder):
            return {"ready": True}
        return self.job(film, f"Preview of {self.document(film)['title']}", lambda job: make_copy(path, folder, job.progress))

    # ---- rooms
    def do_save_room(self, room, data):
        if not ROOM.match(room) or room in EXAMPLES:
            raise ValueError("This name cannot be used for a room")
        write(os.path.join("rooms", room + ".json"), planner.validate(data))
        return {}

    def do_new_room(self, data=None, name=""):
        data = planner.validate({**(data or EMPTY_ROOM), **({"name": name} if name else {})})
        room = slug(data.get("name") or "room", {n[:-5] for n in os.listdir("rooms")} | set(EXAMPLES))
        write(os.path.join("rooms", room + ".json"), data)
        return {"room": room}

    def do_delete_room(self, room):
        if room not in self.rooms():
            raise ValueError("There is no such room")
        os.remove(os.path.join("rooms", room + ".json"))
        return {}

    def do_plan(self, film, room):
        return planner.plan(self.document(film), planner.validate(room))

    def do_advice(self, film, room):
        return planner.advice(self.document(film), planner.validate(room))

    # ---- setup
    def do_save_player(self, type, fields, secret=""):
        if type and type not in sources.PLAYERS:
            raise ValueError("Unknown player")

        def change(setup):
            old = setup.get("player", {})
            setup["player"] = {"type": type, **self.entry(old if old.get("type") == type else {}, fields, secret, "player")} if type else {}
        self.save_setup(change)
        return {}

    def do_save_connection(self, type, fields, secret="", name=""):
        if not outputs.DRIVERS.get(type, {}).get("needs_connection"):
            raise ValueError("Unknown connection")

        def change(setup):
            all_ = setup.setdefault("connections", {})
            all_[key] = {"type": type, **self.entry(all_.get(key, {}), fields, secret, "connection-" + key)}
        there = self.setup().get("connections", {})
        key = name or ({"homeassistant": "ha"}.get(type, type) if {"homeassistant": "ha"}.get(type, type) not in there else slug(type, set(there)))
        self.save_setup(change)
        return {"name": key}

    def do_forget_connection(self, name):
        def change(setup):
            gone = setup.get("connections", {}).pop(name, {})
            path = gone.get("secret_file", "")
            if path.startswith("secrets" + os.sep) and os.path.exists(path):
                os.remove(path)
        self.save_setup(change)
        return {}

    def do_save_ai(self, use, model="", url="", secret=""):
        if use and use not in providers.PROVIDERS:
            raise ValueError("Unknown AI service")

        def change(setup):
            ai = setup.setdefault("ai", {})
            ai["use"] = use
            if use:
                all_ = ai.setdefault("services", {})
                all_[use] = self.entry(all_.get(use, {}), {"model": model, "url": url if url != providers.PROVIDERS[use].get("url") else ""}, secret, "ai-" + use)
        self.save_setup(change)
        return {}

    def do_models(self):
        return {"models": providers.from_setup(self.setup()).models()}

    def do_install_claude(self):
        def work(job):
            job.progress("Installing Anthropic's library", 0, 1)
            out = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--target", os.path.join(self.home, "packages"), "anthropic"],
                                 capture_output=True, text=True)
            if out.returncode:
                raise RuntimeError("Installing did not work: " + (out.stderr.strip().splitlines() or ["no reason given"])[-1])
        return self.job("", "Install Anthropic's library", work)

    def do_check(self, what, name=""):
        """Ask a player, connection or AI service whether it answers. Changes nothing there."""
        setup = self.setup()
        if what == "player":
            report = self.ask_player()
            if report is None:
                return {"text": "The player answers. Nothing is playing right now."}
            where = f" at {int(report.position // 3600)}:{int(report.position % 3600 // 60):02d}:{int(report.position % 60):02d}" if report.position is not None else ""
            return {"text": f"{report.app} is {'playing' if report.playing else 'paused'}{where}" + (f": {report.title}" if report.title else ". It does not reveal the title")}
        if what == "ai":
            return self.check_ai(providers.from_setup(setup))
        c = setup.get("connections", {}).get(name)
        if not c:
            raise ValueError("There is no such connection")
        secret = outputs.secret_of(c, name)
        url, bearer = str(c.get("url", "")).rstrip("/"), {"Authorization": f"Bearer {secret}"}
        if c["type"] == "homeassistant":
            info = json.loads(outputs.request("GET", url + "/api/config", headers=bearer))
            return {"text": f"Home Assistant {info.get('version', '')} answers"}
        if c["type"] == "hue":
            lamps = len(self.hue_lamps(url, secret))
            return {"text": f"The bridge answers and knows {lamps} lamp{'s' if lamps != 1 else ''}"}
        if c["type"] == "hyperion":
            info = json.loads(outputs.request("POST", url + "/json-rpc", {"command": "serverinfo", "tan": 1}))
            names = [i.get("friendly_name", "?") for i in info.get("info", {}).get("instance", [])]
            return {"text": "Hyperion answers" + (f": {', '.join(names)}" if names else "")}
        if c["type"] == "openhab":
            outputs.request("GET", url + "/rest/", headers={"Accept": "application/json"})
            return {"text": "openHAB answers"}
        broker = outputs.Publisher(c.get("host"), c.get("port") or 1883, c.get("user"), secret or None, client_id="cinehomefx-check")
        try:
            broker._connect()
        except OSError as e:
            raise ConnectionError(str(e) if isinstance(e, ConnectionError) else f"{c.get('host')} cannot be reached: {e}") from None
        finally:
            broker.close()
        return {"text": "The MQTT broker accepts the login"}

    def check_ai(self, provider):
        """One scene of the demo film through exactly the way a real film takes."""
        folder = os.path.join(ROOT, "demo", "demo.scenes")
        scene = read(os.path.join(folder, "request.json"))["scenes"][3]
        began, said = time.monotonic(), []
        answer = analysis.ai.ask(folder, [scene], provider, tell=said.append)
        if not answer["scenes"]:
            raise ValueError(said[0] if said else "No usable answer")
        return {"text": f"Works. It sees: {answer['scenes'][0].get('setting') or 'nothing to say'}", "seconds": round(time.monotonic() - began, 1)}

    def do_pair_hue(self, url):
        """The bridge hands out a key for 30 s after somebody has pressed its button."""
        answer = json.loads(outputs.request("POST", url.rstrip("/") + "/api", {"devicetype": "cinehomefx#program", "generateclientkey": True}, insecure=True))
        first = answer[0] if isinstance(answer, list) and answer else {}
        if "success" not in first:
            raise ValueError("Press the round button on the bridge first, then try again within 30 seconds"
                             if first.get("error", {}).get("type") == 101 else f"The bridge says: {first.get('error', {}).get('description', 'nothing useful')}")
        there = next((n for n, c in self.setup().get("connections", {}).items() if c.get("type") == "hue" and c.get("url", "").rstrip("/") == url.rstrip("/")), "")
        return self.do_save_connection("hue", {"url": url}, first["success"]["username"], there)

    @staticmethod
    def hue_lamps(url, key):
        data = json.loads(outputs.request("GET", url + "/clip/v2/resource/light", headers={"hue-application-key": key}, insecure=True))
        return [{"value": d["id"], "label": d.get("metadata", {}).get("name", d["id"])} for d in data.get("data", [])]

    def do_discover(self):
        self.found = discover.everything()
        return self.found

    def do_targets(self, via, type):
        """Suggestions for the target field: what is really there, so nobody has to type addresses."""
        if type not in planner.CATALOG or not via:
            return []
        setup = self.setup()
        c = setup.get("connections", {}).get(via, {})
        try:
            if c.get("type") == "homeassistant":
                states = json.loads(outputs.request("GET", str(c["url"]).rstrip("/") + "/api/states", headers={"Authorization": f"Bearer {outputs.secret_of(c, via)}"}, timeout=10))
                wanted = fitting(type)
                found = [{"value": s["entity_id"], "label": str(s.get("attributes", {}).get("friendly_name") or s["entity_id"])}
                         for s in states if s.get("entity_id", "").split(".")[0] in wanted]
                return sorted(found, key=lambda f: (wanted.index(f["value"].split(".")[0]), f["label"].casefold()))[:600]
            if c.get("type") == "hue":
                return sorted(self.hue_lamps(str(c["url"]).rstrip("/"), outputs.secret_of(c, via)), key=lambda f: f["label"].casefold())
        except (ConnectionError, ValueError, KeyError):
            return []
        if self.found is None and via in ("govee", "shelly", "shelly1", "shelly-dimmer", "wled"):
            self.do_discover()
        return [{"value": f["target"], "label": f"{f['name']} at {f['target']}"} for f in self.found or [] if f["kind"] == via.replace("-dimmer", "") and f.get("target")]

    def do_try_device(self, device):
        """Switch one device on for a moment, so its owner sees whether it is the right one."""
        if self.session and self.session.running:
            raise ValueError("Not while a film is running")
        dev = planner.settings(device)
        if dev.get("follows_picture"):
            raise ValueError("This light follows the TV picture and is never switched")
        if not str(dev.get("target", "")).strip() and dev.get("via") != "hyperion":
            raise ValueError("The target is still empty")
        seconds = min(3.0, dev.get("max_on", 3.0))
        dev["max_on"] = seconds                             # the device's own off-timer, where it has one
        effect = next((e for e in ("glow", "flash") if e in dev["provides"]), next(iter(dev["provides"])))
        step = {"value": 1.0 if dev["control"] == "onoff" else 0.6, "effect": effect, **({"color": "#ff9040"} if effect == "glow" else {})}
        with self.trying:
            hub = self.hub()
            try:
                usable, why = hub.can(dev)
                if not usable:
                    raise ValueError(f"{device.get('name', 'This device')}: {why}")
                hub.prepare(dev)
                try:
                    hub.send(dev, step)
                    time.sleep(seconds)
                finally:
                    hub.send(dev, None)
            finally:
                hub.close()
        return {"text": f"Was on for {seconds:g} s"}

    # ---- watching
    def ask_player(self):
        setup = self.setup()
        if not setup.get("player", {}).get("type"):
            raise ValueError("No player is set up yet")
        hub = outputs.Hub({"connections": {k: v for k, v in setup.get("connections", {}).items() if k == setup["player"].get("via")}})
        try:
            return sources.make(setup["player"], hub).read()
        finally:
            hub.close()

    def do_now(self, since=0):
        """What is running, where, and what the room is doing. Asked about once a second."""
        s = self.session
        if s and s.running:
            report, trouble = s.report, s.trouble
            doc = s.playing()
        else:
            with self.asking:
                asked, last = self.idle
                if time.monotonic() - asked > 2.5:
                    try:
                        last = (self.ask_player(), "")
                    except (ConnectionError, ValueError, KeyError) as e:
                        last = (None, str(e))
                    self.idle = (time.monotonic(), last)
            report, trouble = last
            doc = library.find(list(self.library().values()), report.title, report.subtitle)[0] if report and report.title else None
        out = {"running": bool(s and s.running), "live": bool(s and s.running and s.live), "error": s.error if s else "", "trouble": trouble,
               "film": self.name_of(doc), "log": [e for e in (s.log if s else ()) if e["n"] > since], "devices": s.devices if s and s.running else {},
               "shift": round(s.shift, 2) if s else 0.0, "room": getattr(s, "room_id", "") if s else ""}
        if report:
            where = position(report)
            out["report"] = {"app": report.app, "source": report.source, "title": report.title, "subtitle": report.subtitle, "playing": report.playing,
                             "position": where, "exact": report.jitter <= 0.25}
            out["film_time"] = library.film_time(doc, report.source, where) + (s.shift if s and s.running else 0) if doc and where is not None else None
        return out

    def name_of(self, doc):
        if doc is None:
            return ""
        return next((name for name, d in self.library().items() if d["title"] == doc["title"]), "")

    def do_start(self, room, film="", live=False):
        if self.session and self.session.running:
            raise ValueError("The effects are already running")
        rooms = self.rooms()
        if room not in rooms:
            raise ValueError("Choose a room first")
        docs = list(self.library().values())
        if not docs:
            raise ValueError("There is no film in the library yet")
        title = self.document(film)["title"] if film else None
        setup = self.setup()
        if not setup.get("player", {}).get("type"):
            raise ValueError("No player is set up yet")
        hub = self.hub()
        session = Session(hub, sources.make(setup["player"], hub), docs, rooms[room], title, bool(live), hint=" Choose the film by hand.")
        session.room_id = room
        self.session = session
        self.save_setup(lambda s: s.update(room=room))
        session.start()
        return {}

    def do_stop(self):
        if self.session:
            self.session.stop()
        return {}

    def do_shift(self, by):
        """Effects earlier (+) or later (-) while the film runs."""
        if not self.session or not self.session.running:
            raise ValueError("Nothing is running")
        self.session.shift = max(-600.0, min(600.0, self.session.shift + float(by)))
        return {"shift": round(self.session.shift, 2)}

    def do_keep_shift(self):
        """Remember the shift for this film in this app, e.g. because its version starts with another logo."""
        s = self.session
        doc = s.playing() if s and s.running else None
        if not doc or not s.report:
            raise ValueError("No film is running")
        source, shift = s.report.source, s.shift
        points = [[round(f + shift, 2), a] for f, a in doc.get("timing", {}).get(source, [[0, 0]])]
        doc["timing"] = {**doc.get("timing", {}), source: points}       # the running session uses the same document
        s.shift = 0.0
        self.save_head(self.name_of(doc), timing=doc["timing"])
        return {}

    def do_same_title(self, film, title):
        """"What the player calls X is this film": from now on it starts by itself."""
        doc = cues.load(self.own(film)["fx"])
        if title.strip() and library.plain(title) not in {library.plain(n) for n in [doc["title"], *doc.get("aka", [])]}:
            self.save_head(film, aka=[*doc.get("aka", []), title.strip()])
        return {}

    def save_head(self, name, **more):
        with self.lock:
            path = os.path.join("library", name + ".fx.json")
            doc = cues.load(path)
            doc.update(more)
            cues.save(path, doc)

    # ---- the computer around it
    def do_pick(self, kind="film"):
        """Ask for a file with the system's own dialogue (used when the window cannot do it itself)."""
        if sys.platform == "darwin":
            out = subprocess.run(["osascript", "-e", "activate", "-e", 'POSIX path of (choose file with prompt "Choose a film or an effect file")'], capture_output=True, text=True)
        else:
            out = subprocess.run([sys.executable, "-c", "import tkinter, tkinter.filedialog as d; r = tkinter.Tk(); r.withdraw(); r.attributes('-topmost', True); print(d.askopenfilename())"],
                                 capture_output=True, text=True)
        return {"path": out.stdout.strip()}

    def do_reveal(self, film):
        """Show the effect file in the file manager, ready to be sent to a friend."""
        path = os.path.abspath(self.own(film)["fx"])
        if sys.platform == "linux":
            subprocess.Popen(["xdg-open", os.path.dirname(path)])
        else:
            subprocess.Popen(["open", "-R", path] if sys.platform == "darwin" else f'explorer /select,"{path}"')
        return {}

    def do_show(self, film=""):
        """Open the folder with our files, or the one with a film's stills, in the file manager."""
        folder = self.home if not film else os.path.abspath(self.folder(film, self.film(film)["path"]))
        if not os.path.isdir(folder):
            raise ValueError("There is nothing there yet")
        if sys.platform == "win32":
            os.startfile(folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])
        return {}

    def close(self):
        for j in self.jobs:
            j.cancel = True
        self.do_stop()
