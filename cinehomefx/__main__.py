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
    key = [stat.st_size, int(stat.st_mtime), 4]
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            data = json.load(f)
        if data["key"] == key:
            return data
    print("Bild und Ton messen ...")
    v = signals.picture(path, bar("Bild", info["duration"]))
    a = signals.sound(path, info["channels"], bar("Ton", info["duration"]))
    data = {"key": key, "duration": info["duration"], "candidates": detect.candidates(v, a),
            "scenes": ai.split(v["thumb"], info["duration"]), "notes": signals.subtitles(path, info["subtitle"])}
    os.makedirs(folder, exist_ok=True)
    with open(cache, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data


def scenes(args):
    data, folder = measure(args.film), stem(args.film) + ".scenes"
    print(f"Szenenbilder für {len(data['scenes'])} Szenen ...")
    described = ai.prepare(args.film, folder, data["scenes"], data["candidates"], data["notes"], bar("Szene", len(data["scenes"])))
    print(f"Fertig: {folder}/request.json\nAntwort nach {folder}/answer.json legen, dann: analyze --answer")
    return data, folder, described


def analyze(args):
    judged = None
    if args.ai or args.answer:
        folder = stem(args.film) + ".scenes"
        path = os.path.join(folder, "answer.json")
        if args.ai:
            data, folder, described = scenes(args)
            print(f"{ai.MODEL} beurteilt die Szenen ...")
            answer = ai.ask(folder, described, progress=bar("Szene", len(described)))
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
            print(f"  Achtung: {len(unknown)} Urteile der KI passen zu keiner Messung mehr: {', '.join(unknown[:5])}")
        if judged["ignored"]:
            print(f"  {judged['ignored']} unbrauchbare Angaben der KI ignoriert")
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
    print(f"{out}: {len(doc['events'])} Effekte  " + ", ".join(f"{cues.EFFECTS[k]} {n}" for k, n in sorted(count.items())))


def preview(args):
    from .server import serve
    serve(args.film, args.rooms, args.port, args.setup)


def load_setup(args):
    from . import outputs, sources
    if not os.path.exists(args.setup):
        raise ValueError(f"{args.setup} fehlt. Vorlage: setup.example.json kopieren und anpassen")
    with open(args.setup, encoding="utf-8") as f:
        setup = json.load(f)
    hub = outputs.Hub(setup)
    return hub, sources.make(setup.get("player", {}), hub)


def probe(args):
    from . import android
    if args.dump:
        with open(args.dump, encoding="utf-8") as f:
            print("\n".join(android.judge([(0, 0, f.read())])) or "Keine App spielt gerade etwas ab oder meldet es nicht.")
        return
    _, source = load_setup(args)
    for _ in range(3):
        r = source.read()
        if r is None:
            print("Es läuft nichts, oder der Player meldet nichts.")
        else:
            where = "keine Position" if r.position is None else f"{int(r.position // 3600)}:{int(r.position % 3600 // 60):02d}:{r.position % 60:04.1f}"
            exact = "genau" if r.jitter <= 0.25 else f"grob, etwa ±{r.jitter:g} s"
            print(f"{r.app}: {'läuft' if r.playing else 'pausiert'}, " + (f"Titel „{r.title}“" if r.title else "kein Titel")
                  + (f" / „{r.subtitle}“" if r.subtitle else "") + f", Position {where} ({exact})")
        time.sleep(1)


def follow(args):
    from . import follow as f, library
    docs = library.load(args.library)
    if not docs:
        raise ValueError(f"Keine Effektdateien in {args.library}")
    path = os.path.join(args.rooms, args.room + ".json")
    if not os.path.exists(path):
        there = sorted(n[:-5] for n in os.listdir(args.rooms) if n.endswith(".json")) if os.path.isdir(args.rooms) else []
        raise ValueError(f"Den Raum „{args.room}“ gibt es nicht. Vorhanden: {', '.join(there) or 'keiner'}. Auswählen mit --room")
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
        print(f"  {where}  {device['name']}: " + (f"{round(step['value'] * 100)} %  ({step['note']})" if step else "aus"))

    print(f"{len(docs)} Titel in der Datenbank. " + ("Geräte werden geschaltet." if args.live else "Trockenlauf, es wird nichts geschaltet (--live schaltet)."))
    switch = f.Switcher(hub.send) if args.live else None
    for d in profile["devices"]:
        can({**d, "needs_watchdog": False})
    if unreachable:
        print("Noch nicht angeschlossen: " + "; ".join(sorted(unreachable)))
    try:
        def both(device, step, t):          # in a live run the terminal still says what was sent and when
            show(device, step, t)
            switch(device, step, t)
        f.run(source.read, both if switch else show, docs, profile, args.title, args.trim, can, hub.prepare if args.live else None, hub.follows_picture)
    except KeyboardInterrupt:
        print("Ende, alles aus.")
    finally:
        if switch:
            switch.close()
        hub.close()


def find(args):
    from . import outputs
    found = outputs.govee_find()
    print("Govee-Geräte mit lokaler Steuerung:" if found else "Kein Govee-Gerät antwortet. In der Govee-App beim Gerät „LAN-Steuerung“ einschalten.")
    for d in sorted(found, key=lambda d: d.get("ip", "")):
        state = outputs.govee_state(d["ip"]) or {}
        now = f"an, {state.get('brightness')} %" if state.get("onOff") else "aus"
        print(f'  {d.get("sku", "?"):8} "via": "govee", "target": "{d.get("ip")}"   gerade {now}')


def drivers(args):
    from . import outputs, planner, sources
    print("Player:")
    for name, text in sources.PLAYERS.items():
        print(f"  {name:16} {text}")
    print("\nGeräte-Anbindungen (via):")
    for name, d in outputs.DRIVERS.items():
        timer = "  [mit Abschalt-Timer]" if "on_guarded" in d else ""
        print(f"  {name:16} {d['label']}. Ziel: {d['target']}{timer}")
    print(f"\nGerätetypen: {', '.join(v['label'] for v in planner.CATALOG.values())}")


def main():
    p = argparse.ArgumentParser(prog="cinehomefx", description="Film rein, Effektdatei raus.")
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("analyze", help="Effektdatei erzeugen")
    a.add_argument("film")
    a.add_argument("-o", "--out")
    how = a.add_mutually_exclusive_group()
    how.add_argument("--ai", action="store_true", help="Szenen von Claude beurteilen lassen (API, kostet Geld)")
    how.add_argument("--answer", action="store_true", help="vorhandene answer.json verwenden")
    a.set_defaults(run=analyze)
    s = sub.add_parser("scenes", help="Szenenbilder und Fragen für die KI ausgeben")
    s.add_argument("film")
    s.set_defaults(run=scenes)
    v = sub.add_parser("preview", help="Vorschau im Browser")
    v.add_argument("film")
    v.add_argument("--rooms", default="rooms")
    v.add_argument("--port", type=int, default=8765)
    v.add_argument("--setup", default="setup.json", help="Datei mit Verbindungen, für Vorschläge im Editor")
    v.set_defaults(run=preview)
    for name, run, text in (("probe", probe, "Zeigen, was der Player gerade meldet"),
                            ("follow", follow, "Effekte zum laufenden Film schalten")):
        c = sub.add_parser(name, help=text)
        c.add_argument("--setup", default="setup.json", help="Datei mit Player und Verbindungen")
        c.set_defaults(run=run)
        if name == "probe":
            c.add_argument("--dump", help="gespeicherte Android-Ausgabe statt Live-Abfrage auswerten")
        else:
            c.add_argument("--room", default="mein-kino")
            c.add_argument("--rooms", default="rooms")
            c.add_argument("--library", default="library")
            c.add_argument("--title", help="Titel vorgeben, wenn der Player ihn nicht meldet")
            c.add_argument("--trim", type=float, default=0.1, help="so viele Sekunden früher schalten")
            c.add_argument("--live", action="store_true", help="Geräte wirklich schalten")
    sub.add_parser("find", help="Geräte im Heimnetz suchen (bisher Govee)").set_defaults(run=find)
    sub.add_parser("drivers", help="Unterstützte Player, Anbindungen und Gerätetypen auflisten").set_defaults(run=drivers)
    args = p.parse_args()
    try:
        args.run(args)
    except (ValueError, FileNotFoundError, RuntimeError, ConnectionError) as e:
        sys.exit(f"Fehler: {e}")
    except ModuleNotFoundError as e:
        sys.exit(f"Fehler: Modul {e.name} fehlt. Für --ai: pip install anthropic")


if __name__ == "__main__":
    main()
