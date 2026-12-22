"""The program and its terminal commands. Without a command the program opens."""
import argparse
import os
import signal
import sys
import time

from . import analysis


def bar(step, done, total):
    if sys.stderr.isatty():
        print(f"\r  {step} {min(100, 100 * done / max(total, 1e-6)):3.0f} %   ", end="", file=sys.stderr)


def scenes(args):
    folder = analysis.stem(args.film) + ".scenes"
    data = analysis.measure(args.film, folder, bar)
    described = analysis.stills(args.film, folder, data, bar)
    print(f"Done: {folder}/request.json\nPut the answer into {folder}/answer.json, then run: analyze --answer")
    return data, folder, described


def analyze(args):
    folder = analysis.stem(args.film) + ".scenes"
    if args.ai is not None:
        from . import providers
        provider = providers.from_setup(read_setup(args.setup) if os.path.exists(args.setup) else {}, args.ai or None)
        data, folder, described = scenes(args)
        analysis.ask(folder, described, provider, bar)
    else:
        data = analysis.measure(args.film, folder, bar)
    judged = analysis.read_answer(folder, data) if args.answer or args.ai is not None else None
    out = args.out or analysis.stem(args.film) + ".fx.json"
    print(f"{out}: {analysis.summary(analysis.write(out, analysis.nice_title(args.film), data, judged, os.path.join(folder, 'before.fx.json')))}")


def gui(args):
    from .desktop import start
    start(getattr(args, "home", None), getattr(args, "port", None), getattr(args, "window", "auto"), getattr(args, "film", None))


def read_setup(path):
    import json
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_setup(args):
    from . import outputs, sources
    if not os.path.exists(args.setup):
        raise ValueError(f"{args.setup} is missing. Copy setup.example.json and adjust it")
    setup = read_setup(args.setup)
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


def say(text):
    """Printing into a window that is already closed must not get in the way of switching off."""
    try:
        print(text, flush=True)
    except OSError:
        pass


def follow(args):
    from . import library
    from .session import Session
    docs = library.load(args.library)
    if not docs:
        raise ValueError(f"No effect files in {args.library}")
    path = os.path.join(args.rooms, args.room + ".json")
    if not os.path.exists(path):
        there = sorted(n[:-5] for n in os.listdir(args.rooms) if n.endswith(".json")) if os.path.isdir(args.rooms) else []
        raise ValueError(f"There is no room \"{args.room}\". Available: {', '.join(there) or 'none'}. Choose one with --room")
    hub, source = load_setup(args)
    print(f"{len(docs)} title{'' if len(docs) == 1 else 's'} in the database. " + ("Devices will be switched." if args.live else "Rehearsal, nothing is switched (--live switches)."))
    session = Session(hub, source, docs, read_setup(path), args.title, args.live, args.trim, say, " Give it with --title.")
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):                # Ctrl+C, being ended, the terminal window is closed
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: session.ending.set())
    session.run()
    if args.live:
        say("Stopped, everything off.")


def find(args):
    from . import discover
    found = discover.everything()
    for f in found:
        print(f"  {f['what']:26} {f['name']:32} {f.get('target') or f.get('url') or f.get('host')}")
    print(f"{len(found)} found. Govee lights only answer with \"LAN Control\" switched on in the Govee app.")


def drivers(args):
    from . import outputs, planner, sources
    from . import providers
    print("Players:")
    for name, p in sources.PLAYERS.items():
        print(f"  {name:16} {p['label']} ({', '.join(f['key'] for f in p['fields'])})" + (f". {p['note']}" if p.get("note") else ""))
    print("\nAI services (for judging the scenes):")
    for name, p in providers.PROVIDERS.items():
        print(f"  {name:16} {p['label']}" + ("  [runs on your own computer]" if p.get("local") else ""))
    print("\nDevice connections (via):")
    for name, d in outputs.DRIVERS.items():
        timer = "  [with off-timer]" if "on_guarded" in d else ""
        print(f"  {name:16} {d['label']}. Target: {d['target']}{timer}")
    print(f"\nDevice types: {'; '.join(v['label'] for v in planner.CATALOG.values())}")


def main():
    p = argparse.ArgumentParser(prog="cinehomefx", description="4D effects for the home cinema. Without a command the program opens.")
    sub = p.add_subparsers(dest="command")
    g = sub.add_parser("app", help="Open the program (the same as no command)")
    v = sub.add_parser("preview", help="Open the program with one film next to its effect file")
    v.add_argument("film")
    for c in (g, v):
        c.add_argument("--home", help="folder for rooms, films and settings")
        c.add_argument("--port", type=int)
        c.add_argument("--window", choices=["auto", "browser", "none", "host"], default="auto", help="auto: a window of its own if possible")
        c.set_defaults(run=gui)
    a = sub.add_parser("analyze", help="Create the effect file for a film")
    a.add_argument("film")
    a.add_argument("-o", "--out")
    a.add_argument("--setup", default="setup.json", help="file that names the AI service")
    how = a.add_mutually_exclusive_group()
    how.add_argument("--ai", nargs="?", const="", metavar="SERVICE", help="let an AI judge the scenes: claude, openai, gemini, ollama ... (default: the one in the setup)")
    how.add_argument("--answer", action="store_true", help="use an existing answer.json")
    a.set_defaults(run=analyze)
    s = sub.add_parser("scenes", help="Write the stills and questions for any AI")
    s.add_argument("film")
    s.set_defaults(run=scenes)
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
    sub.add_parser("find", help="Search for players, hubs and lights on the home network").set_defaults(run=find)
    sub.add_parser("drivers", help="List supported players, connections, AI services and device types").set_defaults(run=drivers)
    args = p.parse_args()
    try:
        getattr(args, "run", gui)(args)
    except (ValueError, FileNotFoundError, RuntimeError, ConnectionError) as e:
        sys.exit(f"Error: {e}")


if __name__ == "__main__":
    main()
