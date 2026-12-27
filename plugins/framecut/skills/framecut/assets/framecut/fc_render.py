"""Compile one FrameCut timeline; cache bounded media stages and publish verified bundles."""
from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from fc_core import (TRANSITION_STYLES, FrameCutError, VERSION, plugin_version, atomic_json, confined, confined_output, event_start, file_hash, fingerprint,
                     identifier, integer, ratio, read_json, require, round_boundary, source_clock, span_seconds, validate)
from fc_media import LIBASS_MISSING, STALL_SECONDS, ass_events, capabilities, ffmpeg, probe, run
from fc_effects import moves
from fc_captions import ass_document, caption_font, caption_font_warnings, project_captions, sidecars, writing_filter


def decimal(value):
    return f"{float(value):.12f}".rstrip("0").rstrip(".") or "0"


def tempo_filters(speed):
    """atempo stages for a constant speed. ffmpeg's atempo moves content about 20 ms early even at 1.0, so none is added at 1x."""
    filters, remaining = [], float(speed)
    while remaining > 2:
        filters.append("atempo=2"); remaining /= 2
    while remaining < .5:
        filters.append("atempo=0.5"); remaining *= 2
    if abs(remaining - 1) > 1e-9:
        filters.append(f"atempo={remaining}")
    return filters


def compile_project(project, root, deliverable_id):
    from fc_camera import camera_of
    from fc_mask import masked, unmasked_reuse
    validate(project, root, True)
    d = next((x for x in project["deliverables"] if x["id"] == deliverable_id), None)
    require(d is not None, "Unknown deliverable")
    seq = next(x for x in project["sequences"] if x["id"] == d["sequence"])
    fps = ratio(seq["fps"])
    warnings = list(unmasked_reuse(project, seq, fps))
    for event in [*seq["clips"], *seq.get("overlays", []), *seq.get("audio", [])]:
        asset = project["assets"][event["asset"]]
        look = camera_of(asset)
        if look and not asset.get("camera"):
            warnings.append({"code": "hdr_converted", "asset": event["asset"], "handling": f"HDR ({look['profile']}) is shown in Rec.709; look at faces and bright skies, and correct the exposure with set_camera"})
        elif asset["probe"].get("color_transfer", "unknown") == "unknown" and asset["kind"] != "audio" and not look:
            warnings.append({"code": "unlabelled_color", "asset": event["asset"], "handling": "treated as SDR; inspect the output"})
        if event.get("steady"):
            from fc_steady import load
            load(root, asset, event, fps)
        if event.get("effects") and asset["kind"] != "audio":
            masked(root, asset, event, fps, warnings)
        if "motion_contract" in asset:
            ref = asset["motion_contract"]
            contract_path = confined(root, ref["path"], True)
            require(file_hash(contract_path) == ref["sha256"], "Motion contract changed", "stale_source")
            require(ref.get("fps") == seq["fps"], "Motion composition FPS differs from sequence", "invalid_input")
            if "request" not in ref:
                warnings.append({"code": "unbound_motion", "asset": event["asset"], "message": "Rebind legacy motion with a checked request before final"})
            else:
                request = ref["request"]
                require(request["project_id"] == project["id"] and request["sequence_id"] == seq["id"] and
                        request["event_id"] == event["id"] and request["global_start_frame"] == event_start(event, seq) and
                        request["duration_frames"] == event["duration"] and request["fps"] == seq["fps"] and
                        request["width"] == d["width"] and request["height"] == d["height"] and
                        request["alpha"] == event.get("alpha", "opaque") and
                        event.get("source_in", asset["probe"]["start_pts"]) == asset["probe"]["start_pts"] and
                        ratio(event.get("speed", {"num": 1, "den": 1})) == 1 and not event.get("speed_curve") and not event.get("freeze"),
                        "Motion placement/format changed; request and bind a revised composition", "stale_revision")
    projection = project_captions(project, seq)
    warnings += projection["warnings"]
    warnings += caption_font_warnings(project, seq, projection)
    ass, layout = ass_document(project, seq, d, projection)
    warnings += layout
    if seq.get("captions", {}).get("enabled") and not projection["groups"]:
        warnings.append({"code": "captions_without_timing", "message": "No usable source transcript is bound to this edit"})
    mapping = []
    for c in seq["clips"]:
        a = project["assets"][c["asset"]]
        start, length = span_seconds(a, c, fps)
        mapping.append({"clip": c["id"], "asset": c["asset"], "source_hash": a["sha256"], "source_in_pts": c.get("source_in", a["probe"]["start_pts"]),
                        "time_base": a["probe"]["time_base"], "source_seconds": [str(start), str(start + length)],
                        "timeline_frames": [c["start"], c["start"] + c["duration"]], "speed": c.get("speed", {"num": 1, "den": 1}), "speed_curve": c.get("speed_curve"), "freeze": c.get("freeze", False), "source_remainder": c.get("source_remainder", {"num":0,"den":1})})
    return {"engine": VERSION, "project_id": project["id"], "project_revision": project["revision"], "project_hash": fingerprint(project),
            "sequence": copy.deepcopy(seq), "deliverable": copy.deepcopy(d), "duration_seconds": str(Fraction(seq["duration"]) / fps),
            "audio_samples": round_boundary(Fraction(seq["duration"]) / fps * 48000), "rounding": "nearest, ties away from zero",
            "source_map": mapping, "captions": projection, "warnings": warnings, "ass": ass,
            "composition_authority": "FrameCut FFmpeg; external motion is a bounded local-time media layer"}


def motion_request(project, seq, event, delivery):
    """Projection for FrameMotion, not a second editable global timeline."""
    identifier(event["id"])
    start = integer(event_start(event, seq), "motion start")
    duration = integer(event["duration"], "motion duration", 1)
    require(start + duration <= seq["duration"], "Motion request exceeds sequence")
    require(event.get("alpha", "opaque") in ("opaque", "straight"), "Unsupported alpha convention")
    return {"schema_version": 1, "owner": "framemotion", "project_id": project["id"], "project_revision": project["revision"],
            "sequence_id": seq["id"], "event_id": event["id"], "global_start_frame": event_start(event, seq),
            "local_start_frame": 0, "duration_frames": event["duration"], "fps": seq["fps"],
            "width": delivery["width"], "height": delivery["height"], "alpha": event.get("alpha", "opaque"),
            "color": "SDR bt709", "deliver": "Rendered local composition plus motion-score JSON and SHA-256; ingest both, then attach at the existing event.",
            "project_hash": fingerprint(project), "sequence_hash": fingerprint(seq), "deliverable_id": delivery["id"],
            "deliverable_hash": fingerprint(delivery), "brief_hash": fingerprint(project.get("brief", {})),
            "brief": event.get("note", project.get("brief", {}))}


def bind_motion(project, root, asset_id, contract_relative, fps, request):
    """Validate a returned composition against its immutable originating request before mutation."""
    require(request.get("project_id") == project["id"], "Motion request belongs to another project", "stale_revision")
    revision = integer(request["project_revision"], "request revision", 1)
    require(revision <= project["revision"], "Motion request is from a future revision", "stale_revision")
    baseline = project if revision == project["revision"] else read_json(confined(root, f".framecut/{project['id']}/history/r{revision}.json", True))
    require(request["project_hash"] == fingerprint(baseline), "Motion request baseline differs", "stale_revision")
    seq = next(s for s in project["sequences"] if s["id"] == request["sequence_id"])
    d = next(d for d in project["deliverables"] if d["id"] == request["deliverable_id"])
    baseline_seq = next(s for s in baseline["sequences"] if s["id"] == seq["id"])
    baseline_d = next(d for d in baseline["deliverables"] if d["id"] == request["deliverable_id"])
    require(request["sequence_hash"] == fingerprint(baseline_seq) == fingerprint(seq) and
            request["deliverable_hash"] == fingerprint(baseline_d) == fingerprint(d) and
            request["brief_hash"] == fingerprint(baseline.get("brief", {})) == fingerprint(project.get("brief", {})),
            "Motion context changed; issue a fresh request", "stale_revision")
    require(request.get("local_start_frame") == 0 and request["fps"] == seq["fps"] and
            (request["width"], request["height"]) == (d["width"], d["height"]), "Invalid motion request geometry")
    start = integer(request["global_start_frame"], "motion start")
    frames = integer(request["duration_frames"], "motion duration", 1)
    require(start + frames <= seq["duration"], "Motion request exceeds sequence")
    require(request["alpha"] in ("opaque", "straight"), "Unsupported alpha convention")
    asset = project["assets"][asset_id]
    media = confined(root, asset["path"], True)
    require(file_hash(media) == asset["sha256"], "Motion media changed", "stale_source")
    p = probe(media)
    require(p["kind"] == "video" and Fraction(p["fps"]) == fps == ratio(request["fps"]) and
            (p["width"], p["height"]) == (request["width"], request["height"]), "Motion media FPS/dimensions differ from request", "qa_failed")
    require(request["alpha"] != "straight" or p.get("has_alpha"), "Motion media has no requested alpha", "qa_failed")
    counted, _ = run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames", "-of", "json", str(media)], 300)
    require(int(json.loads(counted)["streams"][0]["nb_read_frames"]) == frames and
            abs(Fraction(str(p["duration"])) * fps - frames) < Fraction(1, 2), "Motion media duration differs from request", "qa_failed")
    contract = confined(root, contract_relative, True)
    authoring = read_json(contract)
    require(isinstance(authoring, dict) and authoring, "Motion authoring contract must be a non-empty JSON object")
    return {"path": contract_relative, "sha256": file_hash(contract), "fps": request["fps"], "request": copy.deepcopy(request)}


