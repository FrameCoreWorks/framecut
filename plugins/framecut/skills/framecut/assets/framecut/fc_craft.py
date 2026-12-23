"""How a cut reads, measured: what an editor would send back about a film whose file is technically fine.

The numbers come from the project (lengths, what repeats, how long nothing changes, where the sound stops). With pictures,
every join is also seen from both sides: how much changes, and where the movement is before and after it. Rhythm and choice
are judgements; this says where to look and never whether the film is good."""
from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median

from fc_core import FrameCutError, confined, event_start, ratio, require, source_clock, span_seconds
from fc_time import source_offset

SHORT_FILM = 90                 # seconds; up to here the film is measured as a short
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
MAX_JOINS = 240


def _framing(clip):
    return clip.get("crop"), clip.get("fit"), {k: [p["value"] for p in v] for k, v in clip.get("keyframes", {}).items() if k not in ("opacity", "gain_db")}


def _seconds(frames, fps):
    return round(float(frames / fps), 2)


def _talks(project, clip, fps):
    words = project["analyses"].get(clip["asset"], {}).get("words", [])
    if clip.get("mute") or not words:
        return False
    start, length = map(float, span_seconds(project["assets"][clip["asset"]], clip, fps))
    spoken = sum(max(0, min(w["end"], start + length) - max(w["start"], start)) for w in words if w.get("start") is not None)
    return spoken > length / 2


def _uncovered(spans, total):
    gaps, end = [], 0
    for a, b in sorted(spans):
        if a > end:
            gaps.append((end, a))
        end = max(end, b)
    return gaps + ([(end, total)] if end < total else [])


def measure(project, seq, kind, quiet=()):
    fps, total = ratio(seq["fps"]), seq["duration"]
    clips = sorted(seq["clips"], key=lambda c: c["start"])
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
    if _seconds(first, fps) > limit["opening"] and total > first:
        report("slow_opening", f"Nothing new appears for the first {_seconds(first, fps)} s; the strongest moment, a question or a change belongs before {limit['opening']:g} s", [clips[0]["id"]])
    for a, b in zip(changes, changes[1:]):
        shot = next((s for s in reversed(shots) if s["at"] <= a), shots[0])
        moving = any(len({p["value"] for p in track}) > 1 for c in shot["clips"] for k, track in c.get("keyframes", {}).items() if k != "gain_db")
        allowed = limit["hold"] * (TALKING if any(_talks(project, c, fps) for c in shot["clips"]) else 1)
        if (b - a) / fps > allowed and not moving and not (a == 0 and "slow_opening" in [f["code"] for f in findings]):
            report("long_hold", f"{shot['clips'][0]['id']} stands for {_seconds(b - a, fps)} s with nothing new ({_seconds(a, fps)}-{_seconds(b, fps)} s): shorten it, cut away, or let it stand on purpose", [shot["clips"][0]["id"]])

    seen = []
    for lane in ("clips", "overlays"):
        for e in seq.get(lane, []):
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

    live = [c for c in clips if assets[c["asset"]]["probe"].get("has_audio") and assets[c["asset"]]["kind"] == "video" and not c.get("mute") and not c.get("freeze") and c["id"] not in quiet]
    laid_sound = [(event_start(e, seq), event_start(e, seq) + e["duration"]) for e in seq.get("audio", []) if not e.get("mute")]
    sounding = [(c["start"], c["start"] + c["duration"]) for c in live] + laid_sound
    silent = [(a, b) for a, b in _uncovered(sounding, total) if (b - a) / fps > limit["silence"]]
    if not sounding:
        report("no_sound", "The film has no sound at all: no clip sound, music, voice or effect")
    elif silent:
        report("silent_stretch", "Nothing sounds at " + ", ".join(f"{float(a / fps):.2f}-{float(b / fps):.2f} s" for a, b in silent[:8]) + ": carry room tone, music or an effect through, unless the silence is the idea")
    joins = [s["at"] for s in shots[1:]]
    carried = [j for j in joins if any(a < j < b for a, b in laid_sound)]
    if len(joins) >= 4 and live and not carried:
        report("sound_stops_at_every_cut", f"The sound changes exactly on all {len(joins)} cuts: let a sound start before its picture or run on after it, and lay one sound under the whole scene")

    for e in seq.get("texts", []):
        need = READ_LEAD + len("".join(e["text"].split())) / READ_CHARS
        if e["duration"] / fps < need - .05:
            report("text_too_short", f"{e['id']} is on screen for {_seconds(e['duration'], fps)} s and needs about {need:.1f} s to be read", [e["id"]])

    used = {e["asset"] for lane in ("clips", "overlays", "audio") for e in seq.get(lane, [])}
    ordered = sorted(lengths)
    return {"format": kind, "seconds": _seconds(total, fps), "shots": len(shots), "cuts_per_minute": round(float(len(joins) * 60 * fps / total), 1),
            "median_shot_seconds": round(float(median(ordered) / fps), 2), "shortest_shot_seconds": _seconds(ordered[0], fps), "longest_shot_seconds": _seconds(ordered[-1], fps),
            "first_change_seconds": _seconds(first, fps), "cuts_with_sound_running_across": len(carried),
            "shot_seconds": [_seconds(n, fps) for n in lengths], "unused_assets": sorted(set(assets) - used), "findings": findings}, shots


