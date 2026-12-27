"""The source log of an edit: what was seen in each shot, written down once and found again by description.

Nobody recognises pictures here. The person or the agent that reads the contact sheets writes one line a shot; `find-shots` searches
those lines and the words spoken in the shot, so an hour of footage is looked at once and not again for every idea.
"""
import math
import re

from fc_align import fold
from fc_core import ratio, require, span_seconds

EMPTY = set("a an the of in on at by to and or with is are it its for from as this that there "
            "i w z na do od po za u o we ze sie jest sa to ten ta te oraz lub dla przy nad pod jak "
            "someone somebody something who shot shots scene ktos cos ktory ktora ktore ujecie ujecia scena sceny".split())
SPOKEN = .8          # a word that was said counts a little less than the same word in the note
ENDING = .8          # the same word with another ending
FITS = .3            # share of the question a shot has to answer


def moment(text):
    """Seconds from `41.2`, `0:41.2` or `1:02:03`."""
    parts = str(text).strip().split(":")
    try:
        values = [float(p) for p in parts]
    except ValueError:
        values = []
    require(1 <= len(values) <= 3 and all(v >= 0 and math.isfinite(v) for v in values), f"Not a time: {text}; write 41.2, 0:41.2 or 1:02:03")
    seconds = sum(v * 60 ** i for i, v in enumerate(reversed(values)))
    return round(seconds, 3)


def words_of(text):
    return [w for w in (fold(part) for part in re.split(r"[\s/\-–—]+", str(text))) if w and w not in EMPTY]


def alike(a, b):
    """1 for the same word, less for the same word with another ending, 0 otherwise."""
    if a == b:
        return 1
    same = 0
    for x, y in zip(a, b):
        if x != y:
            break
        same += 1
    return ENDING if same >= 4 and same >= .6 * max(len(a), len(b)) or same == min(len(a), len(b)) >= 3 and abs(len(a) - len(b)) <= 2 else 0


def write_notes(project, analyses, notes, log):
    """The log with `notes` added: {asset: {shot number or "start-end": "what is seen"}}; a `*` at the end marks a best take."""
    require(isinstance(notes, dict), "Notes are an object: asset, then shot number or start-end, then the line")
    log = {"schema_version": 1, "assets": {k: {**v, "notes": list(v["notes"])} for k, v in (log or {}).get("assets", {}).items()}}
    for name, data in analyses.items():
        held = log["assets"].get(name)
        same = held and held["source_hash"] == data["source_hash"]
        log["assets"][name] = {"source_hash": data["source_hash"], "notes": held["notes"] if same else [],
                               "picture_errors": data.get("picture_errors", []),
                               "shots": [{"shot": s["shot"], "start": s["start"], "end": s["end"]} for s in data.get("shots", [])]}
    for name, lines in notes.items():
        require(name in project["assets"] and name in log["assets"], f"No analysis of {name}; run analyze first")
        require(isinstance(lines, dict), f"Notes of {name} are an object: shot number or start-end, then the line")
        entry = log["assets"][name]
        shots = {s["shot"]: s for s in entry["shots"]}
        for key, text in lines.items():
            line = str(text).strip()
            best = line.endswith("*")
            line = line.rstrip("* ").strip()
            require(line, f"{name} {key}: the note is empty")
            if str(key).strip().isdigit():
                shot = shots.get(int(key))
                require(shot, f"{name} has no shot {key}; it has {len(shots)}")
                start, end = shot["start"], shot["end"]
            else:
                begin, dash, stop = str(key).partition("-")
                require(dash, f"{name} {key}: write a shot number or start-end, such as 0:41.2-0:44")
                start, end = moment(begin), moment(stop)
                shot = next((s for s in entry["shots"] if s["start"] <= start < s["end"]), None)
                require(start < end and shot and end <= entry["shots"][-1]["end"] + .1, f"{name} {key}: not a stretch of the analysed recording")
            entry["notes"] = [n for n in entry["notes"] if (n["start"], n["end"]) != (start, end)]
            entry["notes"].append({"shot": shot["shot"], "start": start, "end": end, "note": line, "best": best})
        entry["notes"].sort(key=lambda n: (n["start"], n["end"]))
    return log


def undescribed(entry, shots):
    """Yield the parts of each shot outside the union of its visual notes."""
    notes = sorted(entry["notes"], key=lambda n: n["start"])
    for shot in shots:
        start, end = shot["start"], shot["end"]
        for note in notes:
            if note["start"] >= end or start >= end:
                break
            if note["start"] > start:
                yield {**shot, "start": start, "end": note["start"]}
            start = max(start, note["end"])
        if start < end:
            yield {**shot, "start": start}