class Cache:
    def __init__(self, root, project_id, environment, timeout):
        self.root = confined(root, f".framecut/{project_id}/cache")
        self.root.mkdir(parents=True, exist_ok=True)
        self.environment = environment
        self.timeout = timeout
        self.hits, self.built = [], []
        self.watched = {}

    def watch(self, root, project):
        """Remember each source's size and mtime so a file swapped mid-render cannot be stored as that source's stage."""
        for asset in project["assets"].values():
            for name in (asset["path"], *([asset["voice"]["path"]] if asset.get("voice") else [])):
                path = confined(root, name, True)
                info = path.stat()
                self.watched[path] = (info.st_size, info.st_mtime_ns)

    def unchanged(self):
        for path, seen in self.watched.items():
            info = path.stat()
            require((info.st_size, info.st_mtime_ns) == seen, f"Source changed during the render: {path.name}", "stale_source")

    def files(self, label, settings, suffix):
        key = fingerprint({"engine": VERSION, "stage": label, "settings": settings, "environment": self.environment})
        return key, self.root / (key + suffix), self.root / (key + ".json")

    def holds(self, label, settings, suffix):
        """Whether a finished stage is there; `stage` still checks its hash before using it."""
        _, path, receipt = self.files(label, settings, suffix)
        return path.is_file() and receipt.is_file()

    def drop(self, path):
        """Forget a part that now lives inside a joined file."""
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)

    def stage(self, label, settings, suffix, build, *, details=None):
        """Restore any measurements made by build together with the media they describe."""
        from fc_jobs import checkpoint
        checkpoint("cache:"+label)
        key, path, receipt = self.files(label, settings, suffix)
        if path.is_file() and receipt.is_file() and not path.is_symlink() and not receipt.is_symlink():
            meta = read_json(receipt)
            saved = meta.get("details")
            measured = details is None or (isinstance(saved, dict) and meta.get("details_hash") == fingerprint([key, meta.get("sha256"), saved]))
            if measured and meta.get("key") == key and meta.get("sha256") == file_hash(path):
                if details is not None:
                    details.update(saved)
                self.hits.append(label)
                return path
        require(not path.is_symlink() and not receipt.is_symlink(), "Cache symlink rejected")
        # A crashed stage has no valid receipt. Its owned temporary directory can be discarded.
        with tempfile.TemporaryDirectory(prefix="stage-", dir=self.root) as tmp:
            output = Path(tmp) / ("media" + suffix)
            build(output)
            self.unchanged()
            require(output.is_file() and output.stat().st_size > 0, "Stage produced no media", "render_failed")
            info = probe(output)
            meta = {"sha256": file_hash(output), "bytes": output.stat().st_size, "probe": info, "stage": label, "key": key}
            if details is not None:
                meta.update(details=details, details_hash=fingerprint([key, meta["sha256"], details]))
            os.replace(output, path)
            atomic_json(receipt, meta, overwrite=True)
        self.built.append(label)
        return path


# A long film is worked on in parts, so its length does not decide whether it can be made (2026-12-24: 600 cuts took 5.4 GB of
# memory for the joins of a 320x180 film and overran the command line of the mix).
SECTION_FRAMES = 1500    # a longer shot is made in sections of this many frames, side by side
MOST_INPUTS = 32         # files one FFmpeg call opens for joins, sounds or overlays
MOST_GRAPH = 60_000      # characters of sound filters in one call; Linux refuses an argument of 128 KiB


def join(parts, frames, fps, out, timeout):
    """Finished pictures of the same kind, one after another, copied without encoding them again. `frames` counts each part."""
    with tempfile.TemporaryDirectory(prefix="join-", dir=Path(out).parent) as tmp:
        listing = Path(tmp) / "parts.txt"
        listing.write_text("".join("file '{}'\nduration {}\n".format(str(Path(p).resolve()).replace("'", "'\\''"), decimal(Fraction(n) / fps))
                                   for p, n in zip(parts, frames)), encoding="utf-8")
        ffmpeg(["-f", "concat", "-safe", "0", "-protocol_whitelist", "file,pipe", "-i", str(listing), "-map", "0:v:0", "-c", "copy", str(out)], timeout)
    counted = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(out)], timeout)[0]
    require(int(counted.strip().strip(",") or 0) == sum(frames), "Joined parts do not hold every frame", "render_failed")


def clip_settings(asset, event, d, fps, alpha=False):
    settings = {"source": asset["sha256"], "probe": asset["probe"], "event": {k: v for k, v in event.items() if k not in ("start", "anchor", "note", "gain_db", "mute", "fade", "transition", "bus")},
                "width": d["width"], "height": d["height"], "fps": str(fps), "fit": event.get("fit", d.get("fit", "contain")), "alpha": alpha, "camera": asset.get("camera")}
    if d.get("master"):
        settings["master"] = True
    settings["framing"] = d.get("framing", {}).get(event["id"], {})
    return settings


def sections(asset, event):
    """The (first frame, frames) sections a long moving shot is made in; one entry for everything else."""
    total = event.get("duration", 0)
    if asset.get("kind") == "image" or event.get("freeze") or total <= SECTION_FRAMES:
        return [(0, total)]
    return [(first, min(SECTION_FRAMES, total - first)) for first in range(0, total, SECTION_FRAMES)]


def video_clip(root, asset, event, d, fps, cache, alpha=False, span=None):
    """A finished picture of a clip, or with `span` of one section of it."""
    from fc_picture import encode_clip
    settings = clip_settings(asset, event, d, fps, alpha)
    if span:
        settings["span"] = list(span)
    return cache.stage("section" if span else "visual", settings, ".mov" if alpha else ".mp4",
                       lambda out: encode_clip(root, asset, event, d, fps, out, cache.timeout, alpha, span))


