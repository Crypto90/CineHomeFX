"""From a film to its effect file. Used by the program and by the terminal commands alike."""
import json
import os
import re
import shutil

from . import ai, cues, detect, director, signals

VERSION = 5             # raise this when measuring changes, so old measurements are not reused


def stem(path):
    return os.path.splitext(path)[0]


def nice_title(path):
    """"Sintel.2010.720p.x264.mkv" -> "Sintel"."""
    name = re.sub(r"[._]+", " ", os.path.basename(stem(path))).strip()
    short = re.split(r"(?i)[\s(\[]+(?:(?:19|20)\d\d|\d{3,4}p|4k|uhd|bluray|blu-ray|web-?dl|webrip|hdtv|dvdrip|x26[45]|h ?26[45]|hevc|remux)\b", name)[0].strip(" -([")
    return short or name


def measure(film, folder, progress=lambda step, done, total: None):
    """Candidates and scenes; cached because long films take a while."""
    info = signals.probe(film)
    cache, stat = os.path.join(folder, "measured.json"), os.stat(film)
    key = [stat.st_size, int(stat.st_mtime), VERSION]
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            data = json.load(f)
        if data["key"] == key:
            return data
    v = signals.picture(film, lambda done: progress("Measuring the picture", done, info["duration"]))
    a = signals.sound(film, info["channels"], lambda done: progress("Measuring the sound", done, info["duration"]))
    data = {"key": key, "duration": info["duration"], "candidates": detect.candidates(v, a),
            "scenes": ai.split(v["thumb"], info["duration"]), "notes": signals.subtitles(film, info["subtitle"])}
    os.makedirs(folder, exist_ok=True)
    with open(cache, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data


def stills(film, folder, data, progress=lambda step, done, total: None):
    """Six stills per scene plus the questions in request.json: any capable AI, or a person, can answer them."""
    return ai.prepare(film, folder, data["scenes"], data["candidates"], data["notes"], lambda done, total: progress("Making stills", done, total))


def ask(folder, described, provider, progress=lambda step, done, total: None, tell=print):
    answer = ai.ask(folder, described, provider, lambda done, total: progress(f"{provider.label} is judging the scenes", done, total), tell,
                    keep=os.path.join(folder, "answer.part.json"))
    if not answer["scenes"]:
        raise ConnectionError(f"{provider.label} gave no usable answer for any scene. Another model may do better")
    path = os.path.join(folder, "answer.json")
    if os.path.exists(path):                                    # an earlier verdict, maybe written by hand, stays as a backup
        os.replace(path, os.path.join(folder, "answer.before.json"))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(answer, f, ensure_ascii=False, indent=1)
    os.remove(os.path.join(folder, "answer.part.json"))
    return answer


def read_answer(folder, data, tell=print):
    """The verdict from answer.json, whoever wrote it."""
    with open(os.path.join(folder, "answer.json"), encoding="utf-8") as f:
        answer = json.load(f)
    if not isinstance(answer, dict) or not isinstance(answer.get("scenes"), list):
        raise ValueError("answer.json has no list of scenes")
    judged = ai.verdict(answer, ai.describe(data["scenes"], data["candidates"], data["notes"]), data["candidates"])
    known = {c["id"] for c in data["candidates"]}
    unknown = [i for s in answer["scenes"] if isinstance(s, dict) for i in (s.get("drop") or []) + (s.get("keep") or []) if i not in known]
    if unknown:
        tell(f"Warning: {len(unknown)} of the AI's verdicts do not match any measurement: {', '.join(map(str, unknown[:5]))}")
    if judged["ignored"]:
        tell(f"Ignored {judged['ignored']} unusable entries from the AI")
    return judged


def write(out, title, data, judged=None, keep=None):
    """Build the effect file. The names and the timing people gave it survive a new analysis; the version before,
    maybe with effects changed by hand, is copied to `keep`."""
    doc = cues.document(title, data["duration"], director.direct(data["candidates"], judged))
    if judged:
        doc["scenes"] = judged["settings"]
    if os.path.exists(out):
        with open(out, encoding="utf-8") as f:
            doc.update({k: v for k, v in json.load(f).items() if k in ("title", "aka", "series", "timing")})
        if keep:
            os.makedirs(os.path.dirname(os.path.abspath(keep)), exist_ok=True)
            shutil.copyfile(out, keep)
    cues.save(out, doc)
    return doc


def summary(doc):
    count = {}
    for e in doc["events"]:
        count[e["effect"]] = count.get(e["effect"], 0) + 1
    return f"{len(doc['events'])} effects: " + ", ".join(f"{cues.EFFECTS[k]} {n}" for k, n in sorted(count.items()))
