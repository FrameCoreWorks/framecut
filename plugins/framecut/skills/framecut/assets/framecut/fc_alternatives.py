"""Several edits of one film: how different they really are, and which one wins when nobody knows whose it is.

A maker prefers the first idea and the one they explained. So alternatives get neutral labels, the reasons stay in a key the
viewer never sees, and the same set is read in two opposite orders: language models, and people, favour what comes first."""
from __future__ import annotations

import copy
import os
import random
import tempfile
from fractions import Fraction
from itertools import combinations
from pathlib import Path

from fc_core import atomic_json, confined, event_start, identifier, keys, ratio, require, span_seconds
from fc_time import source_offset, visible_clips

SAME = .6           # share of the shorter film made of the same source seconds
ORDER = .6          # share of matched pairs in order, weighted by the duration in common
CELLS = 24          # pictures on one candidate's sheet


def _shots(project, seq):
    fps, found = ratio(seq["fps"]), []
    clips = visible_clips(project, seq)
    for i, clip in enumerate(clips):
        asset = project["assets"][clip["asset"]]
        start, length = map(float, span_seconds(asset, clip, fps))
        source = asset["sha256"]
        if asset["kind"] == "image" or clip.get("freeze"):
            # A hold shows one picture. It uses none of the moving footage that follows it.
            if asset["kind"] != "image":
                source += f"@{start}"
            start, length = 0, float(clip["duration"] / fps)
        shot = {"source": source, "from": start, "to": start + length}
        # A long first or last shot can include a completely different passage at its other end.
        if asset["kind"] == "video" and not clip.get("freeze") and clip["duration"] > fps:
            if i == 0:
                shot["opening"] = {"source": source, "from": start, "to": start + float(source_offset(clip, fps, fps))}
            if i == len(clips) - 1:
                tail = source_offset(clip, clip["duration"] - fps, fps)
                shot["ending"] = {"source": source, "from": start + float(tail), "to": start + length}
        found.append(shot)
    return found


def _shared_footage(a, b):
    """Each source second counts as many times as BOTH edits use it, even across splits and overlapping trims."""
    total = min(sum(s["to"] - s["from"] for s in shots) for shots in (a, b))
    edges = [(s["source"], s[key], side, change) for side, shots in enumerate((a, b))
             for s in shots for key, change in (("from", 1), ("to", -1))]
    active = [0, 0]
    shared = last = 0.0
    for _, at, side, change in sorted(edges):
        # Both counts are zero between sources.
        shared += min(active) * (at - last)
        active[side] += change
        last = at
    return min(1.0, shared / total) if total else 0.0


def _same_shot(a, b):
    if a["source"] != b["source"]:
        return False
    common = min(a["to"], b["to"]) - max(a["from"], b["from"])
    return common > .2 or common >= min(a["to"] - a["from"], b["to"] - b["from"]) / 2


def _shared_order(a, b):
    """Compare two shared source moments in distinct shots. A flash carries less weight than a whole exchange."""
    remaining = dict(enumerate(b))
    positions = []
    for shot in a:
        match = next((i for i, other in remaining.items() if _same_shot(shot, other)), None)
        if match is not None:
            other = remaining.pop(match)
            common = min(shot["to"], other["to"]) - max(shot["from"], other["from"])
            positions.append((match, common))
    same = total = 0.
    for (i, first), (j, second) in combinations(positions, 2):
        total += first * second
        if i < j:
            same += first * second
    return round(same / total, 2) if total else None