def picture_risk(data, place):
    hits = [e for e in data.get("picture_errors", []) if e["start"] < place["end"] and e["end"] > place["start"]]
    return {"picture_errors": hits} if hits else {}


def to_describe(project, analyses, log):
    """The shots nobody has described yet, each with the contact sheet that shows it."""
    rows = []
    for name, data in analyses.items():
        entry = (log or {}).get("assets", {}).get(name, {"notes": []})
        if entry.get("source_hash") != data["source_hash"]:
            entry = {"notes": []}
        folder = f"{data['out']}/" if data.get("out") else ""
        where = {}
        for sheet in data.get("sheets", []):
            for cell in sheet["cells"]:
                where.setdefault(cell["shot"], folder + sheet["file"])
        rows += [{"asset": name, "shot": s["shot"], "start": s["start"], "end": s["end"], "sheet": where.get(s["shot"]), **picture_risk(data, s)}
                 for s in undescribed(entry, data.get("shots", []))]
    return rows


def used_stretches(project):
    """asset: [(first second, last second, "sequence:clip")] of everything the edits already show."""
    used = {}
    for seq in project.get("sequences", []):
        for event in [*seq["clips"], *seq.get("overlays", [])]:
            asset = project["assets"][event["asset"]]
            if asset["kind"] != "video":
                continue
            start, length = span_seconds(asset, event, ratio(seq["fps"]))
            used.setdefault(event["asset"], []).append((float(start), float(start + length), f"{seq['id']}:{event['id']}"))
    return used


def find_shots(project, log, queries, limit=12, asset=None, unused=False):
    """Shots that answer any of the `queries`, the best answer first, with the words that matched."""
    rows, limits, silent, total = [], [], 0, 0
    used = used_stretches(project)
    for name, entry in (log or {}).get("assets", {}).items():
        if asset and name != asset:
            continue
        if name not in project["assets"] or project["assets"][name]["sha256"] != entry["source_hash"]:
            limits.append(f"The notes of {name} belong to another file and were left out; analyze it and describe it again.")
            continue
        spoken = [w for w in project["analyses"].get(name, {}).get("words", []) if w.get("start") is not None]
        bare = list(undescribed(entry, entry["shots"]))
        silent += len({s["shot"] for s in bare})
        total += len(entry["shots"])
        for place in [*entry["notes"], *({**s, "note": "", "best": False} for s in bare)]:
            said = [w["text"] for w in spoken if place["start"] <= (w["start"] + w["end"]) / 2 < place["end"]]
            rows.append({"asset": name, "shot": place["shot"], "start": place["start"], "end": place["end"], "note": place["note"], "best": place["best"],
                         "seen": set(words_of(place["note"])), "heard": [(fold(w), i) for i, w in enumerate(said)], "said": said,
                         "used_in": [clip for a, b, clip in used.get(name, []) if a < place["end"] and b > place["start"]]})
    if silent:
        limits.insert(0, f"{silent} of {total} shots have gaps in the notes. Those intervals were searched by speech alone. log-shots lists them.")
    asked = [list(dict.fromkeys(words_of(q))) for q in queries]
    vocabulary = [r["seen"] | {w for w, _ in r["heard"]} for r in rows]
    weight = {}
    for word in {w for q in asked for w in q}:
        having = sum(any(alike(word, other) for other in words) for words in vocabulary)
        weight[word] = math.log(1 + (len(rows) + 1) / (having + .5))
    found = []
    for row in rows:
        best, matched, place = 0, [], None
        for query in asked:
            got, hits, at = 0, [], None
            for word in query:
                seen = max((alike(word, w) for w in row["seen"]), default=0)
                heard, index = max(((alike(word, w) * SPOKEN, -i) for w, i in row["heard"]), default=(0, 0))
                if max(seen, heard):
                    got += weight[word] * max(seen, heard)
                    hits.append(word)
                    at = -index if heard and at is None else at
            share = got / sum(weight[w] for w in query) if query else 0
            if share > best:
                best, matched, place = share, hits, at
        if best < FITS or unused and row["used_in"]:
            continue
        around = " ".join(row["said"][max(0, (place or 0) - 6):(place or 0) + 14]) if row["said"] else ""
        found.append({"score": round(best, 2), **{k: row[k] for k in ("asset", "shot", "start", "end", "note", "best")},
                      **picture_risk(log["assets"][row["asset"]], row), "said": around, "matched": matched, "used_in": row["used_in"]})
    found.sort(key=lambda f: (-f["score"], "picture_errors" in f, not f["best"], f["end"] - f["start"], f["asset"], f["start"]))
    if len(found) > limit:
        limits.append(f"{len(found) - limit} weaker answers are left out; raise --limit to see them.")
    return {"queries": list(queries), "shots": found[:limit], "limitations": limits}