def quiet_clips(project, root, seq):
    """Clips whose own recording holds only digital silence: they have a sound track, and the viewer hears nothing."""
    from fc_media import run
    fps, assets, quiet = ratio(seq["fps"]), project["assets"], set()

    def peak(clip):
        asset = assets[clip["asset"]]
        start, length = map(float, span_seconds(asset, clip, fps))
        stream = asset["probe"].get("audio_index")
        _, log = run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-protocol_whitelist", "file,pipe", "-i", str(confined(root, asset["path"], True)),
                      "-map", f"0:{stream}" if stream is not None else "0:a:0", "-af", "volumedetect", "-f", "null", "-"], 120)
        found = re.search(r"max_volume: (-?[\d.]+|-inf) dB", log)
        return clip["id"], float(found.group(1)) if found else None

    live = [c for c in seq["clips"] if assets[c["asset"]]["kind"] == "video" and assets[c["asset"]]["probe"].get("has_audio") and not c.get("mute") and not c.get("freeze")]
    with ThreadPoolExecutor(4) as pool:
        quiet.update(name for name, level in pool.map(peak, live) if level is not None and level < SILENT_DB)
    return quiet


def _still(root, asset, clip, delivery, fps, frame, folder):
    """The delivered picture of one clip frame, small. Seeks instead of decoding from the start of a long source."""
    from fc_media import ffmpeg
    from fc_picture import geometry, pillow, transform
    Image = pillow()
    source, probe = confined(root, asset["path"], True), asset["probe"]
    width, height = geometry(asset)
    small = min(1, 2 * PICTURE / max(width, height))
    args = []
    if asset["kind"] != "image":
        rate = probe.get("fps", "25/1").split("/")
        half = .5 * int(rate[1]) / max(1, int(rate[0]))
        start, _ = span_seconds(asset, clip, fps)
        last = float(source_clock(asset)[1]) + float(probe["duration"])
        moment = float(start + source_offset(clip, frame, fps) + source_clock(asset)[1])
        args = ["-seek_timestamp", "1", "-ss", f"{max(0, min(moment - half, last - 4 * half)):.5f}"]
    still = Path(folder) / f"{clip['id']}-{frame}.png"
    ffmpeg(["-y", *args, "-protocol_whitelist", "file,pipe", "-i", str(source), "-map", f"0:{probe['video_index']}", "-frames:v", "1",
            "-vf", f"scale={max(2, round(width * small))}:{max(2, round(height * small))},setsar=1", str(still)], 60)
    require(still.is_file(), f"No picture of {clip['id']} at frame {frame}", "render_failed")
    with Image.open(still) as opened:
        return transform(opened, clip, delivery, frame).convert("RGB")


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