def compare_edits(project, names):
    known = {s["id"]: s for s in project["sequences"]}
    require(len(names) >= 2 and len(set(names)) == len(names), "Name two or more different sequences")
    require(all(n in known for n in names), "Unknown sequence")
    cuts = {n: _shots(project, known[n]) for n in names}
    from fc_render import audio_events
    music = {n: {project["assets"][e["asset"]]["sha256"] for e in audio_events(project, known[n])
                 if e.get("bus") == "music"} for n in names}
    films, pairs = [], []
    for n in names:
        seq, shots = known[n], cuts[n]
        require(shots, f"{n} has no shots")
        seconds = float(seq["duration"] / ratio(seq["fps"]))
        films.append({"sequence": n, "seconds": round(seconds, 2), "shots": len(shots), "cuts_per_minute": round((len(shots) - 1) * 60 / seconds, 1)})
    for i, one in enumerate(names):
        for two in names[i + 1:]:
            a, b = cuts[one], cuts[two]
            share, order = _shared_footage(a, b), _shared_order(a, b)
            opening = _same_shot(a[0].get("opening", a[0]), b[0].get("opening", b[0]))
            ending = _same_shot(a[-1].get("ending", a[-1]), b[-1].get("ending", b[-1]))
            verdict = "different_film" if share < SAME else "another_order" if order is not None and order < ORDER else "same_film"
            pairs.append({"sequences": [one, two], "verdict": verdict, "shared_footage": round(share, 2), "shared_order": order, "same_opening": opening, "same_ending": ending,
                          "same_music": bool(music[one] & music[two])})
    alike = [p for p in pairs if p["verdict"] == "same_film" or (p["same_opening"] and p["same_ending"])]
    return {"status": "too_alike" if alike else "different", "films": films, "pairs": pairs,
            "review": "Measured on source footage and order, not on meaning. Two films with the same shots in the same order, or with the same first and last shot, are one idea with changes: "
                      "give the second another opening, another way of holding attention, or another ending." if alike else
                      "Measured on source footage and order, not on meaning. Put them side by side with blind-pack before choosing."}


