"""python3 -m cinehomefx analyze film.mp4   ->  film.fx.json"""
import argparse
import json
import os
import sys
import time

from . import ai, cues, detect, director, signals


def stem(path):
    return os.path.splitext(path)[0]


def bar(label, total):
    def show(done, whole=total):
        if sys.stderr.isatty():
            print(f"\r  {label} {min(100, 100 * done / max(whole, 1e-6)):3.0f} %", end="", file=sys.stderr)
    return show


def measure(path):
    """Candidates and scenes; cached next to the film because long films take a while."""
    folder, info = stem(path) + ".scenes", signals.probe(path)
    cache, stat = os.path.join(folder, "measured.json"), os.stat(path)
    key = [stat.st_size, int(stat.st_mtime), 5]
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            data = json.load(f)
        if data["key"] == key:
            return data
    print("Measuring picture and sound ...")
    v = signals.picture(path, bar("picture", info["duration"]))
    a = signals.sound(path, info["channels"], bar("sound", info["duration"]))
    data = {"key": key, "duration": info["duration"], "candidates": detect.candidates(v, a),
            "scenes": ai.split(v["thumb"], info["duration"]), "notes": signals.subtitles(path, info["subtitle"])}
    os.makedirs(folder, exist_ok=True)
    with open(cache, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data


def scenes(args):
    data, folder = measure(args.film), stem(args.film) + ".scenes"
    print(f"Making stills for {len(data['scenes'])} scenes ...")
    described = ai.prepare(args.film, folder, data["scenes"], data["candidates"], data["notes"], bar("scene", len(data["scenes"])))
    print(f"Done: {folder}/request.json\nPut the answer into {folder}/answer.json, then run: analyze --answer")
    return data, folder, described


def analyze(args):
    judged = None
    if args.ai or args.answer:
        folder = stem(args.film) + ".scenes"
        path = os.path.join(folder, "answer.json")
        if args.ai:
            data, folder, described = scenes(args)
            print(f"{ai.MODEL} is judging the scenes ...")
            answer = ai.ask(folder, described, progress=bar("scene", len(described)))
            with open(path, "w", encoding="utf-8") as f:
                json.dump(answer, f, ensure_ascii=False, indent=1)
        else:
            data = measure(args.film)
            described = ai.describe(data["scenes"], data["candidates"], data["notes"])
            with open(path, encoding="utf-8") as f:
                answer = json.load(f)
        judged = ai.verdict(answer, described, data["candidates"])
        unknown = [i for s in answer["scenes"] for i in s.get("drop", []) + s.get("keep", []) if i not in {c["id"] for c in data["candidates"]}]
        if unknown:
            print(f"  Warning: {len(unknown)} of the AI's verdicts no longer match any measurement: {', '.join(unknown[:5])}")
        if judged["ignored"]:
            print(f"  ignored {judged['ignored']} unusable entries from the AI")
    else:
        data = measure(args.film)
    doc = cues.document(os.path.basename(stem(args.film)), data["duration"], director.direct(data["candidates"], judged))
    if judged:
        doc["scenes"] = judged["settings"]
    out = args.out or stem(args.film) + ".fx.json"
    if os.path.exists(out):                 # what people added by hand survives a new analysis
        with open(out, encoding="utf-8") as f:
            doc.update({k: v for k, v in json.load(f).items() if k in ("title", "aka", "series", "timing")})
    cues.save(out, doc)
    count = {}
    for e in doc["events"]:
        count[e["effect"]] = count.get(e["effect"], 0) + 1
    print(f"{out}: {len(doc['events'])} effects  " + ", ".join(f"{cues.EFFECTS[k]} {n}" for k, n in sorted(count.items())))


def preview(args):
    from .server import serve
    serve(args.film, args.rooms, args.port, args.setup)


def load_setup(args):
    from . import outputs, sources
    if not os.path.exists(args.setup):
        raise ValueError(f"{args.setup} is missing. Copy setup.example.json and adjust it")
    with open(args.setup, encoding="utf-8") as f:
        setup = json.load(f)
    hub = outputs.Hub(setup)
    return hub, sources.make(setup.get("player", {}), hub)


def probe(args):
    from . import android
    if args.dump:
        with open(args.dump, encoding="utf-8") as f:
            print("\n".join(android.judge([(0, 0, f.read())])) or "No app is playing anything, or none reports it.")
        return
    _, source = load_setup(args)
    for _ in range(3):
        r = source.read()
        if r is None:
            print("Nothing is playing, or the player reports nothing.")
        else:
            where = "no position" if r.position is None else f"{int(r.position // 3600)}:{int(r.position % 3600 // 60):02d}:{r.position % 60:04.1f}"
            exact = "exact" if r.jitter <= 0.25 else f"coarse, about ±{r.jitter:g} s"
            print(f"{r.app}: {'playing' if r.playing else 'paused'}, " + (f"title \"{r.title}\"" if r.title else "no title")
                  + (f" / \"{r.subtitle}\"" if r.subtitle else "") + f", position {where} ({exact})")
        time.sleep(1)


def follow(args):
    from . import follow as f, library
    docs = library.load(args.library)
    if not docs:
        raise ValueError(f"No effect files in {args.library}")
    path = os.path.join(args.rooms, args.room + ".json")
    if not os.path.exists(path):
        there = sorted(n[:-5] for n in os.listdir(args.rooms) if n.endswith(".json")) if os.path.isdir(args.rooms) else []
        raise ValueError(f"There is no room \"{args.room}\". Available: {', '.join(there) or 'none'}. Choose one with --room")
    with open(path, encoding="utf-8") as fh:
        profile = json.load(fh)
    hub, source = load_setup(args)

    unreachable = set()

    def can(device):
        try:
            return hub.can(device)
        except ValueError as e:
            if args.live:
                return False, str(e)
            unreachable.add(str(e))         # a dry run shows the plan even for devices not connected yet
            return True, ""

    def show(device, step, t):
        where = "      " if t is None else f"{int(t // 60)}:{t % 60:04.1f}"
        print(f"  {where}  {device['name']}: " + (f"{round(step['value'] * 100)} %  ({step['note']})" if step else "off"))

    print(f"{len(docs)} title{'' if len(docs) == 1 else 's'} in the database. " + ("Devices will be switched." if args.live else "Dry run, nothing is switched (--live switches)."))
    switch = f.Switcher(hub.send) if args.live else None
    for d in profile["devices"]:
        can({**d, "needs_watchdog": False})
    if unreachable:
        print("Not connected yet: " + "; ".join(sorted(unreachable)))
    try:
        def both(device, step, t):          # in a live run the terminal still says what was sent and when
            show(device, step, t)
            switch(device, step, t)
        f.run(source.read, both if switch else show, docs, profile, args.title, args.trim, can, hub.prepare if args.live else None, hub.follows_picture)
    except KeyboardInterrupt:
        print("Stopped, everything off.")
    finally:
        if switch:
            switch.close()
        hub.close()


def find(args):
    from . import outputs
    found = outputs.govee_find()
    print("Govee devices with local control:" if found else "No Govee device answers. Switch on \"LAN Control\" for the device in the Govee app.")
    for d in sorted(found, key=lambda d: d.get("ip", "")):
        state = outputs.govee_state(d["ip"]) or {}
        now = f"on, {state.get('brightness')} %" if state.get("onOff") else "off"
        print(f'  {d.get("sku", "?"):8} "via": "govee", "target": "{d.get("ip")}"   now {now}')


def drivers(args):
    from . import outputs, planner, sources
    print("Players:")
    for name, text in sources.PLAYERS.items():
        print(f"  {name:16} {text}")
    print("\nDevice connections (via):")
    for name, d in outputs.DRIVERS.items():
        timer = "  [with off-timer]" if "on_guarded" in d else ""
        print(f"  {name:16} {d['label']}. Target: {d['target']}{timer}")
    print(f"\nDevice types: {'; '.join(v['label'] for v in planner.CATALOG.values())}")


def main():
    p = argparse.ArgumentParser(prog="cinehomefx", description="Film in, effect file out.")
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("analyze", help="Create the effect file")
    a.add_argument("film")
    a.add_argument("-o", "--out")
    how = a.add_mutually_exclusive_group()
    how.add_argument("--ai", action="store_true", help="let Claude judge the scenes (API, costs money)")
    how.add_argument("--answer", action="store_true", help="use an existing answer.json")
    a.set_defaults(run=analyze)
    s = sub.add_parser("scenes", help="Write the stills and questions for the AI")
    s.add_argument("film")
    s.set_defaults(run=scenes)
    v = sub.add_parser("preview", help="Preview in the browser")
    v.add_argument("film")
    v.add_argument("--rooms", default="rooms")
    v.add_argument("--port", type=int, default=8765)
    v.add_argument("--setup", default="setup.json", help="file with connections, for suggestions in the editor")
    v.set_defaults(run=preview)
    for name, run, text in (("probe", probe, "Show what the player reports right now"),
                            ("follow", follow, "Switch effects for the film that is running")):
        c = sub.add_parser(name, help=text)
        c.add_argument("--setup", default="setup.json", help="file with player and connections")
        c.set_defaults(run=run)
        if name == "probe":
            c.add_argument("--dump", help="evaluate a saved Android dump instead of asking live")
        else:
            c.add_argument("--room", default="my-cinema")
            c.add_argument("--rooms", default="rooms")
            c.add_argument("--library", default="library")
            c.add_argument("--title", help="give the title if the player does not report it")
            c.add_argument("--trim", type=float, default=0.1, help="switch this many seconds earlier")
            c.add_argument("--live", action="store_true", help="really switch the devices")
    sub.add_parser("find", help="Search for devices on the home network (Govee so far)").set_defaults(run=find)
    sub.add_parser("drivers", help="List supported players, connections and device types").set_defaults(run=drivers)
    args = p.parse_args()
    try:
        args.run(args)
    except (ValueError, FileNotFoundError, RuntimeError, ConnectionError) as e:
        sys.exit(f"Error: {e}")
    except ModuleNotFoundError as e:
        sys.exit(f"Error: module {e.name} is missing. For --ai: pip install anthropic")


if __name__ == "__main__":
    main()
