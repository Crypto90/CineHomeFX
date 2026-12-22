"""The shared collection: effect files from other people, so a film that somebody has analysed needs no second analysis.

It is a folder in the project on GitHub. index.json lists what is there; the program downloads the whole list and
searches it here, so nobody learns which films somebody owns. Every file is rebuilt from its known parts on arrival.

    python3 -m cinehomefx.collection shared           check the files and write index.json (done by GitHub after every change)
    python3 -m cinehomefx.collection shared --check   only check
"""
import json
import os
import re
import sys
import urllib.parse

from . import FORMAT, cues, library, outputs

ADDRESS = "https://raw.githubusercontent.com/Crypto90/CineHomeFX/main/shared/"
PROJECT = "https://github.com/Crypto90/CineHomeFX/"
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,59}\.fx\.json")
BIGGEST = 4_000_000
LICENSE = "CC-BY-NC-SA-4.0"
SAME_CUT = 5.0              # seconds two versions may differ in length and still count as the same


def entry(name, doc):
    """One line of the list."""
    return {"file": name, **{k: doc[k] for k in ("title", "series", "aka", "duration") if k in doc},
            "effects": len(doc["events"]), "directed": bool(doc.get("scenes")), "edited": bool(doc.get("edited")) or any(e.get("src") == "hand" for e in doc["events"])}


def usable(e):
    """An entry in the shape we know, or None. Text from the internet, so nothing is taken for granted."""
    try:
        if not NAME.fullmatch(e["file"]) or not e["title"].strip() or not 0 < e["duration"] <= 86_400:
            return None
        return {"file": e["file"], "title": e["title"][:200], "series": str(e.get("series", ""))[:200], "aka": [str(a)[:200] for a in e.get("aka", [])[:30]],
                "duration": float(e["duration"]), "effects": int(e.get("effects", 0)), "directed": e.get("directed") is True, "edited": e.get("edited") is True}
    except (KeyError, TypeError, AttributeError, ValueError):
        return None


def get(address, name, biggest=BIGGEST):
    try:
        raw = outputs.request("GET", urllib.parse.urljoin(address.rstrip("/") + "/", name), timeout=10, biggest=biggest)
        return json.loads(raw)
    except ConnectionError as e:
        if getattr(e, "status", None) == 404:
            raise ConnectionError("The shared collection has nothing at this address") from e
        raise ConnectionError(f"The shared collection cannot be reached: {e}") from e
    except ValueError as e:
        raise ConnectionError(f"The shared collection sent something unusable: {e}") from e


def listing(address=ADDRESS):
    data = get(address, "index.json")
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("films"), list):
        raise ConnectionError("The shared collection speaks a newer language than this program. Update CineHomeFX")
    return [e for e in map(usable, data["films"]) if e]


def fetch(name, address=ADDRESS):
    if not NAME.fullmatch(name):
        raise ValueError("There is no such file in the collection")
    doc = cues.clean(get(address, name))
    if not doc["events"]:
        raise ValueError("There are no effects in this file")
    doc.pop("edited", None)                             # says "changed here by hand", which it is not yet
    return doc


def matching(entries, title, duration=None):
    """What the collection has for a film file: the same name first, then names inside the name; closest length first."""
    exact, maybe = library.find(entries, title)
    found = [{**e, "differs": round(duration - e["duration"], 1) if duration else 0.0} for e in ([exact] if exact else maybe)]
    return sorted(found, key=lambda e: abs(e["differs"]))[:5]


def same_film(entries, doc):
    """The entry this effect file would replace, if there is one."""
    names = library.names(doc)
    return next((e for e in entries if library.names(e) & names and abs(e["duration"] - doc["duration"]) <= SAME_CUT), None)


def check(folder):
    """-> (entries, problems) for all files in the folder"""
    entries, problems = [], []
    for name in sorted(os.listdir(folder)):
        if name in ("index.json", "README.md") or name.startswith("."):
            continue
        path = os.path.join(folder, name)
        try:
            if not NAME.fullmatch(name):
                raise ValueError("the name may only have small letters, digits and hyphens, and ends in .fx.json")
            if os.path.getsize(path) > BIGGEST:
                raise ValueError("far too big for an effect file")
            with open(path, encoding="utf-8") as f:
                doc = cues.clean(json.load(f))
            if not doc["events"]:
                raise ValueError("no effects in it")
            if twin := same_film(entries, doc):
                raise ValueError(f"the same film as {twin['file']}")
            entries.append(entry(name, doc))
        except (ValueError, OSError) as e:
            problems.append(f"{name}: {e}")
    return entries, problems


def index(entries):
    films = ",\n".join("    " + json.dumps(e, ensure_ascii=False) for e in sorted(entries, key=lambda e: (library.plain(e["title"]), e["file"])))
    return f'{{\n  "format": {json.dumps(FORMAT)},\n  "license": {json.dumps(LICENSE)},\n  "films": [\n{films}\n  ]\n}}\n'


def main(arguments):
    folder = next((a for a in arguments if not a.startswith("-")), "shared")
    entries, problems = check(folder)
    if problems:
        sys.exit("\n".join(problems))
    if "--check" not in arguments:
        with open(os.path.join(folder, "index.json"), "w", encoding="utf-8") as f:
            f.write(index(entries))
    print(f"{len(entries)} effect file{'' if len(entries) == 1 else 's'} in the collection, all usable")


if __name__ == "__main__":
    main(sys.argv[1:])