def _strip(pictures, output):
    """One picture per moment, in reading order, with its time: the film at a glance."""
    from PIL import Image, ImageDraw, ImageFont
    from fc_shots import SHEET
    width, height = pictures[0][0].size
    tall = 330 if height > width else 170
    width, height, bar, gap = round(width * tall / height), tall, 20, 6
    columns = max(1, (SHEET - gap) // (width + gap))
    try:
        font = ImageFont.load_default(14)
    except TypeError:
        font = ImageFont.load_default()
    rows = -(-len(pictures) // columns)
    sheet = Image.new("RGB", (gap + min(columns, len(pictures)) * (width + gap), gap + rows * (height + bar + gap)), (24, 24, 26))
    draw = ImageDraw.Draw(sheet)
    for n, (picture, label) in enumerate(pictures):
        x, y = gap + n % columns * (width + gap), gap + n // columns * (height + bar + gap)
        draw.text((x + 1, y + 1), label, fill=(255, 214, 90), font=font)
        sheet.paste(picture.resize((width, height)), (x, y + bar))
    sheet.save(output, quality=88)


def _pick(count):
    return range(count) if count <= CELLS else sorted({round(i * (count - 1) / (CELLS - 1)) for i in range(CELLS)})


def _draw_sequence(project, root, name, output):
    from fc_board import composed_frame
    from fc_render import compile_project
    seq = next((s for s in project["sequences"] if s["id"] == name), None)
    require(seq is not None and seq["clips"], f"Unknown or empty sequence: {name}")
    small = copy.deepcopy(project)
    chosen = next((d for d in small["deliverables"] if d["sequence"] == name), None)
    if chosen is None:
        probe = project["assets"][seq["clips"][0]["asset"]]["probe"]
        chosen = {"id": "blind", "sequence": name, "width": probe["width"], "height": probe["height"]}
    scale = 480 / max(chosen["width"], chosen["height"])
    chosen.update({k: max(64, round(chosen[k] * scale / 2) * 2) for k in ("width", "height")})
    small["deliverables"] = [chosen]
    plan, fps = compile_project(small, root, chosen["id"]), ratio(seq["fps"])
    clips = visible_clips(project, seq)
    pictures = []
    for i in _pick(len(clips)):
        c = clips[i]
        pictures.append((composed_frame(small, root, plan, c["start"] + c["duration"] // 2), f"{float(c['start'] / fps):.1f} s, lasts {float(c['duration'] / fps):.1f}"))
    _strip(pictures, output)
    seconds = float(seq["duration"] / fps)
    count = "1 shot" if len(clips) == 1 else f"{len(clips)} shots"
    lines = [f"Length {seconds:.1f} s, {count}. One picture from the middle of each shot" + (f" ({CELLS} of {len(clips)})." if len(clips) > CELLS else ".")]
    words = {"music": "Music", "sfx": "An effect", "dialogue": "A voice or recorded sound"}
    for e in sorted(seq.get("audio", []), key=lambda e: event_start(e, seq)):
        if not e.get("mute"):
            at = event_start(e, seq)
            lines.append(f"{words[e.get('bus', 'dialogue')]} from {float(at / fps):.1f} to {float((at + e['duration']) / fps):.1f} s.")
    # An insert leaves the underlying sound running. Count a crossfade only once.
    live = end = 0
    for c in seq["clips"]:
        if not c.get("mute") and not c.get("freeze") and project["assets"][c["asset"]]["probe"].get("has_audio"):
            live += c["duration"] - max(0, end - c["start"])
            end = c["start"] + c["duration"]
    lines.append(f"The shots' own sound plays for {float(live / fps):.1f} s." if live else "The shots' own sound is off.")
    for t in sorted(seq.get("texts", []), key=lambda t: event_start(t, seq)):
        lines.append(f"On screen at {float(event_start(t, seq) / fps):.1f} s: {t['text']}")
    return lines


def _draw_file(root, relative, label, pack):
    from PIL import Image
    from fc_media import ffmpeg, probe
    source = confined(root, relative, True)
    info = probe(source)
    if info["kind"] == "image":
        with Image.open(source) as picture:
            picture.convert("RGB").save(pack / f"{label}.jpg", quality=90)
        return ["A picture."]
    if info["kind"] == "audio":
        ffmpeg(["-i", str(source), "-vn", "-map_metadata", "-1", "-c:a", "pcm_s16le", str(pack / f"{label}.wav")], 600)
        return [f"A sound, {float(info['duration']):.1f} s."]
    seconds = float(info["duration"])
    step = max(.5, seconds / CELLS)
    with tempfile.TemporaryDirectory(prefix=".framecut-blind-", dir=root) as tmp:
        ffmpeg(["-i", str(source), "-an", "-vf", f"fps=1/{step:.4f}:start_time=0:round=down,scale=480:480:force_original_aspect_ratio=decrease", str(Path(tmp) / "%04d.png")], 900)
        pictures = []
        for i, path in enumerate(sorted(Path(tmp).glob("*.png"))[:CELLS]):
            with Image.open(path) as picture:
                pictures.append((picture.convert("RGB"), f"{i * step:.1f} s"))
        _strip(pictures, pack / f"{label}.jpg")
    ffmpeg(["-i", str(source), "-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-map_metadata", "-1", str(pack / f"{label}{source.suffix.lower()}")], 600)
    return [f"Length {seconds:.1f} s. A picture every {step:.1f} s; the film itself is {label}{source.suffix.lower()}."]


BALLOT = """# Reading order {number}

{viewer}You do not know who made these, and nobody will tell you which one is preferred. Take them in this order: {order}.
Finish one before opening the next. Answer as that viewer, not as an editor.

For each: say in one sentence what it was about; the moment you would stop watching, or "never"; the one thing you still remember.
Then rank them. {question}
Say so when two feel like the same film.

Return JSON: {{"order": {number}, "answers": [{{"label": "{first}", "understood": "...", "stops_at": "...", "remembers": "...", "rank": 1}}, ...]}}
Ranks run from 1 (best) with no ties, one answer for every letter.

"""


def blind_pack(project, root, spec, out_relative, seed=None):
    keys(spec, ("question", "viewer", "items"), ("items",))
    items = spec["items"]
    require(isinstance(items, list) and 2 <= len(items) <= 6, "A blind look needs 2 to 6 items")
    for item in items:
        keys(item, ("id", "text", "sequence", "file", "intent"), ("id",))
        identifier(item["id"])
        require(sum(k in item for k in ("text", "sequence", "file")) == 1, f"{item['id']}: give exactly one of text, sequence or file")
        require(all(isinstance(item[k], str) and 0 < len(item[k]) <= 4000 for k in item), f"{item['id']}: fields are texts of at most 4000 characters")
    require(len({i["id"] for i in items}) == len(items), "Item IDs repeat")
    for field in ("question", "viewer"):
        require(isinstance(spec.get(field, ""), str) and len(spec.get(field, "")) <= 1000, f"{field} is a short text")
    output = confined(root, out_relative)
    require(not output.exists(), "The blind folder exists; choose a new one")
    output.parent.mkdir(parents=True, exist_ok=True)
    dice = random.Random(seed) if seed is not None else random.SystemRandom()
    shuffled = items[:]
    dice.shuffle(shuffled)
    labels = dict(zip("ABCDEF", shuffled))
    order = list(labels)
    with tempfile.TemporaryDirectory(prefix=".framecut-blind-", dir=output.parent) as tmp:
        folder = Path(tmp) / "blind"
        pack = folder / "pack"
        pack.mkdir(parents=True)
        for label, item in labels.items():
            lines = [item["text"]] if "text" in item else _draw_sequence(project, root, item["sequence"], pack / f"{label}.jpg") if "sequence" in item else _draw_file(root, item["file"], label, pack)
            (pack / f"{label}.md").write_text(f"# {label}\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
        orders = [order, order[::-1]]
        for n, letters in enumerate(orders, 1):
            viewer = f"You are {spec['viewer']}. " if spec.get("viewer") else ""
            (pack / f"ballot-{n}.md").write_text(BALLOT.format(number=n, viewer=viewer, order=", ".join(letters), first=letters[0],
                                                               question=spec.get("question") or "Which one would you watch to the end and show to someone?"), encoding="utf-8")
        atomic_json(folder / "key.json", {"schema_version": 1, "labels": {k: v["id"] for k, v in labels.items()}, "intents": {i["id"]: i["intent"] for i in items if "intent" in i}, "orders": orders})
        require(not output.exists(), "The blind folder was created concurrently")
        os.rename(folder, output)
    return {"status": "pack_ready", "give_the_viewer": f"{out_relative}/pack", "keep_from_the_viewer": f"{out_relative}/key.json", "ballots": [f"{out_relative}/pack/ballot-{n}.md" for n in (1, 2)],
            "next": ("Sequence sheets show stills. Use a video file to judge movement or hear the cut. " if any("sequence" in i for i in items) else "")
                    + "Give only the pack folder to each independent viewer, one ballot each. Use agents only if the user asked for a team. "
                      "Keep self-checks out of the ballots. Save each viewer's answer as JSON, then run blind-result."}


def blind_result(key, ballots):
    labels, orders = key["labels"], key["orders"]
    require(ballots, "Give at least one ballot")
    ranks, notes = {k: [] for k in labels}, {k: [] for k in labels}
    firsts, winners, used = [], [], set()
    for ballot in ballots:
        require(isinstance(ballot, dict) and ballot.get("order") in range(1, len(orders) + 1), "A ballot names its reading order")
        answers = ballot.get("answers")
        require(isinstance(answers, list) and all(isinstance(a, dict) for a in answers) and sorted(str(a.get("label")) for a in answers) == sorted(labels), "A ballot answers for every letter once")
        require(sorted(a.get("rank") if type(a.get("rank")) is int else 0 for a in answers) == list(range(1, len(labels) + 1)), "Ranks run from 1 with no ties")
        for a in answers:
            ranks[a["label"]].append(a["rank"])
            notes[a["label"]].append({k: str(a.get(k, ""))[:1000] for k in ("understood", "stops_at", "remembers")})
        used.add(ballot["order"])
        winners.append(min(answers, key=lambda a: a["rank"])["label"])
        firsts.append(orders[ballot["order"] - 1][0])
    items = sorted(({"id": labels[k], "label": k, "mean_rank": round(float(Fraction(sum(ranks[k]), len(ranks[k]))), 2), "ranks": ranks[k], "intended": key.get("intents", {}).get(labels[k]),
                     **{f: [n[f] for n in notes[k]] for f in ("understood", "stops_at", "remembers")}} for k in labels), key=lambda i: i["mean_rank"])
    agreed = len(set(winners)) == 1
    if len(used) < 2:
        note = "Read in one order only: the position may have decided. Have the other ballot answered too."
    elif not agreed and winners == firsts:
        note = "Whatever was read first won each time, so this says nothing about the films."
    elif not agreed:
        note = "The viewers disagree. Look at what each understood and remembered; that usually says more than the rank."
    else:
        note = "The same one won in both orders. Read what was understood against what was intended before trusting it: a favourite that is misunderstood still needs work."
    clear = agreed and len(used) > 1
    return {"status": "winner" if clear else "no_clear_winner", "winner": labels[winners[0]] if clear else None, "ballots": len(ballots), "items": items, "note": note,
            "review": "A few viewers, not a measurement of the audience. The person who ordered the film decides."}