def look_at_joins(project, root, seq, shots, folder):
    """Both sides of every join as the viewer gets them, plus the pictures for the sheet."""
    fps, assets = ratio(seq["fps"]), project["assets"]
    delivery = next((d for d in project["deliverables"] if d["sequence"] == seq["id"]), None)
    if delivery is None:
        from fc_picture import geometry
        width, height = geometry(assets[shots[0]["clips"][0]["asset"]])
        delivery = {"width": width, "height": height}
    small = PICTURE / max(delivery["width"], delivery["height"])
    delivery = {**delivery, "width": max(2, round(delivery["width"] * small)), "height": max(2, round(delivery["height"] * small))}
    step = max(1, round(float(fps) * .12))
    wanted, pairs = {}, []
    for shot, after in zip(shots, [*shots[1:], None]):
        head, tail = shot["clips"][0], shot["clips"][-1]
        first = min(head.get("transition", 0), head["duration"] - 1)
        last = max(0, tail["duration"] - 1 - (after["clips"][0].get("transition", 0) if after else 0))
        ends = {"in": (head, first), "in_next": (head, min(head["duration"] - 1, first + step)), "out_before": (tail, max(0, last - step)), "out": (tail, last)}
        pairs.append({k: (c["id"], f) for k, (c, f) in ends.items()})
        wanted.update({(c["id"], f): c for c, f in ends.values()})
    with ThreadPoolExecutor(4) as pool:
        views = dict(zip(wanted, pool.map(lambda item: View(_still(root, assets[item[1]["asset"]], item[1], delivery, fps, item[0][1], folder)), wanted.items())))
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
        if kind == "cut" and distance < JUMP:
            joins[-1]["note"] = "jump_cut"
            findings.append({"code": "jump_cut", "clips": [out["id"], into["id"]],
                             "message": f"{out['id']} to {into['id']} at {_seconds(after['at'], fps)} s keeps almost the same framing, so the picture jumps: change the size clearly, cut away in between, or make the jumps a style used throughout"})
    for i, a in enumerate(shown):
        for k in range(i + 2, len(shown)):
            if min(a[x].unlike(shown[k][y]) for x in ("in", "out") for y in ("in", "out")) < ALIKE:
                one, two = shots[i]["clips"][0]["id"], shots[k]["clips"][0]["id"]
                findings.append({"code": "looks_the_same", "clips": [one, two], "message": f"{one} and {two} look like the same picture to a viewer: keep the better one, or let the return mean something"})
    return joins, findings, [(shown[n]["out"].picture, shown[n + 1]["in"].picture, joins[n]) for n in range(len(joins))]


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


def check_edit(project, sequence_id, kind=None, root=None, sheet=None):
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    kind = kind or ("short" if seq["duration"] / ratio(seq["fps"]) <= SHORT_FILM else "long")
    require(kind in LIMITS, "The format is short or long")
    result, shots = measure(project, seq, kind, quiet_clips(project, root, seq) if root is not None else ())
    result["joins"], sheets, limitations = [], [], []
    if root is not None and len(shots) > 1:
        import tempfile
        if len(shots) > MAX_JOINS:
            limitations.append(f"Pictures were compared for the first {MAX_JOINS} shots of {len(shots)}.")
        try:
            with tempfile.TemporaryDirectory(prefix=".framecut-joins-", dir=root) as folder:
                result["joins"], found, pairs = look_at_joins(project, root, seq, shots[:MAX_JOINS], folder)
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
    return {"status": "review_findings" if result["findings"] else "no_findings", "sequence": sequence_id, **result, "sheets": [str(p.relative_to(root)) for p in sheets], "limitations": limitations,
            "review": "Lengths and pictures measured, meaning not. Look at the joins sheet and settle each finding: fix it or say why it stays. Then judge what no number shows: "
                      "whether the first seconds make you stay, whether every shot earns its place, and whether the ending lands."}
