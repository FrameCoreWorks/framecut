"""How a cut reads, measured: what an editor would send back about a film whose file is technically fine.

The numbers come from the project (lengths, what repeats, how long nothing changes, where the sound stops). With pictures,
every join is also seen from both sides: how much changes, and where the movement is before and after it. Rhythm and choice
are judgements; this says where to look and never whether the film is good."""
from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from statistics import median

from fc_core import FrameCutError, confined, event_start, file_hash, pace, ratio, read_json, require, span_seconds
from fc_time import covers_picture, source_offset, timeline_offset, visible_clips

SHORT_FILM = 90                 # seconds; up to here the film is measured as a short
INTENTS = ("interview", "event", "tutorial", "family", "ad", "documentary", "music")
# Seconds without a change of picture, text or camera, and seconds before the first change. Working limits, not norms.
LIMITS = {"short": {"hold": 4.0, "opening": 3.0, "silence": 1.0}, "long": {"hold": 12.0, "opening": 10.0, "silence": 3.0}}
TALKING = 2                     # a shot that is mostly speech may hold this many times longer
REPEAT = 1.0                    # seconds of the same source shown twice
EVEN_RUN = 7                    # shots in a row within EVEN of one length
EVEN = .1
READ_LEAD, READ_CHARS = .5, 17  # time to notice a text, then characters per second
SILENT_DB = -60               # a clip whose loudest sample stays below this has no sound worth the name
PICTURE = 320                   # long side of the pictures that are compared
JUMP, ALIKE = .4, .12           # `relit` distance: below JUMP across a join is one framing, below ALIKE is the same picture
NEW_SIZE = 1.15                 # a piece this much closer than the one before is another shot size, not a jump
MAX_JOINS = 240


def _framing(clip):
    return clip.get("crop"), clip.get("fit"), {k: [p["value"] for p in v] for k, v in clip.get("keyframes", {}).items() if k not in ("opacity", "gain_db")}


def _seconds(frames, fps):
    return round(float(frames / fps), 2)


def _talks(project, clip, fps, sources):
    from fc_captions import WordTimes
    name = clip["asset"]
    if clip.get("mute"):
        return False
    if name not in sources:
        sources[name] = WordTimes([w for w in project["analyses"].get(name, {}).get("words", []) if w.get("start") is not None])
    if not sources[name].units:
        return False
    start, length = map(float, span_seconds(project["assets"][name], clip, fps))
    spoken = sum(max(0, min(w["end"], start + length) - max(w["start"], start)) for w, _ in sources[name].near(start, start + length))
    return spoken > length / 2


def _uncovered(spans, total):
    gaps, end = [], 0
    for a, b in sorted(spans):
        if a > end:
            gaps.append((end, a))
        end = max(end, b)
    return gaps + ([(end, total)] if end < total else [])


def _reading_seconds(event):
    return READ_LEAD + len("".join(event["text"].split())) / READ_CHARS