def picture_workers():
    """Pictures made side by side. Each uses a decoder, Pillow and an encoder, so about half the cores."""
    return max(1, min(4, (os.cpu_count() or 2) // 2))


def pictures(root, project, seq, d, cache):
    """Every clip and overlay as a finished picture, by event ID."""
    fps, work = ratio(seq["fps"]), {}
    for clip in seq["clips"]:
        work[clip["id"]] = (root, project["assets"][clip["asset"]], clip, d, fps, cache)
    for e in seq.get("overlays", []):
        size = {k: max(2, round(d[k] * e["rect"][i] / 2) * 2) for i, k in ((2, "width"), (3, "height"))}
        work[e["id"]] = (root, project["assets"][e["asset"]], e, {**d, **size}, fps, cache, e.get("alpha") == "straight")
    pool = ThreadPoolExecutor(picture_workers())
    try:
        running, ready = {}, {}
        for name, args in work.items():
            _, asset, event, size, _, _, *alpha = args
            spans = sections(asset, event)
            if len(spans) > 1 and not cache.holds("visual", clip_settings(asset, event, size, fps, *alpha), ".mov" if alpha and alpha[0] else ".mp4"):
                running[name] = [pool.submit(video_clip, *args, span=span) for span in spans]
            else:
                running[name] = pool.submit(video_clip, *args)
        for name, job in running.items():
            if not isinstance(job, list):
                ready[name] = job.result()
                continue
            _, asset, event, size, _, _, *alpha = work[name]
            parts = [part.result() for part in job]
            ready[name] = cache.stage("visual", clip_settings(asset, event, size, fps, *alpha), parts[0].suffix,
                                      lambda out: join(parts, [n for _, n in sections(asset, event)], fps, out, cache.timeout))
            for part in parts:
                cache.drop(part)
        return ready
    finally:
        pool.shutdown(cancel_futures=True)       # after a failure or a cancel nothing new starts


def base_picture(root, project, seq, d, cache, ready):
    fps = ratio(seq["fps"])
    finer = {"master": True} if d.get("master") else {}
    items, end = [], 0
    def blank(length):
        return cache.stage("gap", {"length": length, "fps": str(fps), "d": [d['width'], d['height']], "color": seq.get("background", "#000000"), **finer}, ".mp4",
                           lambda out: ffmpeg(["-f", "lavfi", "-i", f"color=c={seq.get('background','#000000')}:s={d['width']}x{d['height']}:r={fps}",
                                               "-frames:v", str(length), "-an", "-vf", "scale=in_color_matrix=bt601:out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", *stage_codec(d), str(out)], cache.timeout))
    for clip in seq["clips"]:
        if clip["start"] > end:
            items.append((blank(clip["start"]-end), end, clip["start"]-end, 0, "fade"))
        items.append((ready[clip["id"]], clip["start"], clip["duration"], clip.get("transition", 0),
                      TRANSITION_STYLES[clip.get("transition_style", "dissolve")] or clip["transition_style"]))
        end = clip["start"] + clip["duration"]
    if end < seq["duration"]:
        items.append((blank(seq["duration"] - end), end, seq["duration"] - end, 0, "fade"))
    if len(items) == 1:
        return items[0][0]
    settings = {**finer, "items": [(file_hash(p), start, length, overlap) + ((style,) if style != "fade" else ()) for p, start, length, overlap, style in items],
                "fps": str(fps), "cfr_crossfade": 1}
    from fc_moves import MOVES, encode_move
    trims = [[0, length] for _, _, length, _, _ in items]
    pieces = []
    for i, (p, start, length, overlap, style) in enumerate(items):
        if overlap and style in MOVES:
            # The move is its own short piece; the two shots give up exactly the frames it replaces, so nothing shifts.
            before, first = items[i-1][0], items[i-1][2] - overlap
            piece = cache.stage("move", {"from": file_hash(before), "at": first, "to": file_hash(p), "frames": overlap, "style": style, "fps": str(fps), "move": 1}, ".mp4",
                                lambda out: encode_move(before, first, p, overlap, style, d["width"], d["height"], fps, out, cache.timeout))
            trims[i-1][1] -= overlap
            trims[i][0] = overlap
            pieces.append([piece, start, overlap, 0, "fade", None])
            pieces.append([p, start + overlap, length - overlap, 0, "fade", trims[i]])
        else:
            pieces.append([p, start, length, overlap, style, trims[i]])
    if len(pieces) > MOST_INPUTS:
        return join_many(pieces, d, fps, cache, settings)
    return cache.stage("assembly", settings, ".mp4", lambda out: assemble(pieces, len(pieces) != len(items), seq["duration"], d, fps, out, cache.timeout))


def join_many(pieces, d, fps, cache, settings):
    """More pieces than one FFmpeg call should open: groups of them, joined by copying. A group ends at a hard cut, or inside a
    piece once its own dissolve is over, so no transition is ever cut in two."""
    groups = [[]]
    for piece in pieces:
        p, start, length, overlap, style, trim = piece
        trim = trim or [0, length]
        length = trim[1] - trim[0]
        if len(groups[-1]) >= MOST_INPUTS - 1:
            if not overlap:
                groups.append([])
            else:
                file, at, long, own, look, kept = groups[-1][-1]
                free = long - own - overlap       # frames of the piece before that neither dissolve uses
                if free >= 2:
                    cut = own + free // 2
                    groups[-1][-1] = [file, at, cut, own, look, [kept[0], kept[0] + cut]]
                    groups.append([[file, at + cut, long - cut, 0, "fade", [kept[0] + cut, kept[1]]]])
        groups[-1].append([p, start, length, overlap, style, trim])
    parts, frames = [], []
    for group in groups:
        whole = all(not g[3] and g[5][0] == 0 and g[5][1] == g[2] for g in group)
        if whole and all(probe_frames(g[0], fps) == g[2] for g in group):
            parts += [g[0] for g in group]    # only hard cuts between untouched pieces: nothing to encode
            frames += [g[2] for g in group]
            continue
        origin = group[0][1]
        length = group[-1][1] + group[-1][2] - origin
        moved = [[p, start - origin, n, overlap if i else 0, style, trim] for i, (p, start, n, overlap, style, trim) in enumerate(group)]
        parts.append(cache.stage("joins", {"pieces": [[file_hash(g[0]), *g[1:]] for g in moved], "fps": str(fps), "master": bool(d.get("master"))}, ".mp4",
                                 lambda out: assemble(moved, True, length, d, fps, out, cache.timeout)))
        frames.append(length)
    path = cache.stage("assembly", {**settings, "parts": len(parts)}, ".mp4", lambda out: join(parts, frames, fps, out, cache.timeout))
    return path


def probe_frames(path, fps):
    """Frames of a finished stage, from the receipt beside it."""
    info = read_json(Path(path).with_suffix(".json"))["probe"]
    return round(Fraction(str(info["duration"])) * fps)


def assemble(pieces, trimmed, frames, d, fps, out, timeout):
    args, graph = [], []
    for i, (p, _, _, _, _, trim) in enumerate(pieces):
        args += ["-i", str(p)]
        cut = f"trim=start_frame={trim[0]}:end_frame={trim[1]}," if trimmed and trim else ""
        graph.append(f"[{i}:v]{cut}settb=AVTB,setpts=PTS-STARTPTS[v{i}]")
    last = "v0"
    for i, (_, start, _, overlap, style, _) in enumerate(pieces[1:], 1):
        label = f"join{i}"
        if overlap:
            # setpts/concat may clear frame-rate metadata in FFmpeg 7. Normalize
            # both already-timed streams, including a preceding cut, for xfade.
            graph.append(f"[{last}]fps={fps},settb=AVTB[fadeleft{i}]")
            graph.append(f"[v{i}]fps={fps},settb=AVTB[faderight{i}]")
            graph.append(f"[fadeleft{i}][faderight{i}]xfade=transition={style}:duration={decimal(Fraction(overlap)/fps)}:offset={decimal(Fraction(start)/fps)}[{label}]")
        else:
            graph.append(f"[{last}][v{i}]concat=n=2:v=1:a=0[{label}]")
        last = label
    ffmpeg([*args, "-filter_complex", ";".join(graph), "-map", f"[{last}]", "-an", "-r", str(fps), "-frames:v", str(frames),
            *stage_codec(d), "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(out)], timeout)


EDGE_FADE_SECONDS = 0.006  # a hard audio cut mid-waveform clicks; a few milliseconds of fade hides it


def continuous(project, seq, left, right):
    """True when the right clip carries on the left clip's sound with no jump (an untouched split)."""
    if right["start"] != left["start"] + left["duration"] or right["asset"] != left["asset"] or left.get("speed_curve") or right.get("speed_curve"):
        return False
    if left.get("freeze") or right.get("freeze") or left.get("speed", {"num": 1, "den": 1}) != right.get("speed", {"num": 1, "den": 1}):
        return False
    asset, fps = project["assets"][left["asset"]], ratio(seq["fps"])
    a, length = span_seconds(asset, left, fps)
    b, _ = span_seconds(asset, right, fps)
    return abs(a + length - b) < Fraction(1, 1000)


def audio_events(project, seq):
    events = []
    clips = seq["clips"]
    for i, c in enumerate(clips):
        if not c.get("mute") and not c.get("freeze") and project["assets"][c["asset"]]["probe"].get("has_audio"):
            event = copy.deepcopy(c)
            event["_fade_in_frames"] = c.get("transition", 0)
            event["_fade_out_frames"] = clips[i+1].get("transition", 0) if i+1 < len(clips) else 0
            # Micro-fades at hard cuts that join different sound; an untouched split stays seamless.
            event["_edge_in"] = bool(i and not c.get("transition") and not continuous(project, seq, clips[i-1], c))
            event["_edge_out"] = bool(i+1 < len(clips) and not clips[i+1].get("transition") and not continuous(project, seq, c, clips[i+1]))
            events.append(event)
    events.extend(copy.deepcopy(seq.get("audio", [])))
    return [e for e in events if not e.get("mute")]


DEFAULT_DUCK_DB = -6
DUCK_ATTACK, DUCK_RELEASE, DUCK_HOLD = 0.15, 0.4, 0.5


def speech_intervals(project, seq):
    """Where each clip's own timed transcript has speech, as (start, end) seconds on the timeline with ramp room around each phrase.

    Phrases closer than DUCK_HOLD merge so music does not pump between words. A clip with a transcript but no words in range maps
    to an empty list (no speech). A clip without a timed transcript is absent: the caller falls back to the clip's whole extent."""
    from fc_captions import project_captions
    fps = float(ratio(seq["fps"]))
    spans = {}
    dialogue = [e for e in [*seq["clips"], *seq.get("audio", [])]
                if e.get("bus", "dialogue") == "dialogue" and not e.get("mute") and not e.get("freeze")]
    # The subtitle selection is independent of the mix. Reuse the source and anchor mapping for both lanes.
    projection = project_captions(project, {**seq, "captions": {"sources": {e["id"] for e in dialogue}}})
    uncertain = {w["clip"] for w in projection["warnings"] if w["code"] in ("unknown_timing", "partial_segment", "subframe_word", "word_one_frame")}
    for word in projection["words"]:
        spans.setdefault(word["clip"], []).append((word["start"] / fps, word["end"] / fps))
    result = {}
    for clip in dialogue:
        analysis = project["analyses"].get(clip["asset"])
        if clip["id"] in uncertain or not (analysis and (analysis.get("words") or analysis.get("segments"))):
            continue
        merged = []
        for start, end in sorted(spans.get(clip["id"], [])):
            start, end = start - DUCK_ATTACK, end + DUCK_RELEASE
            if merged and start - merged[-1][1] <= DUCK_HOLD:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        result[clip["id"]] = [(max(0.0, a), b) for a, b in merged]
    return result


def dialogue_spans(project, seq, events, speech=None):
    """Where the dialogue bus speaks, as merged (start, end) seconds on the timeline: the music steps back there."""
    fps = ratio(seq["fps"])
    speech = speech_intervals(project, seq) if speech is None else speech
    dialogue = []
    for e in events:
        if e.get("bus", "dialogue") != "dialogue":
            continue
        if e["id"] in speech:
            dialogue += speech[e["id"]]
        else:
            dialogue.append((float(Fraction(event_start(e, seq)) / fps), float(Fraction(event_start(e, seq) + e["duration"]) / fps)))
    dialogue.sort()
    gap = 0.0
    while True:
        merged = []
        for a, b in dialogue:
            if merged and a <= merged[-1][1] + gap:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        if len(merged) <= 400:  # keeps the filter expression bounded for very long talks
            return [tuple(x) for x in merged]
        gap = max(1.0, gap * 2)


def duck_gain(intervals, amplitude, offset):
    """ffmpeg volume expression: smooth ramps down to `amplitude` inside each interval, 1 elsewhere. Intervals must not overlap."""
    terms = []
    for a, b in intervals:
        a, b = a - offset, b - offset
        terms.append(f"clip(min((t-({decimal(a)}))/{DUCK_ATTACK},(({decimal(b)})-t)/{DUCK_RELEASE}),0,1)")
    return f"volume='1-(1-{amplitude})*({'+'.join(terms)})':eval=frame"


def lay(layers, first, args, graph, last, seq, d, origin=0, end=None):
    """Overlays on the picture `last`, in timeline order of the list; `origin` is the frame the picture starts at."""
    fps = ratio(seq["fps"])
    for i, (event, layer) in enumerate(layers, first):
        args += ["-i", str(layer)]
        begin, frames = event_start(event, seq) - origin, event["duration"]
        # The prepared layer is already at sequence fps. Trim in source frames, then
        # put it on the chunk's integer clock. A rounded seconds gate can lose frame zero.
        skip = max(0, -begin)
        if end is not None:
            frames = min(frames, end - origin - begin)
        graph.append(f"[{i}:v]trim=start_frame={skip}:end_frame={frames},"
                     f"settb={fps.denominator}/{fps.numerator},setpts=N+{max(0, begin)}[o{i}]")
        x, y = round(d["width"]*event["rect"][0]), round(d["height"]*event["rect"][1])
        graph.append(f"[{last}][o{i}]overlay=x={x}:y={y}:format=rgb:eof_action=pass:repeatlast=0[v{i}]")
        last = f"v{i}"
    return last


def lay_many(picture, layers, seq, d, cache):
    """More overlays than one call should open: the film is laid stretch by stretch and joined by copying."""
    from fc_picture import TAGGED, TO_RGB
    fps, total = ratio(seq["fps"]), seq["duration"]
    at = lambda e: event_start(e, seq)
    starts = sorted(at(e) for e, _ in layers)
    cuts = sorted({0, total, *(n for n in starts[MOST_INPUTS // 2::MOST_INPUTS // 2] if 0 < n < total)})
    base, parts = file_hash(picture), []
    for a, b in zip(cuts, cuts[1:]):
        here = [(e, p) for e, p in layers if at(e) < b and at(e) + e["duration"] > a]
        def build(out):
            args = [*(["-ss", decimal((Fraction(a) - Fraction(1, 2)) / fps)] if a else []), "-i", str(picture)]
            graph = [f"[0:v]setpts=PTS-STARTPTS,{TO_RGB},format=rgba[v0]"]
            last = lay(here, 1, args, graph, "v0", seq, d, a, b)
            graph.append(f"[{last}]scale=out_color_matrix=bt709:out_range=tv,{TAGGED}[laid]")
            ffmpeg([*args, "-filter_complex", ";".join(graph), "-map", "[laid]", "-an", "-r", str(fps), "-frames:v", str(b - a), *stage_codec(d),
                    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(out)], cache.timeout)
        parts.append(cache.stage("overlays", {"picture": base, "from": a, "to": b, "fps": str(fps), "master": bool(d.get("master")),
                                              "layers": [[file_hash(p), at(e), e["duration"], e["rect"]] for e, p in here]}, ".mp4", build))
    frames = [b - a for a, b in zip(cuts, cuts[1:])]
    return cache.stage("overlaid", {"parts": [file_hash(p) for p in parts], "frames": frames}, ".mp4", lambda out: join(parts, frames, fps, out, cache.timeout))


def loudnorm_mode(log):
    """normalization_type from the last loudnorm JSON block: "linear" or "dynamic" (silent compression), else None."""
    blocks = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", log, re.S)
    return json.loads(blocks[-1]).get("normalization_type") if blocks else None


def measure_loudness(path, timeout, target=-14):
    _, log = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-vn", "-af", f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"], timeout)
    matches = re.findall(r"\{\s*\"input_i\".*?\}", log, re.S)
    require(matches, "Loudness measurement unavailable", "qa_failed")
    return json.loads(matches[-1])


def master(source, out, target, samples, timeout):
    """Bring the mix to `target` LUFS with one gain for the whole film; a limiter catches only the peaks.

    loudnorm alone turns into a compressor as soon as the gain would push a peak over the ceiling, which speech nearly always
    does: it then raises the quiet music between the lines to the level of the voice. It stays as the last resort.
    """
    measured = measure_loudness(source, timeout, target)
    if measured["input_i"] == "-inf":
        os.replace(source, out)  # Silence is reported as silence, never a measured target match.
        return {}
    tail = f"aresample=48000,apad=whole_len={samples},atrim=end_sample={samples}"
    gain, peak = target - float(measured["input_i"]), float(measured["input_tp"])
    for _ in range(4):
        over = max(0.0, peak + gain + 1.5)
        # Oversampled, so the ceiling holds between samples as well.
        limiter = "aresample=192000,alimiter=limit=0.82:attack=3:release=80:level=0:latency=1," if over else ""
        ffmpeg(["-y", "-i", str(source), "-af", f"volume={gain:.2f}dB,{limiter}{tail}", "-c:a", "pcm_s24le", *LARGE_WAV, str(out)], timeout)
        short = target - float(measure_loudness(out, timeout, target)["input_i"])
        if abs(short) <= .3:
            break
        gain += short
    if abs(short) <= 1:
        return {"normalization_type": "limited" if over else "linear", "gain_db": round(gain, 2), "peaks_over_db": round(over, 2)}
    params = (f"loudnorm=I={target}:TP=-1.5:LRA=11:linear=true:measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
              f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:offset={measured['target_offset']}:print_format=json")
    # Default log level: loudnorm prints its JSON at info level; normalization_type says whether it stayed linear.
    _, log = run(["ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", str(source), "-af", f"{params},{tail}", "-c:a", "pcm_s24le", *LARGE_WAV, str(out)], timeout)
    moved = float(measure_loudness(out, timeout, target)["input_i"]) - float(measured["input_i"])
    return {"normalization_type": loudnorm_mode(log), "gain_db": round(moved, 2), "peaks_over_db": round(max(0.0, peak + moved + 1.5), 2)}


def true_peak(path, timeout):
    """The highest peak in dB, between samples as well; a quarter of the time a full loudness measurement takes."""
    _, log = run(["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-i", str(path), "-vn", "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"], timeout)
    found = re.findall(r"Peak:\s*(\S+) dBFS", log)
    require(found, "Peak measurement unavailable", "qa_failed")
    return float(found[-1])


def encode_trial(audio, trial, timeout):
    # Keep the edit list on the sample clock. An intermediate millisecond rounding
    # can change the duration of the last packet when it is copied into the MP4.
    ffmpeg(["-y", "-i", str(audio), "-vn", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movie_timescale", "48000", str(trial)], timeout)


def sound_rate(audio, work, timeout, *, trial=None):
    """192k, or 320k when the AAC encoder would lift a sharp hit over the ceiling, which at 192k can be by 3 dB."""
    if trial is None:
        trial = Path(work) / "sound-trial.m4a"
        encode_trial(audio, trial, timeout)
        peak = true_peak(trial, timeout)
        trial.unlink()
    else:
        peak = true_peak(trial, timeout)
    return "192k" if peak <= -.6 else "320k"


STEMS = {"dialogue": "voices and the clips' own sound", "music": "music, already lowered under speech", "sfx": "effects"}


SOUND_SEEKABLE = (".mp4", ".mov", ".m4v", ".m4a", ".wav")   # these know the place of every sample; the rest is decoded from its start
LARGE_WAV = ("-rf64", "auto")    # a plain WAV ends at 4 GB: about three hours of a part in floating point


def soundtrack(root, project, seq, d, cache, bus=None, gain_db=0.0, *, loudness=None):
    """The mix at its delivery loudness, or one `bus` of it at the same gain, before any limiter: the parts of a master."""
    from fc_audio import audio_window, gain_expression, varispeed
    fps = ratio(seq["fps"])
    samples = round_boundary(Fraction(seq["duration"]) / fps * 48000)
    events = audio_events(project, seq)
    # Crop belongs to the picture. Keep all timing, edge fades, gain curves and sound effects in the key.
    settings = {"events": [{**{k: v for k, v in e.items() if k != "crop"}, "resolved_start": event_start(e, seq)} for e in events],
                "assets": {e["asset"]: {"sha256": project["assets"][e["asset"]]["sha256"], "probe": project["assets"][e["asset"]]["probe"],
                                       **({"voice": project["assets"][e["asset"]]["voice"]["sha256"]} if project["assets"][e["asset"]].get("voice") else {})} for e in events},
                "fps": str(fps), "samples": samples, "lufs": d.get("lufs"), "master": 2, "duck_default": DEFAULT_DUCK_DB,
                "speech": speech_intervals(project, seq)}
    if bus:
        settings.update(bus=bus, gain_db=gain_db)
    from fc_voice import sound_of
    from fc_picture import SEEK_AFTER, SEEK_LEAD
    def build(out):
        def bed(length):
            return ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"], [f"[0:a]atrim=end_sample={length},asetpts=PTS-STARTPTS[silence]"]
        sounds = []       # (input arguments, stream, filters, first sample on the timeline, samples)
        dialogue = dialogue_spans(project, seq, events, settings["speech"])
        heard = [e for e in events if not bus or e.get("bus", "dialogue") == bus]
        for e in heard:
            asset = project["assets"][e["asset"]]
            if e.get("speed_curve"):
                path = varispeed(root, asset, e, fps, cache)
                asset = {"path": str(path.relative_to(Path(root).resolve())), "probe": probe(path)}
                e = copy.deepcopy(e)
                e.pop("speed_curve", None); e.pop("source_remainder", None)
                e["source_in"] = asset["probe"]["start_pts"]
            sound, stream, onto_clock = sound_of(root, asset)
            relative, length = span_seconds(asset, e, fps)
            _, origin = source_clock(asset)
            start_seconds = origin + relative
            late = float(next(s for s in asset["probe"]["streams"] if s["index"] == asset["probe"]["audio_index"]).get("start_time") or 0)
            seek = float(relative) - SEEK_LEAD - max(0.0, late - float(origin))
            # As for pictures: decode from shortly before the sound, not from the start of a long recording for every cut.
            early = ["-ss", f"{seek:.6f}"] if seek > SEEK_AFTER - SEEK_LEAD and sound.suffix.lower() in SOUND_SEEKABLE else []
            opened = ["-copyts", *early, "-protocol_whitelist", "file,pipe", "-i", str(sound)]
            speed = ratio(e.get("speed", {"num": 1, "den": 1}))
            duration = Fraction(e["duration"]) / fps
            n = round_boundary(duration * 48000)
            start_samples = round_boundary(Fraction(event_start(e, seq)) / fps * 48000)
            filters = [*onto_clock, *audio_window(start_seconds, length, 48000), *tempo_filters(speed), "aformat=channel_layouts=stereo"]
            filters += [f"apad=whole_len={n}", f"atrim=end_sample={n}", f"volume={e.get('gain_db',0)}dB"]
            from fc_effects import audio_filters
            gain = gain_expression(e, fps)
            if gain:
                filters.append(gain)
            # Picture effects stay on picture; independent audio owns audio effects.
            if e in seq.get("audio", []) or e.get("id") in {a["id"] for a in seq.get("audio", [])}:
                filters.extend(audio_filters(e.get("effects", [])))
            for direction, frames in (("in", e.get("_fade_in_frames", 0)), ("out", e.get("_fade_out_frames", 0))):
                fade = max(float(Fraction(frames) / fps), e.get("fade", 0), EDGE_FADE_SECONDS if e.get("_edge_" + direction) else 0)
                if fade:
                    filters.append(f"afade=t={direction}:st={0 if direction=='in' else decimal(duration-Fraction(str(fade)))}:d={fade}")
            duck = e.get("duck_db", DEFAULT_DUCK_DB)
            if e.get("bus") == "music" and duck < 0 and dialogue:
                # Smooth ramps follow the speech, not the whole clip; duck_db 0 keeps the music level.
                filters.append(duck_gain(dialogue, round(10 ** (duck / 20), 4), float(Fraction(event_start(e, seq)) / fps)))
            sounds.append((opened, stream, filters, start_samples, n))
        groups, size = [[]], 0
        for one in sorted(sounds, key=lambda x: x[3]) if len(sounds) > MOST_INPUTS else sounds:
            weight = sum(len(f) + 1 for f in one[2]) + 80
            if groups[-1] and (len(groups[-1]) >= MOST_INPUTS or size + weight > MOST_GRAPH):
                groups.append([])
                size = 0
            groups[-1].append(one)
            size += weight

        def mixed(group, length, origin, tail, codec, target):
            args, graph = bed(length)
            labels = ["[silence]"]
            for i, (opened, stream, filters, at, _) in enumerate(group, 1):
                args += opened
                graph.append(f"[{i}:{stream}]" + ",".join([*filters, f"adelay={at - origin}S:all=1"]) + f"[a{i}]")
                labels.append(f"[a{i}]")
            graph.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:dropout_transition=0,atrim=end_sample={length}{tail}[mix]")
            ffmpeg([*args, "-filter_complex", ";".join(graph), "-map", "[mix]", "-c:a", codec, *LARGE_WAV, str(target)], cache.timeout)

        level = 0
        while len(groups) > 1:
            # Each part is written in floating point over its own stretch only, so the sum below is the sum of all the sounds.
            parts = []
            for i, group in enumerate(groups):
                first, last = min(x[3] for x in group), min(samples, max(x[3] + x[4] for x in group))
                part = out.with_name(f"part{level}-{i}.wav")
                mixed(group, max(1, last - first), first, "", "pcm_f32le", part)
                parts.append((["-i", str(part)], "a:0", ["aresample=48000"], first, last - first))
            groups, level = [parts[i:i + MOST_INPUTS] for i in range(0, len(parts), MOST_INPUTS)], level + 1
        tail = f",volume={gain_db}dB" if bus else ",alimiter=limit=0.95:level=0:latency=1"
        target = d.get("lufs")
        if bus:
            # Floating point: a part may pass full scale where the limiter of the mix would have caught it.
            mixed(groups[0], samples, 0, tail, "pcm_f32le", out)
            return
        intermediate = out.with_name("unmastered.wav")
        mixed(groups[0], samples, 0, tail, "pcm_s24le", intermediate)
        if target is None:
            os.replace(intermediate, out)
        else:
            loudness.update(master(intermediate, out, target, samples, cache.timeout))
    # The stems need the gain even on a cache hit. A separate file could be
    # lost between a preview and the master, silently resetting it to 0 dB.
    if loudness is None:
        loudness = {}
    return cache.stage("stem" if bus else "mix", settings, ".wav", build,
                       details=loudness if not bus and d.get("lufs") is not None else None)


def verify_video(path, seq, d, timeout=300, *, stills=None):
    p = probe(path)
    fps = ratio(seq["fps"])
    require(p.get("width") == d["width"] and p.get("height") == d["height"], "Output dimensions differ", "qa_failed")
    require(Fraction(p["fps"]) == fps, "Output frame rate differs", "qa_failed")
    # Count the decoded frames and check their presentation times in the same pass.
    # A single delayed picture can leave both the average rate and count unchanged.
    out, _ = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts:frame_side_data=",
                  "-of", "default=noprint_wrappers=1", str(path)], timeout)
    step = 1 / (fps * Fraction(p["time_base"]))
    frames, first, previous = 0, None, None
    for match in re.finditer(r"^pts=(-?\d+)$", out, re.M):
        pts = int(match[1])
        if first is None:
            first = pts
        # Relative to the first PTS, rounding each endpoint can cost up to one tick.
        error = abs((pts - first) * step.denominator - frames * step.numerator)
        require((previous is None or pts > previous) and error <= step.denominator,
                f"Off-grid presentation time at frame {frames}", "qa_failed")
        previous = pts
        frames += 1
    require(frames == seq["duration"], f"Expected {seq['duration']} frames, decoded {frames}", "qa_failed")
    require(p["has_audio"], "Expected mixed audio track missing", "qa_failed")
    audio = next(s for s in p["streams"] if s["codec_type"] == "audio")
    expected = float(Fraction(seq["duration"]) / fps)
    tolerance = max(1024/48000, 1/float(fps)) + .002
    # The cadence check is relative to frame zero. An edit list can delay the whole picture.
    if audio.get("start_time") is not None:
        skew = first * Fraction(p["time_base"]) - Fraction(audio["start_time"])
        require(abs(skew) <= tolerance, "Picture and sound start times differ", "qa_failed")
    require(abs(float(audio.get("duration", expected))-expected) <= tolerance,
            "Audio duration differs from picture", "qa_failed")
    # One strict decode for errors, loudness and (while rendering) review pictures.
    # select runs after decoding, so this checks the frames between stills too.
    review = []
    if stills:
        from fc_qa import _select
        review = ["-map", "0:v:0", "-vf", f"select='{_select(stills)}',scale=640:-2", "-fps_mode", "passthrough", "review/%06d.jpg",
                  "-map", "0:a:0"]
    _, loud = ffmpeg(["-nostats", "-xerror", "-i", str(Path(path).resolve()), *review,
                      "-af", "loudnorm=print_format=json", "-f", "null", "-"], timeout, Path(path).parent, loglevel="level+info")
    require(not re.search(r"^(?:\[[^\n]+\] )?\[(error|fatal|panic)\]", loud, re.M), "Output decode errors", "qa_failed")
    measurements = re.findall(r"\{\s*\"input_i\".*?\}", loud, re.S)
    measurement = json.loads(measurements[-1]) if measurements else None
    if d.get("lufs") is not None and measurement and measurement["input_i"] != "-inf":
        require(abs(float(measurement["input_i"])-d["lufs"]) <= 1.5, "Delivered loudness outside target tolerance", "qa_failed")
        require(float(measurement["input_tp"]) <= -.5, "Delivered audio exceeds true peak ceiling", "qa_failed")
    return {"status": "PASS", "decoded_frames": frames, "probe": p, "loudness": measurement,
            "review": "Technical verification only; actual picture, joins, speech meaning and sound need scoped review."}


def check_master(path, seq, d, timeout):
    p = probe(path)
    out, errors = run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries", "stream=nb_read_packets,codec_name", "-of", "json", str(path)], timeout)
    found = json.loads(out)["streams"][0]
    require(found["codec_name"] == "prores" and int(found["nb_read_packets"]) == seq["duration"] and (p["width"], p["height"]) == (d["width"], d["height"])
            and Fraction(p["fps"]) == ratio(seq["fps"]) and p["has_audio"] and not errors.strip(), f"{path.name} differs from the film", "qa_failed")


def take_lock(lock, root, project):
    """Create the per-project render lock. A lock whose recorded owner process is provably gone is reclaimed; any other is reported with its facts."""
    from fc_jobs import job_identity, process_token
    for attempt in (0, 1):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            try:
                owner = json.loads(lock.read_text())
            except (OSError, ValueError):
                owner = {}
            pid, token = owner.get("pid"), owner.get("process_token")
            gone = type(pid) is int and token is not None and process_token(pid) != token
            if gone and attempt == 0:
                lock.unlink(missing_ok=True)
                continue
            age = round(time.time() - lock.stat().st_mtime) if lock.exists() else 0
            state = "its owner process is gone" if gone else "its owner is still running" if token is not None else "its owner cannot be checked on this system"
            raise FrameCutError("busy", f"A render holds {lock.relative_to(Path(root).resolve()).as_posix()} (pid {pid}, {age} s old; {state}). "
                                "Remove the file only after confirming no render of this project is running.") from None
        try:
            os.write(fd, json.dumps({"pid": os.getpid(), "process_token": process_token(os.getpid()), "project_hash": fingerprint(project),
                                     "job": job_identity()}).encode())
        except BaseException:
            # An interrupt (SIGTERM, Ctrl-C) between creating and filling the lock must not leave it behind.
            os.close(fd)
            lock.unlink(missing_ok=True)
            raise
        os.close(fd)
        return


FATAL_WARNINGS = {"mask_gap", "clipped_word", "partial_segment", "subframe_word", "kinetic_requires_word_timing", "captions_without_timing",
                  "caption_layout_overflow", "caption_text_collision", "unbound_motion", "font_missing_glyphs"}


def final_blockers(warnings, seq):
    """Warnings that stop a final. A spoken word with no time is dropped from captions, so it blocks whenever captions are on."""
    captions_on = bool(seq.get("captions", {}).get("enabled"))
    return [w for w in warnings if w["code"] in FATAL_WARNINGS or (captions_on and w["code"] == "unknown_timing")]


def blocker_detail(blockers):
    """Codes with a few concrete locations, so the agent can name the cue or word to repair."""
    parts = []
    for code in sorted({w["code"] for w in blockers}):
        examples = [w for w in blockers if w["code"] == code][:3]
        where = "; ".join(str(w.get("text") or w.get("word") or w.get("event") or w.get("clip") or "")[:60] + (f" @frame {w['start']}" if "start" in w else "")
                          for w in examples).strip("; ")
        parts.append(code + (f" ({where})" if where else ""))
    return ", ".join(parts)


# Disk estimate for one render (audit K-2, 2026-12-02), measured against libx264 on 1080x1920 noise and test footage:
# the CRF 16 yuv444p cache stages (one per clip plus the assembly) came to about 1.4 x and the CRF 18 delivery to about
# 1.1 x the source's bits per pixel, so each clip's rates follow its own source with floors for clean or unknown sources.
STAGE_BITS_PER_PIXEL = 0.6
DELIVERY_BITS_PER_PIXEL = 0.35
PCM_BYTES_PER_SECOND = 48000 * 2 * 3  # 24-bit stereo WAV stages
AUDIO_STAGE_COPIES = 4  # per-clip stages, unmastered and mastered mix
FIXED_OVERHEAD_BYTES = 64 * 1024**2  # review stills, captions, receipts, FFmpeg scratch
SAFETY_FACTOR = 1.5


PRORES_BITS_PER_PIXEL = 5  # measured 4.85 for 422 HQ on 960x540 at 30 fps (2026-12-24); larger frames need less
MASTER_STAGE_FACTOR = 3


def has_words(seq):
    return bool(seq.get("texts") or seq.get("captions", {}).get("enabled"))


def stage_codec(d):
    """The inner copies between the source and the delivery; a master keeps them finer and in 10 bits."""
    from fc_picture import STAGE, MASTER_STAGE
    return MASTER_STAGE if d.get("master") else STAGE


def source_bits_per_pixel(asset):
    """The source's own video bits per pixel per frame, or None when the probe cannot tell (stills, missing rate)."""
    info = (asset or {}).get("probe", {})
    if info.get("kind") != "video":
        return None
    stream = next((s for s in info.get("streams", []) if s.get("index") == info.get("video_index")), {})
    try:
        rate, fps = float(stream.get("bit_rate") or 0), float(Fraction(info.get("fps") or "0/1"))
        pixels = int(info["width"]) * int(info["height"])
    except (KeyError, ValueError, ZeroDivisionError):
        return None
    return rate / (pixels * fps) if rate > 0 and fps > 0 and pixels > 0 else None


def estimate_render_bytes(seq, d, assets=None, mode="final"):
    """Upper estimate of the disk one render writes (new cache stages plus the published bundle), with margin."""
    assets = assets or {}
    frames = int(seq["duration"])
    seconds = float(Fraction(frames) / ratio(seq["fps"]))
    pixels = int(d["width"]) * int(d["height"])
    def rates(event):
        source = source_bits_per_pixel(assets.get(event.get("asset")))
        if source is None:
            return STAGE_BITS_PER_PIXEL, DELIVERY_BITS_PER_PIXEL
        return min(6.0, max(STAGE_BITS_PER_PIXEL, 2 * source + 0.2)), min(4.0, max(DELIVERY_BITS_PER_PIXEL, 1.2 * source))
    covered, bits = 0, 0.0
    for clip in seq.get("clips", []):
        stage, delivery = rates(clip)
        length = int(clip["duration"])
        covered += length
        bits += pixels * length * (2 * stage + delivery)  # clip stage, assembly, delivery
    bits += pixels * max(0, frames - covered) * (2 * STAGE_BITS_PER_PIXEL + DELIVERY_BITS_PER_PIXEL)
    for e in seq.get("overlays", []):
        bits += pixels * e["rect"][2] * e["rect"][3] * int(e["duration"]) * rates(e)[0]
    audio = seconds * PCM_BYTES_PER_SECOND * AUDIO_STAGE_COPIES
    if mode == "master":
        # Stages at a higher rate, one or two ProRes files, and three parts twice (cache and bundle) in 32 bits.
        bits = bits * MASTER_STAGE_FACTOR + pixels * frames * PRORES_BITS_PER_PIXEL * (2 if has_words(seq) else 1)
        audio += seconds * 48000 * 2 * 4 * len(STEMS) * 2
    return int((bits / 8 + audio + FIXED_OVERHEAD_BYTES) * SAFETY_FACTOR)


DISK_BUDGET_MB = 2048


def disk_preflight(root, seq, d, max_disk_mb, assets=None, mode="final"):
    """Stop only when the render cannot fit; a free-space figure below the cache budget is reported, not fatal."""
    need = estimate_render_bytes(seq, d, assets, mode)
    free = shutil.disk_usage(Path(root)).free
    mb = lambda n: max(1, round(n / 1024**2))
    if max_disk_mb is None:
        # The film decides: a fixed budget stopped a long render only after all its pictures had been made.
        cache = Path(root) / ".framecut"
        held = sum(p.stat().st_size for p in cache.rglob("*") if p.is_file()) if cache.is_dir() else 0
        max_disk_mb = max(DISK_BUDGET_MB, mb(need + held))
    require(free >= need, f"Not enough free disk for this render: it needs about {mb(need)} MB (estimate with margin) "
            f"and {mb(free)} MB are free. Free some space, clear unused .framecut cache, or render a shorter or smaller preview.",
            "resource_limit")
    low = free < max_disk_mb * 1024**2
    return {"status": "low_headroom" if low else "ok", "estimated_mb": mb(need), "free_mb": mb(free), "budget_mb": max_disk_mb,
            "note": ("Free space is below the cache budget; this render fits, but later renders may need cache clearing."
                     if low else "Free space covers the estimate and the cache budget.")}


# Render time model (2026-12-14, evaluation P0-2), measured in the Claude cloud sandbox (4 cores, FFmpeg -threads 2) on a
# 1080x1920 25 fps source rendered to 1080x1920: a clip stage (decode, Pillow transform, x264 veryfast CRF 16 yuv444p) took
# 0.056 s per frame per megapixel of source plus delivery, and the rest of a final (medium encode, verification, review
# stills) about 0.03 s per delivery megapixel-frame. "typical_seconds" uses these figures; each step's time budget is
# BUDGET_FACTOR times its own typical time, at least 600 s, so a slower computer still finishes, while a hung step is
# stopped by the stall watchdog (fc_media.STALL_SECONDS) long before its budget ends.
SECONDS_PER_MEGAPIXEL_FRAME = {"clip_stage": 0.056, "still_stage": 0.012, "assembly": 0.008, "preview": 0.006, "final": 0.012, "master": 0.03, "verify": 0.004, "stills": 0.003}
BUDGET_FACTOR = 8
MIN_STEP_SECONDS, MAX_STEP_SECONDS = 600, 43200
JOB_THRESHOLD_SECONDS = 300  # longer renders start as a background job: host shells often stop a command after ten minutes


def estimate_render_time(seq, d, mode="preview", assets=None):
    """Typical seconds per step of one uncached render, the step budget and whether to run it as a background job."""
    assets = assets or {}
    k = SECONDS_PER_MEGAPIXEL_FRAME
    out_mp = d["width"] * d["height"] / 1e6
    frames = int(seq["duration"])

    def source_mp(event):
        probe = (assets.get(event.get("asset")) or {}).get("probe", {})
        return probe.get("width", d["width"]) * probe.get("height", d["height"]) / 1e6

    def rate(event):
        """A still is computed again only where it changes; one with moving grain changes on every frame."""
        still = (assets.get(event.get("asset")) or {}).get("probe", {}).get("kind") == "image"
        return k["still_stage" if still and not moves(event.get("effects") or []) else "clip_stage"]
    steps = []
    for event in seq.get("clips", []):
        total = event["duration"] * (source_mp(event) + out_mp) * rate(event)
        parts = len(sections(assets.get(event.get("asset")) or {"kind": "video"}, event))
        steps += [(f"picture:{event['id']}", total / parts)] * parts
    for event in seq.get("overlays", []):
        area = out_mp * event["rect"][2] * event["rect"][3]
        steps.append((f"overlay:{event['id']}", event["duration"] * (source_mp(event) + area) * rate(event)))
    if len(seq.get("clips", [])) != 1:
        steps.append(("assembly", frames * out_mp * k["assembly"]))
    steps.append(("encode", frames * out_mp * k["preview" if mode == "preview" else "final"]))
    if mode == "master":
        steps.append(("master", frames * out_mp * k["master"]))
    steps += [(f"verify:{n}", frames * out_mp * k["verify"]) for n in ("frames", "errors", "loudness")]
    steps.append(("review_stills", frames * out_mp * k["stills"]))
    side_by_side = sum(seconds for name, seconds in steps if name.startswith(("picture:", "overlay:")))
    typical = sum(seconds for _, seconds in steps) - side_by_side * (1 - 1 / picture_workers())
    longest = max(steps, key=lambda s: s[1])
    budget = int(min(MAX_STEP_SECONDS, max(MIN_STEP_SECONDS, math.ceil(longest[1] * BUDGET_FACTOR))))
    return {"typical_seconds": round(typical), "longest_step": longest[0], "longest_step_seconds": round(longest[1], 1),
            "step_timeout_seconds": budget, "stall_seconds": STALL_SECONDS, "background_job_recommended": typical > JOB_THRESHOLD_SECONDS,
            "basis": "Measured 2026-12-14 and 2026-12-23 in the Claude cloud sandbox; pictures are made side by side; cached stages are not subtracted, and footage or a "
                     "computer slower than that can take several times longer. The step budget covers it; a hung step is "
                     "stopped after stall_seconds without progress."}


def review_stills(seq):
    """Keep short reviews complete. On a long edit spread whole boundary pairs across the film."""
    events = [*seq["clips"], *seq.get("overlays", []), *seq.get("texts", [])]
    starts = sorted({event_start(e, seq) for e in events})
    frames = {0, seq["duration"] - 1}
    middles = {event_start(e, seq) + e["duration"] // 2 for e in events}
    all_frames = frames.union(starts, (max(0, t - 1) for t in starts), middles)
    if len(all_frames) <= 100:
        return sorted(all_frames)
    # Reserve two places for the ends, then take up to 49 pairs, including the latest entry.
    if len(starts) > 49:
        starts = [starts[round(i * (len(starts) - 1) / 48)] for i in range(49)]
    for start in starts:
        frames.update((max(0, start - 1), start))
    middles = sorted(middles - frames)
    room = 100 - len(frames)
    if not room:
        return sorted(frames)
    if len(middles) > room:
        middles = [middles[(2 * i + 1) * len(middles) // (2 * room)] for i in range(room)]
    return sorted(frames.union(middles))


def render_preflight(project, root, deliverable_id, out_relative, mode="preview", max_disk_mb=None):
    """The refusals a render makes before any work, so a background job is not started only to fail."""
    plan = compile_project(project, root, deliverable_id)
    seq, d = plan["sequence"], plan["deliverable"]
    blockers = final_blockers(plan["warnings"], seq)
    if mode != "preview":
        require(project.get("authorization"), "Record the user's existing instruction covering this final", "authorization_missing")
        require(not blockers, f"Resolve blocking warnings before final ({d['id']}): " + blocker_detail(blockers), "qa_failed")
    output = confined_output(root, out_relative)
    require(not output.exists(), "Output directory already exists; use a new revision path")
    require(output != Path(root).resolve(), "Cannot overwrite project root")
    require(max_disk_mb is None or max_disk_mb >= 64, "Render disk budget must be at least 64 MB", "resource_limit")
    return plan, seq, d, output


def render(project, root, deliverable_id, out_relative, mode="preview", timeout=None, max_disk_mb=None):
    """Render a deliverable; mode `master` is a final with a ProRes file, a copy without words and the sound in parts. `timeout` is each step's budget in seconds; None takes it from the time estimate."""
    plan, seq, d, output = render_preflight(project, root, deliverable_id, out_relative, mode, max_disk_mb)
    estimate = estimate_render_time(seq, d, mode, project["assets"])
    timing = {**{k: estimate[k] for k in ("typical_seconds", "longest_step", "step_timeout_seconds", "stall_seconds")},
              "timeout_source": "explicit" if timeout else "estimate", "stages": {}}
    if timeout:
        timing["step_timeout_seconds"] = timeout
    timeout = timing["step_timeout_seconds"]
    disk = disk_preflight(root, seq, d, max_disk_mb, project["assets"], mode)
    work_d = {**d, "master": True} if mode == "master" else d
    env = capabilities()
    from fc_effects import catalogue_info
    env["effect_catalogue_hash"] = catalogue_info()["catalogue_hash"]
    env["adapter_hash"] = fingerprint({p.name: file_hash(p) for p in Path(__file__).parent.glob('*.py')})
    if ass_events(plan["ass"]):
        font_file = (caption_font(seq.get("captions", {}).get("font", "DejaVu Sans")) or ("",))[0]
        if font_file and Path(font_file).is_file():
            env["font"] = {"requested": seq.get("captions", {}).get("font", "DejaVu Sans"), "sha256": file_hash(font_file)}
    require(env.get("h264_aac"), "FFmpeg with libx264/AAC required", "missing_capability")
    for name in ("overlay", "xfade", "loudnorm", "amix", "atempo"):
        require(env.get("filters", {}).get(name), f"FFmpeg filter unavailable: {name}", "missing_capability")
    # libass is needed only when captions or titles are burned in (Homebrew FFmpeg ships without it).
    burn_text = ass_events(plan["ass"])
    require(not burn_text or env.get("filters", {}).get("ass"), LIBASS_MISSING, "missing_capability")
    cache = Cache(root, project["id"], env, timeout)
    # Hold a render lock per project; revisions may continue, but publishing is bound to this immutable hash.
    lock = cache.root.parent / "render.lock"
    take_lock(lock, root, project)
    try:
        cache.watch(root, project)
        started = time.monotonic()

        def timed(label, since):
            timing["stages"][label] = round(time.monotonic() - since, 3)
            return time.monotonic()
        mark = started
        ready = pictures(root, project, seq, work_d, cache)
        picture = base_picture(root, project, seq, work_d, cache, ready)
        mark = timed("picture", mark)
        mastered = {}
        audio = soundtrack(root, project, seq, d, cache, loudness=mastered)
        stems = {bus: soundtrack(root, project, seq, d, cache, bus, mastered.get("gain_db", 0.0)) for bus in STEMS} if mode == "master" else {}
        # The ProRes outputs need the uncompressed mix. Otherwise the measured
        # track can go straight into the MP4, even after a picture-only revision.
        trial = None
        if mode != "master" and d.get("lufs") is not None:
            trial = cache.stage("aac", {"mix": file_hash(audio)}, ".m4a", lambda out: encode_trial(audio, out, timeout))
        mark = timed("audio", mark)
        layers = [(e, ready[e["id"]]) for e in seq.get("overlays", [])]
        if len(layers) > MOST_INPUTS:
            picture, layers = lay_many(picture, layers, seq, work_d, cache), []
        require(sum(p.stat().st_size for p in cache.root.rglob('*') if p.is_file()) <= disk["budget_mb"] * 1024**2,
                "Cache exceeds render disk budget; retain accepted artifacts and explicitly clear unused cache", "resource_limit")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".framecut-render-", dir=output.parent) as tmp:
            work = Path(tmp)
            rate = sound_rate(audio, work, timeout, trial=trial) if d.get("lufs") is not None else "192k"
            copy_trial = trial is not None and rate == "192k"
            args = ["-i", str(picture), "-i", str(trial if copy_trial else audio)]
            codec = ["-c:a", "copy", "-b:a", rate] if copy_trial else ["-c:a", "aac", "-b:a", rate, "-ar", "48000"]
            from fc_picture import TAGGED, TO_RGB
            graph = [f"[0:v]setpts=PTS-STARTPTS,{TO_RGB},format=rgba[v0]"]
            last = "v0"
            fps = ratio(seq["fps"])
            last = lay(layers, 2, args, graph, last, seq, d)
            # An output -frames:v limit can stop the mux before the final AAC packet
            # or PCM samples. Bound the picture alone and let the mix run to its end.
            graph.append(f"[{last}]trim=end_frame={seq['duration']}[bounded]")
            last = "bounded"
            text_pass = f"{writing_filter(work, plan)}," if burn_text else ""
            films = {}
            if mode == "master":
                films = {"master.mov": text_pass, **({"master-textless.mov": ""} if burn_text else {})}
                graph.append(f"[{last}]split={len(films) + 1}[film]" + "".join(f"[copy{i}]" for i in range(len(films))))
                last = "film"
                for i, words in enumerate(films.values()):
                    graph.append(f"[copy{i}]{words}scale=out_color_matrix=bt709:out_range=tv,format=yuv422p10le,{TAGGED}[master{i}]")
            graph.append(f"[{last}]{text_pass}scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,{TAGGED}[final]")
            tags = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
            prores = [part for i, name in enumerate(films) for part in (
                "-map", f"[master{i}]", "-map", "1:a:0", "-r", str(fps), "-c:v", "prores_ks", "-profile:v", "3",
                "-vendor", "apl0", "-c:a", "pcm_s24le", "-ar", "48000", *tags, name)]
            ffmpeg([*args, "-filter_complex", ";".join(graph), "-map", "[final]", "-map", "1:a:0",
                    "-r", str(fps), "-c:v", "libx264", "-preset", "veryfast" if mode == "preview" else "medium", "-crf", "20" if mode == "preview" else "18",
                    *codec, "-movflags", "+faststart", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "video.mp4", *prores], timeout, work)
            (work / "captions.ass").write_text(plan["ass"], encoding="utf-8")
            mark = timed("overlays_and_encode", mark)
            from fc_jobs import checkpoint
            checkpoint("verification")
            (work / "review").mkdir()
            stills = review_stills(seq)
            checks = verify_video(work / "video.mp4", seq, d, timeout, stills=stills)
            if mode == "master":
                (work / "stems").mkdir()
                for bus, path in stems.items():
                    shutil.copyfile(path, work / "stems" / f"{bus}.wav")
                for name in films:
                    check_master(work / name, seq, d, timeout)
            mark = timed("verify", mark)
            checks["loudnorm_mode"] = mastered.get("normalization_type")
            if checks["loudnorm_mode"] == "dynamic":
                plan["warnings"].append({"code": "loudness_dynamic", "message": "loudnorm fell back to dynamic compression to reach the target; "
                                         "lower the mix peaks or the music, then render again to keep the dynamics"})
            subtitles = sidecars(plan["captions"])
            qa = subtitles["qa"]
            issues = qa.get("errors", []) + qa.get("warnings", [])
            for message in issues[:3]:
                plan["warnings"].append({"code": "caption_qa", "status": qa["status"], "message": message,
                                         "total": len(issues), "details": "caption-qa.json"})
            for ext in ("srt", "vtt"):
                (work / f"captions.{ext}").write_text(subtitles[ext], encoding="utf-8")
            atomic_json(work / "caption-qa.json", subtitles["qa"])
            atomic_json(work / "source-map.json", plan["source_map"])
            atomic_json(work / "project.json", project)
            atomic_json(work / "projection.json", {k: v for k, v in plan.items() if k != "ass"})
            extracted = sorted((work / "review").glob("*.jpg"))
            require(len(extracted) == len(stills), f"Extracted {len(extracted)} review stills, expected {len(stills)}", "render_failed")
            for path, n in zip(extracted, stills):
                os.rename(path, work / "review" / f"frame-{n:08d}.jpg")
            mark = timed("review_stills", mark)
            receipt = {"schema_version": 1, "engine": VERSION, "plugin_version": plugin_version(), "status": "render_complete", "mode": mode,
                       "project_id": project["id"], "project_revision": project["revision"], "project_hash": fingerprint(project),
                       "deliverable": d, "sequence": seq["id"], "technical": checks, "warnings": plan["warnings"],
                       "visual_audio_review": {"status": "NOT_RUN", "note": "Inspect actual media and record scope; encoder success is not acceptance."},
                       "disk": disk, "timing": timing, "cache_hits": cache.hits, "cache_built": cache.built, "elapsed_seconds": round(time.monotonic()-started, 3),
                       "environment": env, "files": {p.relative_to(work).as_posix(): file_hash(p) for p in work.rglob('*') if p.is_file()}}
            if mode == "master":
                receipt["master"] = {"files": list(films), "stems": STEMS, "gain_db": mastered.get("gain_db", 0.0),
                                     "peaks_over_db": mastered.get("peaks_over_db", 0.0),
                                     "note": "The parts carry the gain of the mix and no limiter: together they are the mix, except on peaks the limiter lowered."}
            atomic_json(work / "receipt.json", receipt)
            require(not output.exists(), "Output created concurrently")
            from fc_jobs import checkpoint
            checkpoint("publishing")
            validate(project, root, True)
            os.rename(work, output)
        return {"status": "render_complete", "output": out_relative, "receipt": f"{out_relative}/receipt.json", "cache_hits": cache.hits,
                "cache_built": cache.built, "review_status": "NOT_RUN", "warnings": plan["warnings"], "disk": disk, "timing": timing}
    finally:
        lock.unlink(missing_ok=True)


def validate_review(evidence):
    require(isinstance(evidence, dict), "Review must be an object")
    require(all(isinstance(evidence.get(k), str) and evidence[k].strip() for k in ("reviewer", "scope", "observations")),
            "Review needs reviewer, actual scope and observations")
    require(evidence.get("outcome") in ("pass", "needs_revision", "blocked"), "Invalid review outcome")
    require(type(evidence.get("audio_heard")) is bool and type(evidence.get("picture_watched")) is bool,
            "Declare what was actually heard/watched")
    require(evidence.get("coverage", "sampled") in ("sampled", "full"), "Review coverage must be sampled or full")
    if evidence.get("audio_intentionally_silent") is not None:
        require(type(evidence["audio_intentionally_silent"]) is bool, "Silent-delivery declaration must be boolean")
    return evidence


def delivery_readiness(review, receipt=None):
    if receipt is not None:
        if receipt.get("mode") not in ("final", "master"):
            return {"status": "PREVIEW_ONLY", "reason": "A preview bundle skips the final gates; render with --mode final to deliver"}
        blocked = sorted({w["code"] for w in receipt.get("warnings", []) if w.get("code") in FATAL_WARNINGS})
        if blocked:
            return {"status": "BLOCKED", "reason": "Receipt carries blocking warnings: " + ", ".join(blocked)}
    if review.get("status") == "NOT_RUN":
        return {"status": "REVIEW_REQUIRED", "reason": "Actual picture/audio review has not been recorded"}
    validate_review(review)
    if review["outcome"] != "pass":
        return {"status": "BLOCKED", "reason": review["outcome"]}
    if receipt and any(w.get("code") == "mask_reuse" for w in receipt.get("warnings", [])) and review.get("mask_reuse_checked") is not True:
        return {"status": "REVIEW_REQUIRED", "reason": "Check all unmasked uses of protected footage and record mask_reuse_checked"}
    complete = review.get("coverage") == "full" and review["picture_watched"] and (review["audio_heard"] or review.get("audio_intentionally_silent") is True)
    return {"status": "READY" if complete else "REVIEW_REQUIRED", "reason": "Recorded full review passed" if complete else "Passing sampled/incomplete review does not cover the full film"}


def verify_delivery(project, root, relative):
    folder = confined(root, relative)
    receipt = read_json(folder / "receipt.json")
    require(receipt["project_hash"] == fingerprint(project), "Delivery belongs to a different project revision", "stale_revision")
    for relative_path, expected in receipt["files"].items():
        path = confined(folder, relative_path, True)
        require(file_hash(path) == expected, f"Delivery content changed: {relative_path}", "qa_failed")
    seq = next(s for s in project["sequences"] if s["id"] == receipt["sequence"])
    checks = verify_video(folder / "video.mp4", seq, receipt["deliverable"],
                          estimate_render_time(seq, receipt["deliverable"], receipt.get("mode", "preview"), project["assets"])["step_timeout_seconds"])
    review = receipt["visual_audio_review"]
    if (folder / "review-evidence.json").exists():
        evidence = read_json(confined(folder, "review-evidence.json", True))
        require(evidence.get("project_hash") == fingerprint(project) and evidence.get("video_hash") == file_hash(folder / "video.mp4"), "Review belongs to stale media", "stale_revision")
        review = evidence["evidence"]
    rendered_by = {"engine": receipt.get("engine"), "plugin_version": receipt.get("plugin_version")}
    return {"status": "PASS", "project_revision": project["revision"], "technical": checks,
            "rendered_by": rendered_by, "verified_by": {"engine": VERSION, "plugin_version": plugin_version()},
            "visual_audio_review": review, "delivery_readiness": delivery_readiness(review, receipt),
            "acceptance": "Readiness reflects recorded review, not independent proof or user acceptance"}