def measure(project, seq, kind, quiet=(), check_lengths=True):
    fps, total = ratio(seq["fps"]), seq["duration"]
    clips = visible_clips(project, seq)
    assets = project["assets"]
    require(clips, "The sequence has no shots")
    limit = LIMITS[kind]
    findings = []

    def report(code, message, clips=()):
        findings.append({"code": code, "clips": list(clips), "message": message})

    def stands(a, b):
        """The second clip only continues the first one: same moment, same framing."""
        if a["asset"] != b["asset"] or b.get("transition") or _framing(a) != _framing(b) or a.get("effects") != b.get("effects") or a["start"] + a["duration"] != b["start"]:
            return False
        if assets[a["asset"]]["kind"] == "image":
            return True
        (start, length), (again, _) = span_seconds(assets[a["asset"]], a, fps), span_seconds(assets[b["asset"]], b, fps)
        return bool(a.get("freeze")) == bool(b.get("freeze")) and abs(start + length - again) * fps < 1

    # A shot is what the viewer sees as one: a cut that changes nothing does not start a new one.
    shots = []
    for clip in clips:
        if shots and stands(shots[-1]["clips"][-1], clip):
            report("cut_changes_nothing", f"{shots[-1]['clips'][-1]['id']} and {clip['id']} are one unbroken shot: join them, or make the second a different size, moment or place", [shots[-1]["clips"][-1]["id"], clip["id"]])
            shots[-1]["clips"].append(clip)
        else:
            shots.append({"at": clip["start"] + (clip.get("transition", 0) // 2 if shots else 0), "clips": [clip]})
    for shot, after in zip(shots, [*shots[1:], {"at": total}]):
        shot["end"] = after["at"]
    lengths = [s["end"] - s["at"] for s in shots]

    # Changes a viewer notices: a new shot, text or an overlay coming or going. A camera move or a retimed shot keeps the picture alive.
    laid = [(event_start(e, seq), event_start(e, seq) + e["duration"]) for lane in ("overlays", "texts") for e in seq.get(lane, [])]
    changes = sorted({s["at"] for s in shots} | {f for pair in laid for f in pair if f < total} | {total})
    first = next((c for c in changes if c > 0), total)
    if check_lengths and _seconds(first, fps) > limit["opening"] and total > first:
        report("slow_opening", f"The first edit or change of text or overlay is at {_seconds(first, fps)} s. Check what happens inside the opening shot before trimming it.", [clips[0]["id"]])
    intervals = zip(changes, changes[1:]) if check_lengths else ()
    sources = {}
    for a, b in intervals:
        if (b - a) / fps <= limit["hold"]:
            continue
        shot = next((s for s in reversed(shots) if s["at"] <= a), shots[0])
        moving = any(len({p["value"] for p in track}) > 1 for c in shot["clips"] for k, track in c.get("keyframes", {}).items() if k != "gain_db")
        if moving or (a == 0 and any(f["code"] == "slow_opening" for f in findings)):
            continue
        if (b - a) / fps > limit["hold"] * TALKING or not any(_talks(project, c, fps, sources) for c in shot["clips"]):
            report("long_hold", f"{shot['clips'][0]['id']} holds for {_seconds(b - a, fps)} s ({_seconds(a, fps)}–{_seconds(b, fps)} s). Compare leaving at the end of the action with staying for the response.", [shot["clips"][0]["id"]])

    seen = []
    for e in [*clips, *(o for o in seq.get("overlays", []) if not covers_picture(o))]:
        if assets[e["asset"]]["kind"] == "video" and not e.get("freeze"):
            start, length = map(float, span_seconds(assets[e["asset"]], e, fps))
            seen.append((e, assets[e["asset"]]["sha256"], start, start + length))
    for i, (a, source, start, end) in enumerate(seen):
        for b, other, again, stop in seen[i + 1:]:
            shared = min(end, stop) - max(start, again)
            if source == other and shared > REPEAT:
                report("repeated_footage", f"{a['id']} and {b['id']} show the same {shared:.1f} s of {a['asset']} ({max(start, again):.2f}-{min(end, stop):.2f} s): take another moment, or make the return mean something", [a["id"], b["id"]])

    run = 0
    for i in range(1, len(lengths) + 1):
        if i == len(lengths) or abs(lengths[i] - lengths[run]) > max(1, EVEN * lengths[run]):
            if i - run >= EVEN_RUN:
                report("even_rhythm", f"{i - run} shots in a row last about {_seconds(lengths[run], fps)} s; vary them by what each shot needs, unless the sameness is the idea", [shots[k]["clips"][0]["id"] for k in range(run, i)])
            run = i

    live = [c for c in seq["clips"] if assets[c["asset"]]["probe"].get("has_audio") and assets[c["asset"]]["kind"] == "video" and not c.get("mute") and not c.get("freeze") and c["id"] not in quiet]
    laid_sound = [(event_start(e, seq), event_start(e, seq) + e["duration"]) for e in seq.get("audio", []) if not e.get("mute") and e["id"] not in quiet]
    sounding = [(c["start"], c["start"] + c["duration"]) for c in live] + laid_sound
    silent = [(a, b) for a, b in _uncovered(sounding, total) if (b - a) / fps > limit["silence"]]
    if not sounding:
        report("no_sound", f"No active recording, score or effect peaks above {SILENT_DB} dB. Check the mix unless silence is intended.")
    elif silent:
        report("silent_stretch", "Nothing sounds at " + ", ".join(f"{float(a / fps):.2f}-{float(b / fps):.2f} s" for a, b in silent[:8]) + ": carry room tone, music or an effect through, unless the silence is the idea")
    joins = [s["at"] for s in shots[1:]]
    carried = [j for j in joins if any(a < j < b for a, b in sounding)]
    if len(joins) >= 4 and live and not carried:
        report("sound_stops_at_every_cut", f"The sound changes exactly on all {len(joins)} cuts: let a sound start before its picture or run on after it, and lay one sound under the whole scene")

    for e in seq.get("texts", []):
        need = _reading_seconds(e)
        if e["duration"] / fps < need - .05:
            report("text_too_short", f"{e['id']} is on screen for {_seconds(e['duration'], fps)} s and needs about {need:.1f} s to be read", [e["id"]])

    used = {e["asset"] for lane in ("clips", "overlays", "audio") for e in seq.get(lane, [])}
    ordered = sorted(lengths)
    return {"format": kind, "seconds": _seconds(total, fps), "shots": len(shots), "cuts_per_minute": round(float(len(joins) * 60 * fps / total), 1),
            "median_shot_seconds": round(float(median(ordered) / fps), 2), "shortest_shot_seconds": _seconds(ordered[0], fps), "longest_shot_seconds": _seconds(ordered[-1], fps),
            "first_change_seconds": _seconds(first, fps), "cuts_with_sound_running_across": len(carried),
            "shot_seconds": [_seconds(n, fps) for n in lengths], "unused_assets": sorted(set(assets) - used), "findings": findings}, shots


def quiet_clips(project, root, seq):
    """Camera and independent events below the threshold before summing and mastering."""
    from fc_audio import audio_input
    from fc_media import run
    from fc_render import audio_events, dialogue_spans, event_audio
    fps, assets = ratio(seq["fps"]), project["assets"]
    live = audio_events(project, seq)
    independent = {e["id"] for e in seq.get("audio", [])}
    dialogue = dialogue_spans(project, seq, live) if any(e.get("bus") == "music" for e in live) else []

    def inputs(clip):
        asset = assets[clip["asset"]]
        if clip.get("speed_curve"):
            # A ramp needs a separate varispeed render. Check its complete recording here.
            opened, stream, filters = audio_input(root, asset, *span_seconds(asset, clip, fps), 48000)
            filters.append(f"volume={clip.get('gain_db', 0)}dB")
        else:
            opened, stream, filters, _, _ = event_audio(root, asset, clip, seq, fps, clip["id"] in independent, dialogue)
        return tuple(opened), stream, ",".join(filters)

    # Repeated placements with identical input, trim and gain need only one measurement.
    events = {}
    for clip in live:
        events.setdefault(inputs(clip), []).append(clip)

    def groups():
        group, size, frames = [], 0, 0
        for key, placements in events.items():
            weight = sum(map(len, key[0])) + len(key[2]) + 120
            duration = placements[0]["duration"]
            # Bound open files and argument length. Long recordings keep their own time budget.
            if group and (len(group) == 12 or size + weight > 24000 or frames + duration > 180 * fps):
                yield group
                group, size, frames = [], 0, 0
            group.append(key)
            size += weight
            frames += duration
        if group:
            yield group

    def peaks(group):
        command = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "info"]
        if len(group) == 1:
            opened, stream, filters = group[0]
            _, log = run([*command, *opened, "-map", f"0:{stream}", "-af", filters + ",volumedetect", "-f", "null", "-"], 120)
            found = re.search(r"max_volume: (-?[\d.]+|-inf) dB", log)
            return [group[0]] if found and float(found.group(1)) < SILENT_DB else []
        graph, maps = [], []
        for i, (opened, stream, filters) in enumerate(group):
            command.extend(opened)
            graph.append(f"[{i}:{stream}]{filters},volumedetect@peak{i}[a{i}]")
            maps.extend(["-map", f"[a{i}]"])
        _, log = run([*command, "-filter_complex_threads", "1", "-filter_complex", ";".join(graph), *maps, "-f", "null", "-"], 120)
        levels = {int(i): float(v) for i, v in re.findall(r"volumedetect@peak(\d+)\b[^\r\n]*max_volume: (-?[\d.]+|-inf) dB", log)}
        # Log formats vary. Never assign a peak by the order in which streams finished.
        quiet = [key for i, key in enumerate(group) if i in levels and levels[i] < SILENT_DB]
        for i, key in enumerate(group):
            if i not in levels:
                quiet.extend(peaks([key]))
        return quiet

    with ThreadPoolExecutor(2) as pool:
        return {e["id"] for quiet in pool.map(peaks, groups()) for key in quiet for e in events[key]}


class View:
    """One small delivered picture, compared with its level and contrast evened out so that light alone is not a difference."""
    def __init__(self, picture):
        from PIL import Image, ImageStat
        self.picture = picture
        self.tiny = picture.resize((64, 64), Image.Resampling.BOX)
        self.grey = self.tiny.convert("L")
        stat = ImageStat.Stat(self.grey)
        self.light, contrast = stat.mean[0], stat.stddev[0]
        gain = 40 / max(contrast, 3)
        self.even = self.grey.point([max(0, min(255, round(128 + (v - self.light) * gain))) for v in range(256)])

    def unlike(self, other):
        from fc_shots import mean_difference
        return mean_difference(self.even, other.even) / 45


def _movement(a, b):
    """(amount, [x, y] of its centre in the frame or None): where something moves between two pictures."""
    from PIL import ImageChops
    values = list(ImageChops.difference(a.grey, b.grey).tobytes())
    amount = sum(values) / len(values)
    level = sorted(values)[len(values) // 2]             # what the whole frame does (a camera move) is not a place to look
    weights = [max(0, v - level - 6) for v in values]
    mass = sum(weights)
    if mass < 60:
        return round(amount, 2), None
    side = a.grey.width
    return round(amount, 2), [round(sum(w * (i % side + .5) for i, w in enumerate(weights)) / mass / side, 2),
                              round(sum(w * (i // side + .5) for i, w in enumerate(weights)) / mass / side, 2)]


def _closer(out, into, delivery, assets):
    """How much closer one piece of a take is than the piece before it, by framing alone; 1 when they were recorded in different sizes."""
    from fc_picture import effective_event, geometry
    from fc_punch import visible
    (width, height), other = geometry(assets[out["asset"]]), geometry(assets[into["asset"]])
    if (width, height) != other:
        return 1
    one, two = (effective_event(c, delivery) for c in (out, into))
    if one.get("fit") != two.get("fit") and delivery.get("fit", "contain") != "cover" and abs(width / height - delivery["width"] / delivery["height"]) > .02:
        return 1
    sizes = [visible(width / height, e.get("crop", [0, 0, 1, 1]), delivery["width"] / delivery["height"])[3] / (e.get("scale", 1) * e.get("zoom", 1)) for e in (one, two)]
    return max(sizes) / min(sizes)


def look_at_joins(project, root, seq, shots):
    """Both sides of every join as the viewer gets them, plus the pictures for the sheet."""
    from fc_picture import clip_samples, geometry
    fps, assets = ratio(seq["fps"]), project["assets"]
    delivery = next((d for d in project["deliverables"] if d["sequence"] == seq["id"]), None)
    if delivery is None:
        width, height = geometry(assets[shots[0]["clips"][0]["asset"]])
        delivery = {"width": width, "height": height}
    small = PICTURE / max(delivery["width"], delivery["height"])
    delivery = {**delivery, "width": max(2, round(delivery["width"] * small)), "height": max(2, round(delivery["height"] * small))}
    step = max(1, round(float(fps) * .12))
    wanted, pairs = {}, []
    originals = {e["id"]: e for e in [*seq["clips"], *seq.get("overlays", [])]}
    for shot, after in zip(shots, [*shots[1:], None]):
        head, tail = shot["clips"][0], shot["clips"][-1]
        first = min(head.get("transition", 0), head["duration"] - 1)
        last = max(0, tail["duration"] - 1 - (after["clips"][0].get("transition", 0) if after else 0))
        ends = {"in": (head, first), "in_next": (head, min(head["duration"] - 1, first + step)), "out_before": (tail, max(0, last - step)), "out": (tail, last)}
        # A shot can return after a cutaway. Decode on its original clock, including framing, grain and masks.
        pair = {}
        for side, (clip, f) in ends.items():
            original = originals[clip["id"]]
            key = clip["id"], clip["start"] + f - event_start(original, seq)
            pair[side] = key
            wanted.setdefault(clip["id"], set()).add(key[1])
        pairs.append(pair)

    def look(name):
        original, frames = originals[name], sorted(wanted[name])
        images = clip_samples(root, assets[original["asset"]], original, delivery, fps, frames, 120)
        return [((name, frame), View(image.convert("RGB"))) for frame, image in zip(frames, images)]

    with ThreadPoolExecutor(4) as pool:
        views = dict(pair for group in pool.map(look, wanted) for pair in group)
    shown = [{k: views[v] for k, v in pair.items()} for pair in pairs]
    findings, joins = [], []
    for n, (shot, after) in enumerate(zip(shots, shots[1:])):
        a, b = shown[n], shown[n + 1]
        out, into = shot["clips"][-1], after["clips"][0]
        moves, looks = _movement(a["out_before"], a["out"])
        starts, catches = _movement(b["in"], b["in_next"])
        distance = a["out"].unlike(b["in"])
        kind = into.get("transition_style", "dissolve") if into.get("transition") else "cut"
        joins.append({"from": out["id"], "to": into["id"], "kind": kind, "seconds": _seconds(after["at"], fps), "difference": round(distance, 2),
                      "light_change": round(b["in"].light - a["out"].light), "motion_before": moves, "motion_before_at": looks, "motion_after": starts, "motion_after_at": catches,
                      "eye_travel": round(math.dist(looks, catches), 2) if looks and catches else None})
        if kind == "cut" and distance < JUMP and _closer(out, into, delivery, assets) >= NEW_SIZE:
            joins[-1]["note"] = "new_size"          # a punch-in: the same place, but plainly another shot
        elif kind == "cut" and distance < JUMP:
            joins[-1]["note"] = "jump_cut"
            findings.append({"code": "jump_cut", "clips": [out["id"], into["id"]],
                             "message": f"{out['id']} to {into['id']} at {_seconds(after['at'], fps)} s keeps almost the same framing, so the picture jumps: change the size clearly (plan-punch-in does it for a face), cut away in between, or make the jumps a style used throughout"})
    for i, a in enumerate(shown):
        for k in range(i + 2, len(shown)):
            if shots[i]["clips"][0]["id"] == shots[k]["clips"][0]["id"]:
                continue  # Two stretches of the same shot with a cutaway between them.
            if min(a[x].unlike(shown[k][y]) for x in ("in", "out") for y in ("in", "out")) < ALIKE:
                one, two = shots[i]["clips"][0]["id"], shots[k]["clips"][0]["id"]
                findings.append({"code": "looks_the_same", "clips": [one, two], "message": f"{one} and {two} look like the same picture to a viewer: keep the better one, or let the return mean something"})
    return joins, findings, [(shown[n]["out"].picture, shown[n + 1]["in"].picture, joins[n]) for n in range(len(joins))]


BURST = 12                      # frames in which a blink is over, at 30 a second and slower
EYE_BATCH = 48                 # each picture also makes two 640 square inputs for the face detector


def closed_eyes(project, root, seq, shots, python=None, timeout=600):
    """Shots that begin or end on closed eyes, with how many frames further in they are open again."""
    from itertools import islice
    from fc_expression import OPEN, look_closer
    from fc_faces import find_faces, source_pictures
    from fc_punch import _covered
    fps, edges = ratio(seq["fps"]), []
    for n, shot in enumerate(shots):
        head, tail = shot["clips"][0], shot["clips"][-1]
        after = shots[n + 1]["clips"][0] if n + 1 < len(shots) else {}
        for edge, clip, frame, soft in (("first", head, 0, head.get("transition")), ("last", tail, tail["duration"] - 1, after.get("transition"))):
            if not soft and project["assets"][clip["asset"]]["kind"] == "video" and not clip.get("freeze") and not clip.get("speed_curve") and (covers_picture(clip) or not _covered(seq, clip["start"] + frame)):
                edges.append((edge, clip))

    def frames(edge, clip, count):
        """The first `count` frames of a clip, or its last ones, from the edge inwards."""
        start, length = map(float, span_seconds(project["assets"][clip["asset"]], clip, fps))
        one = length / clip["duration"]
        count = min(count, clip["duration"])
        seen = source_pictures(root, project["assets"][clip["asset"]], start if edge == "first" else start + length - count * one, count * one, 1 / one, 960, timeout)
        return [p for _, p in (seen if edge == "first" else reversed(seen))]

    def eyes(pictures):
        found = find_faces(pictures, python, timeout)
        return [row[0] if row else {"shut": None} for row in look_closer(pictures, [f[:1] for f in found], python, timeout)]

    def inspect(pool, wanted, count):
        # A long cut can have 480 ends. Release the 960 px pictures before opening the next group.
        per_group = max(1, EYE_BATCH // count)
        for start in range(0, len(wanted), per_group):
            group = wanted[start:start + per_group]
            pictures = list(pool.map(lambda e: frames(*e, count), group))
            readings = iter(eyes([p for row in pictures for p in row]))
            sizes = list(map(len, pictures))
            del pictures
            for edge, size in zip(group, sizes):
                yield edge, list(islice(readings, size))

    with ThreadPoolExecutor(3) as pool:
        closed = [e for e, row in inspect(pool, edges, 1) if row and row[0]["shut"]]
        closer = list(inspect(pool, closed, round(BURST * pace(fps)) + 1))
    findings = []
    for (edge, clip), row in closer:
        later = next((n for n, seen in enumerate(row) if seen["shut"] is False and seen["lids"] < OPEN), None)
        way = f"{'start' if edge == 'first' else 'end'} it {later} frame{'s' if later > 1 else ''} {'later' if edge == 'first' else 'earlier'}, if no word is lost" if later else "choose another moment, or lay a picture over it"
        findings.append({"code": "eyes_closed_at_cut", "clips": [clip["id"]], "edge": edge, "open_after_frames": later,
                         "message": f"{clip['id']} {'begins' if edge == 'first' else 'ends'} on closed or lowered eyes: {way}"})
    return findings


def draw_joins(pairs, output):
    """Contact sheets of the joins: the last picture before each cut beside the first one after it, with where the movement is."""
    from PIL import Image, ImageDraw, ImageFont
    from fc_shots import SHEET
    width, height = pairs[0][0].size
    tall = 240 if height > width else 150
    width, height = round(width * tall / height), tall
    bar, gap = 20, 8
    cell = 2 * width + 2
    columns = max(1, (SHEET - gap) // (cell + gap))
    rows = max(1, (SHEET - gap) // (height + bar + gap))
    try:
        font = ImageFont.load_default(14)
    except TypeError:
        font = ImageFont.load_default()
    made = []
    for page in range(0, len(pairs), columns * rows):
        part = pairs[page:page + columns * rows]
        used = min(columns, len(part))
        sheet = Image.new("RGB", (gap + used * (cell + gap), gap + math.ceil(len(part) / columns) * (height + bar + gap)), (24, 24, 26))
        draw = ImageDraw.Draw(sheet)
        for n, (out, into, join) in enumerate(part):
            x, y = gap + n % columns * (cell + gap), gap + n // columns * (height + bar + gap)
            draw.text((x + 1, y + 1), f"{join['seconds']:.2f} s {join['from'][:12]} > {join['to'][:12]}" + (f"  {join['note']}" if "note" in join else ""),
                      fill=(255, 120, 90) if "note" in join else (255, 214, 90), font=font)
            for left, picture, spot in ((x, out, join["motion_before_at"]), (x + width + 2, into, join["motion_after_at"])):
                sheet.paste(picture.resize((width, height)), (left, y + bar))
                if spot:
                    cx, cy = left + spot[0] * width, y + bar + spot[1] * height
                    draw.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), outline=(0, 0, 0), width=4)
                    draw.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), outline=(80, 255, 160), width=2)
        name = output if not page else output.with_name(f"{output.stem}-{page // (columns * rows) + 1:02d}{output.suffix}")
        require(not name.exists(), "The sheet exists; choose a new name")
        sheet.save(name, quality=88)
        made.append(name)
    return made


def picture_damage(project, seq, root, folder):
    """Map the decoder's source intervals to the frames still exposed in this edit."""
    require(confined(root, folder).is_dir(), 'Use the folder from analyze --asset all for --analysis')
    fps, findings, checked, limits = ratio(seq['fps']), [], {}, set()
    for clip in visible_clips(project, seq, include_insets=True):
        name = clip['asset']
        asset = project['assets'][name]
        if asset['kind'] != 'video':
            continue
        if name not in checked:
            path = confined(root, f'{folder}/{name}/analysis.json')
            proof = confined(root, f'{folder}/{name}/.reuse.json')
            data = read_json(path) if path.is_file() else {}
            if proof.is_file() and path.is_file():
                saved = read_json(proof)
                files = saved.get('files') if isinstance(saved, dict) else None
                if not isinstance(files, dict) or files.get('analysis.json') != file_hash(path):
                    data = {}
            if not isinstance(data, dict) or data.get('source_hash') != asset['sha256'] or 'picture_errors' not in data:
                limits.add(f'{name}: no matching decoder report. Run analyze --asset all into a fresh folder.')
                checked[name] = None
            else:
                checked[name] = data['analyzed_seconds'], data['picture_errors']
        if checked[name] is None:
            continue
        inspected, windows = checked[name]
        source, length = span_seconds(asset, clip, fps)
        if float(source + length) > inspected + .001 or float(source) >= inspected:
            limits.add(f'{name}: picture errors were only checked up to {inspected:g} s. Extend --max-seconds.')
        for window in windows:
            low, high = (Fraction(str(window[k])) for k in ('start', 'end'))
            if clip.get('freeze'):
                if not low <= source < high:
                    continue
                a, b = 0, clip['duration']
            else:
                if high <= source or low >= source + length:
                    continue
                # A speed curve's inverse is bisected. Discard sub-nanoframe error at an exact boundary.
                a = math.floor(round(timeline_offset(clip, max(0, low - source), fps), 9))
                b = math.ceil(round(timeline_offset(clip, min(length, high - source), fps), 9))
            a, b = clip['start'] + a, clip['start'] + b
            at, end = round(float(a / fps), 3), round(float(b / fps), 3)
            findings.append({'code': 'picture_decode_error', 'clips': [clip['id']], 'asset': name, 'at_seconds': at,
                             'timeline_frames': [a, b], 'source_seconds': [window['start'], window['end']], 'until': window['until'],
                             'message': f"{clip['id']} may show damaged pictures at {at:g}–{end:g} s of this edit "
                                        f"({name} source {window['start']:g}–{window['end']:g} s). Inspect both edges, cover with a cutaway if needed and check the sound."})
    return findings, sorted(limits)


def _review_point(project, seq, intent, shots, joins, quiet):
    """One place to try an alternative. Separate what the timeline tells us from what still needs a viewing."""
    fps = ratio(seq["fps"])
    sounds = [e for e in [*seq["clips"], *seq.get("audio", [])] if e["id"] not in quiet
              and not e.get("mute") and not e.get("freeze") and project["assets"][e["asset"]]["probe"].get("has_audio")]
    dialogue = [(e, event_start(e, seq)) for e in sounds if e.get("bus", "dialogue") == "dialogue"]

    def point(at, observation, trial):
        return {"at_seconds": round(float(at), 3), "observation": observation, "try": trial}

    def shot_at(s, trial):
        tail = s["clips"][-1]
        end = min(s["end"], tail["start"] + tail["duration"])
        return point(s["at"] / fps, f"{s['clips'][0]['id']} holds for {_seconds(end - s['at'], fps)} s.", trial)

    if intent == "interview":
        if not dialogue:
            return shot_at(shots[0], "If we should hear this exchange, check the microphone and mute settings. Otherwise test whether the looks alone carry it.")

        def source_at(event, start, frame):
            asset = project["assets"][event["asset"]]
            return span_seconds(asset, event, fps)[0] + source_offset(event, frame - start, fps)

        reveal = None
        for before, shot in zip(shots, shots[1:]):
            at, picture = shot["at"], shot["clips"][0]
            for sound, start in dialogue:
                if not start < at < start + sound["duration"]:
                    continue
                if sound["id"] == picture["id"]:
                    # A return to the speaker after an opening insert can precede the actual reaction shot.
                    if reveal is None:
                        reveal = point(at / fps, f"Dialogue track {sound['id']} is already playing at the cut from {before['clips'][-1]['id']} to {picture['id']}.",
                                       "Compare seeing the speaker on the first word with waiting until the end of the line. When do we need to see who is speaking?")
                    continue
                heard = source_at(sound, start, at)
                words = project["analyses"].get(sound["asset"], {}).get("words", [])
                word = next((w.get("text") for w in words if w.get("start") is not None and w["start"] <= float(heard) < w["end"]), None)
                note = f"Dialogue track {sound['id']} continues under {picture['id']}."
                if word and len(word) <= 80:
                    note += f" The transcript places “{word}” at this cut."
                if project["assets"][sound["asset"]]["sha256"] == project["assets"][picture["asset"]]["sha256"]:
                    last = min(shot["end"], picture["start"] + picture["duration"], start + sound["duration"]) - 1
                    for frame, where in ((at, "At the cut"), (last, "By the last shared frame")):
                        gap = source_at(picture, picture["start"], frame) - source_at(sound, start, frame)
                        if abs(gap) * fps >= .5:
                            note += f" {where}, the picture comes from {float(abs(gap)):.3f} s {'later' if gap > 0 else 'earlier'} in the same recording."
                            return point(at / fps, note, "Compare with the same moment in sync. A look from elsewhere can imply an answer that never happened.")
                    note += f" Picture and sound agree within half a frame at the cut ({float(heard):.3f} s in {picture['asset']})."
                return point(at / fps, note, "Compare holding on the speaker with a view of the listener. Keep the words fixed and verify the response in the original exchange.")
        if reveal:
            return reveal
        return shot_at(shots[0], "Try hearing the next voice before seeing the speaker. Keep the question if the answer depends on it.")
    if intent == "event":
        enabled = {e["id"] for e in sounds}
        camera = [e for e in seq["clips"] if e["id"] in enabled]
        if camera:
            e = camera[-1]
            return point(e["start"] / fps, f"{e['id']} is the last shot with its camera sound enabled.",
                         "Audition the room on its own. Let a sound from the peak lead into the picture or carry over what happened next.")
        if dialogue:
            e, start = max(dialogue, key=lambda item: item[1] + item[0]["duration"])
            return point(start / fps, f"No camera track plays directly. Separate dialogue {e['id']} lasts {_seconds(e['duration'], fps)} s.",
                         "Listen to this recording with the score down. Let a specific sound place us there before the wide view.")
        return shot_at(shots[-1], "Check the recordings for a sound that places us there. Let the original response play before the exit.")
    if intent == "tutorial":
        moves = [j for j in joins if j["eye_travel"] is not None]
        if moves:
            j = max(moves, key=lambda j: j["eye_travel"])
            return point(j["seconds"], f"The largest measured shift in movement is from {j['from']} {j['motion_before_at']} to {j['to']} {j['motion_after_at']} (x, y fractions).",
                         "Follow the hand or control across this cut at normal speed. Keep the change and the resulting state visible together if you lose the step.")
        return shot_at(min(shots, key=lambda s: s["end"] - s["at"]), "Try the step at normal speed. Can you see both the action and its result before moving on?")
    if intent == "family":
        from fc_sound import _spoken
        spans, unknown = _spoken(project, seq, fps)
        if len(spans) > 1 and not unknown:
            a, b = max(((left[1], right[0]) for left, right in zip(spans, spans[1:])), key=lambda gap: gap[1] - gap[0])
            return point(a, f"The longest gap between timed phrases lasts {b - a:.2f} s, until {b:g} s.",
                         "Listen for a laugh, breath or hesitation. Try keeping the whole exchange before shortening the pause. A long hold can imply doubt.")
        return shot_at(shots[-1], "Try leaving on a familiar gesture or a voice trailing off. Compare with ending on the last full line.")
    if intent == "ad":
        if seq.get("texts"):
            e = max(seq["texts"], key=lambda e: event_start(e, seq))
            return point(event_start(e, seq) / fps, f"Last title {e['id']} has {_seconds(e['duration'], fps)} s. Estimated reading time is {_reading_seconds(e):.1f} s.",
                         "Watch muted once. Can you connect the proof in use to the next action? Try losing a competing claim before shortening the title.")
        return shot_at(shots[0], "Watch muted. Compare leading on the result in use with showing the problem first. Which makes the benefit clear sooner?")
    if intent == "documentary":
        for shot in shots:
            clip = shot["clips"][0]
            for sound, start in dialogue:
                if sound["asset"] != clip["asset"] and start <= shot["at"] < start + sound["duration"]:
                    return point(shot["at"] / fps, f"Picture {clip['asset']} plays over dialogue from {sound['asset']}.",
                                 "Verify when and where both were recorded. Check the full quote. If the image only illustrates it, label it or stay with the source.")
        return shot_at(shots[0], "Compare the opening claim with its source in context. Keep the qualification and identify any reconstructed image.")
    music = [e for e in sounds if e.get("bus") == "music"]
    if music:
        end = max(event_start(e, seq) + e["duration"] for e in music)
        if end < seq["duration"]:
            return point(end / fps, f"The last music track ends {_seconds(seq['duration'] - end, fps)} s before the film.",
                         "Listen to the release. Compare ending with the last note with holding the picture into the room sound.")
    longest = max(shots, key=lambda s: s["end"] - s["at"])
    return shot_at(longest, "Listen through the phrase. Compare riding the performance past a downbeat with cutting on a new instrument. Use check-music for the offset if you have a beat map.")


def check_edit(project, sequence_id, kind=None, root=None, sheet=None, python=None, analysis=None, intent=None):
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    require(intent is None or intent in INTENTS, "Unknown editing intent")
    check_lengths = kind is not None or intent is None
    kind = kind or ("short" if seq["duration"] / ratio(seq["fps"]) <= SHORT_FILM else "long")
    require(kind in LIMITS, "The format is short or long")
    quiet = quiet_clips(project, root, seq) if root is not None else ()
    result, shots = measure(project, seq, kind, quiet, check_lengths)
    result["joins"], sheets, limitations = [], [], []
    if root is not None and any(e.get("speed_curve") and not e.get("mute") and project["assets"][e["asset"]]["probe"].get("has_audio")
                                for e in [*seq["clips"], *seq.get("audio", [])]):
        limitations.append("On speed ramps, silence was checked before retiming and gain automation.")
    if analysis is not None:
        damage, limits = picture_damage(project, seq, root, analysis)
        result["findings"].extend(damage)
        limitations.extend(limits)
    if root is not None and len(shots) > 1:
        if len(shots) > MAX_JOINS:
            limitations.append(f"Pictures were compared for the first {MAX_JOINS} shots of {len(shots)}.")
        try:
            result["joins"], found, pairs = look_at_joins(project, root, seq, shots[:MAX_JOINS])
            again = [f["clips"] for f in result["findings"] if f["code"] == "repeated_footage"]
            result["findings"] += [f for f in found if f["code"] != "looks_the_same" or f["clips"] not in again]
            if sheet is not None:
                sheet.parent.mkdir(parents=True, exist_ok=True)
                sheets = draw_joins(pairs, sheet)
        except FrameCutError as error:
            if error.code != "missing_capability":
                raise
            limitations.append("The joins were not looked at: Pillow is missing.")
    elif root is None:
        limitations.append("The joins were not looked at.")
    if root is not None:
        try:
            result["findings"] += closed_eyes(project, root, seq, shots[:MAX_JOINS], python)
        except FrameCutError as error:
            if error.code != "missing_capability":
                raise
            limitations.append(f"Closed eyes at the cuts were not looked for. {error}")
    if intent:
        result.update(intent=intent, length_checks=check_lengths, review_point=_review_point(project, seq, intent, shots, result["joins"], quiet))
    return {"status": "review_findings" if result["findings"] else "no_findings", "sequence": sequence_id, **result, "sheets": [str(p.relative_to(root)) for p in sheets], "limitations": limitations,
            "review": "Lengths and pictures measured, meaning not. Look at the joins sheet and settle each finding: fix it or say why it stays. Then judge what no number shows: "
                      "whether the first seconds make you stay, whether every shot earns its place, and whether the ending lands."}
