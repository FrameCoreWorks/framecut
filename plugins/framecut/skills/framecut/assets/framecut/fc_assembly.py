"""plan-assembly: an editor's assembly list in seconds, compiled into FrameCut's typed operations.

The list names each shot by asset and source seconds (`in`/`out`), in order, with gain, fades and transitions, an intro
and an outro, and independent audio placed at timeline seconds or against a clip. The planner does the frame and PTS
arithmetic once, with the engine's own rounding, validates the result with the engine's own `apply` path, writes the
operations and a table of what each shot became, and saves nothing: `apply --dry-run`, then `apply`, commit it as one
revision. The project model, its PTS time map and the closed operation set are unchanged: this compiles intent into
the operations an author would otherwise write by hand.
"""
from __future__ import annotations

import copy
import re
from fractions import Fraction

from fc_captions import CAPTION_FONT
from fc_core import FrameCutError, apply_operations, event_start, identifier, keys, number, ratio, require, round_boundary
from fc_time import fraction_data

SPEC_FIELDS = ("sequence", "fps", "motion", "place", "replace", "background", "music", "intro", "clips", "outro", "cutaways", "audio", "deliverable")
CLIP_FIELDS = ("id", "asset", "in", "out", "seconds", "speed", "gain_db", "mute", "fit", "crop", "transition",
               "picture_fade_in", "picture_fade_out", "fade", "note")
MUSIC_CLIP_FIELDS = ("bars", "beats", "until", "hit")
LINE_FIELDS = ("lines", "drop", "tighten")
AUDIO_FIELDS = ("id", "asset", "in", "out", "at", "anchor", "until_end", "gain_db", "fade", "bus", "duck_db", "note")
KEPT_FROM_EXISTING = ("captions", "background", "editorial", "texts", "overlays")
MAX_SHOTS = 1000


def _seconds(value, name, low=0, high=864000):
    number(value, name, low, high)
    return Fraction(str(value))


def _rate(value, name, low=Fraction(0), high=Fraction(10**9)):
    """A rate written as 25, "25", "30000/1001" or {"num": 30000, "den": 1001}."""
    if isinstance(value, dict):
        rate = ratio(value)
    elif type(value) is int:
        rate = Fraction(value)
    else:
        require(isinstance(value, str) and re.fullmatch(r"\d{1,9}(/\d{1,9})?", value) and not value.endswith("/0"),
                f"{name}: expected a rate such as 25, \"30000/1001\" or {{\"num\": 30000, \"den\": 1001}}")
        rate = Fraction(value)
    require(low < rate <= high, f"{name}: outside {low}..{high}")
    return rate


def _source(asset, start_seconds):
    """Source PTS for asset-relative seconds, exactly as the engine README prescribes: start_pts + round(s / time_base)."""
    tb = Fraction(asset["probe"]["time_base"])
    pts = asset["probe"]["start_pts"] + round_boundary(start_seconds / tb)
    return pts, (pts - asset["probe"]["start_pts"]) * tb


def _by_lines(project, item, shot_id, warnings, readings):
    """The clip items a list entry stands for: itself, or one per passage when it names read-speech lines."""
    if not isinstance(item, dict) or not any(f in item for f in LINE_FIELDS):
        return [(item, None)]
    require("lines" in item, f"{shot_id}: drop and tighten work with \"lines\"")
    require(not any(f in item for f in ("in", "out", "seconds")), f"{shot_id}: \"lines\" sets in and out; leave in, out and seconds away")
    require(item.get("asset") in project["analyses"], f"{shot_id}: no transcript for {item.get('asset')}; transcribe it or import one first", "needs_transcript")
    from fc_speech import expand_lines, line_index
    name = item["asset"]
    if name not in readings:
        readings[name] = line_index(project["analyses"][name])
    length = project["assets"][name]["probe"]["duration"]
    cuts, notes = expand_lines(project["analyses"][name], item["lines"], item.get("drop", ()), item.get("tighten"),
                               float(length), index=readings[name])
    warnings += [f"{shot_id}: {n}" for n in notes]
    base = {k: v for k, v in item.items() if k not in LINE_FIELDS}
    result = []
    for n, cut in enumerate(cuts):
        piece = {**base, "id": shot_id if n == 0 else f"{shot_id}-{n + 1}", "in": cut["in"], "out": cut["out"]}
        if n:
            piece.pop("transition", None)
            piece.pop("picture_fade_in", None)
        if n < len(cuts) - 1:
            piece.pop("picture_fade_out", None)
        result.append((piece, {"lines": item["lines"], "text": cut["text"]}))
    return result


def _to_music(song, item, name, position, fps):
    """(clip item, frames): a shot whose end, and with `hit` also its beginning, comes from the song."""
    if not isinstance(item, dict) or not any(f in item for f in MUSIC_CLIP_FIELDS):
        return item, None
    require(song is not None, f"{name}: bars, beats, until and hit need \"music\" (asset and its beats file) in the list")
    keys(item, (*CLIP_FIELDS, *MUSIC_CLIP_FIELDS), ("asset",))
    end = song.end_of(item, position, name)
    plain = {k: v for k, v in item.items() if k not in MUSIC_CLIP_FIELDS}
    overlap = round_boundary(_seconds(item["transition"].get("seconds"), f"{name} transition seconds", 0.001, 30) * fps) if isinstance(item.get("transition"), dict) else 0
    start = position - overlap
    if "hit" in item:
        keys(item["hit"], ("source", "on"), ("source", "on"))
        require("in" not in item, f"{name}: hit finds the in point; leave in away")
        frame = song.frame(song.second(item["hit"]["on"], f"{name} hit"))
        require(start <= frame < end, f"{name}: the hit falls outside this shot (it runs over frames {start}-{end}, the hit is on {frame})")
        speed = _rate(item.get("speed", 1), f"{name} speed", Fraction(1, 4) - Fraction(1, 10**9), Fraction(4))
        first = _seconds(item["hit"]["source"], f"{name} hit source") - Fraction(frame - start) / fps * speed
        require(first >= 0, f"{name}: the shot would have to begin {float(-first):.2f} s before the start of {item['asset']}; begin it later in the song or use a faster speed")
        plain["in"] = float(first)
    return plain, end - start


def _shot(project, item, index, role, fps, warnings, frames=None):
    keys(item, CLIP_FIELDS, ("asset",))
    shot_id = identifier(item.get("id", role if role in ("intro", "outro") else f"c{index:02d}"))
    asset_id = item["asset"]
    require(asset_id in project["assets"], f"{shot_id}: unknown asset {asset_id}; ingest it first")
    asset = project["assets"][asset_id]
    require(asset["kind"] in ("video", "image"), f"{shot_id}: {asset_id} is {asset['kind']}; put sound in \"audio\"")
    speed = _rate(item.get("speed", 1), f"{shot_id} speed", Fraction(1, 4) - Fraction(1, 10**9), Fraction(4))
    require(Fraction(1, 4) <= speed, f"{shot_id} speed: outside 1/4..4")
    if asset["kind"] == "image":
        require("in" not in item and "out" not in item, f"{shot_id}: a still has no in/out; give \"seconds\"")
        if frames is None:
            require("seconds" in item, f"{shot_id}: a still needs \"seconds\"")
            frames = round_boundary(_seconds(item["seconds"], f"{shot_id} seconds", 0.001, 3600) * fps)
        source_in, actual_in = asset["probe"]["start_pts"], Fraction(0)
        requested_in, requested_out = None, None
    else:
        require("seconds" not in item, f"{shot_id}: a video shot takes in/out source seconds, not \"seconds\"")
        available = Fraction(str(asset["probe"]["duration"]))
        fixed_length = frames is not None
        if fixed_length:
            require("in" in item, f"{shot_id}: give source \"in\" in seconds")
            requested_in = _seconds(item["in"], f"{shot_id} in")
            requested_out = _source(asset, requested_in)[1] + Fraction(frames) / fps * speed
            require(requested_out <= available + Fraction(1, 1000), f"{shot_id}: {float(requested_out - requested_in):.2f} s of {asset_id} are needed from {float(requested_in):.2f} s and "
                    f"{float(max(Fraction(0), available - requested_in)):.2f} s are left. Begin earlier, slow it down or shorten the shot.", "insufficient_handles")
        else:
            require("in" in item and "out" in item, f"{shot_id}: give source \"in\" and \"out\" in seconds")
            requested_in, requested_out = _seconds(item["in"], f"{shot_id} in"), _seconds(item["out"], f"{shot_id} out")
        require(requested_in < requested_out, f"{shot_id}: out must be after in")
        require(requested_out <= available + Fraction(1, 1000),
                f"{shot_id}: out {float(requested_out):.3f} s is past the end of {asset_id} ({float(available):.3f} s)", "insufficient_handles")
        source_in, actual_in = _source(asset, requested_in)
        if not fixed_length:
            frames = round_boundary((requested_out - actual_in) * fps / speed)
        # Rounding up a frame must not read past the source; drop that frame instead and say so.
        while frames > 1 and actual_in + Fraction(frames) / fps * speed > available + Fraction(1, 1000):
            frames -= 1
            warnings.append(f"{shot_id}: one frame shorter than asked, the source ends at {float(available):.3f} s")
    require(frames >= 1, f"{shot_id}: shorter than one frame at {fps} fps")
    clip = {"id": shot_id, "asset": asset_id, "duration": frames, "source_in": source_in}
    if speed != 1:
        clip["speed"] = fraction_data(speed)
    for field in ("gain_db", "mute", "fit", "crop", "fade", "note"):
        if field in item:
            clip[field] = copy.deepcopy(item[field])
    transition, style = 0, None
    if "transition" in item:
        keys(item["transition"], ("style", "seconds"), ("seconds",))
        transition = round_boundary(_seconds(item["transition"]["seconds"], f"{shot_id} transition seconds", 0.001, 30) * fps)
        require(transition >= 1, f"{shot_id}: the transition is shorter than one frame")
        style = item["transition"].get("style", "dissolve")
        clip["transition"] = transition
        if style != "dissolve":
            clip["transition_style"] = style
    fade_in = round_boundary(_seconds(item["picture_fade_in"], f"{shot_id} picture_fade_in", 0, 60) * fps) if "picture_fade_in" in item else 0
    fade_out = round_boundary(_seconds(item["picture_fade_out"], f"{shot_id} picture_fade_out", 0, 60) * fps) if "picture_fade_out" in item else 0
    if fade_in or fade_out:
        require(fade_in + fade_out < frames, f"{shot_id}: picture fades are longer than the shot")
        points = []
        if fade_in:
            points += [{"frame": 0, "value": 0}, {"frame": fade_in, "value": 1}]
        if fade_out:
            if not points or points[-1]["frame"] < frames - 1 - fade_out:
                points.append({"frame": frames - 1 - fade_out, "value": 1})
            points.append({"frame": frames - 1, "value": 0})
        clip["keyframes"] = {"opacity": points}
    actual_out = actual_in + Fraction(frames) / fps * speed
    row = {"id": shot_id, "role": role, "asset": asset_id, "requested_in": None if requested_in is None else float(requested_in),
           "requested_out": None if requested_out is None else float(requested_out), "source_in_pts": source_in,
           "actual_in": float(actual_in), "actual_out": float(actual_out), "duration_frames": frames,
           "transition_frames": transition, "transition_style": style, "picture_fade_frames": [fade_in, fade_out]}
    if requested_out is not None:
        row["out_error_frames"] = float((actual_out - requested_out) * fps / speed)
    return clip, row


def _placement(event_id, item, clips, duration, fps):
    require(("at" in item) != ("anchor" in item), f"{event_id}: place it with \"at\" (timeline seconds) or \"anchor\", exactly one")
    if "anchor" in item:
        keys(item["anchor"], ("clip", "offset"), ("clip",))
        clip = next((c for c in clips if c["id"] == item["anchor"]["clip"]), None)
        require(clip is not None, f"{event_id}: anchor names no shot of this list")
        offset = round_boundary(Fraction(str(number(item["anchor"].get("offset", 0), f"{event_id} anchor offset", -86400, 86400))) * fps)
        start = clip["start"] + offset
        placement = {"anchor": {"clip": clip["id"], "offset": offset}}
    else:
        start = round_boundary(_seconds(item["at"], f"{event_id} at") * fps)
        placement = {"start": start}
    require(0 <= start < duration, f"{event_id}: starts outside the sequence (frame {start} of {duration})")
    return start, placement


def _cutaways(project, sequence, items, fps, warnings):
    """Lay opaque pictures under existing graphics. Leave the original clip, sound and transcript intact."""
    require(isinstance(items, list), '"cutaways" is a list of pictures')
    if not items:
        return []
    inserts, rows, spans = [], [], []
    kept = sequence.get("overlays", [])
    for e in kept:
        if e["rect"] == [0, 0, 1, 1] and e.get("alpha") != "straight":
            start = event_start(e, sequence)
            spans.append((start, start + e["duration"], e["id"]))
    for index, item in enumerate(items, 1):
        keys(item, ("id", "asset", "at", "anchor", "in", "seconds", "speed", "fit", "crop", "note"), ("asset", "seconds"))
        name = identifier(item.get("id", f"insert{index:02d}"))
        start, placement = _placement(name, item, sequence["clips"], sequence["duration"], fps)
        frames = round_boundary(_seconds(item["seconds"], f"{name} seconds", .001, 3600) * fps)
        require(start + frames <= sequence["duration"], f"{name}: cutaway would run past the end of the film")
        source = {k: v for k, v in item.items() if k not in ("at", "anchor", "seconds")}
        event, row = _shot(project, {**source, "id": name}, index, "cutaway", fps, warnings, frames)
        event.update(**placement, rect=[0, 0, 1, 1], mute=True)
        if event not in kept:
            for a, b, other in spans:
                require(b <= start or a >= start + frames, f"{name}: cutaway overlaps {other}. Set the pictures in order.", "edit_conflict")
            spans.append((start, start + frames, name))
            inserts.append(event)
        rows.append({**row, "start_frame": start, "start_seconds": float(Fraction(start) / fps)})
    if inserts:
        sequence["overlays"] = inserts + kept
    return rows


def _audio(project, item, index, clips, duration, fps, warnings):
    keys(item, AUDIO_FIELDS, ("asset", "bus"))
    event_id = identifier(item.get("id", f"a{index:02d}"))
    asset_id = item["asset"]
    require(asset_id in project["assets"], f"{event_id}: unknown asset {asset_id}; ingest it first")
    asset = project["assets"][asset_id]
    require(asset["probe"].get("has_audio"), f"{event_id}: {asset_id} has no audio stream")
    start, placement = _placement(event_id, item, clips, duration, fps)
    available = Fraction(str(asset["probe"]["duration"]))
    requested_in = _seconds(item.get("in", 0), f"{event_id} in")
    require(requested_in < available, f"{event_id}: in is past the end of {asset_id}")
    source_in, actual_in = _source(asset, requested_in)
    source_frames = int((available - actual_in) * fps + Fraction(1, 1000) * fps)  # whole frames the source can fill
    if item.get("until_end"):
        require(item["until_end"] is True and "out" not in item, f"{event_id}: until_end is true and takes no \"out\"")
        frames = duration - start
    else:
        require("out" in item, f"{event_id}: give \"out\" source seconds or \"until_end\": true")
        requested_out = _seconds(item["out"], f"{event_id} out")
        require(requested_in < requested_out, f"{event_id}: out must be after in")
        frames = round_boundary((requested_out - actual_in) * fps)
    if frames > source_frames:
        warnings.append(f"{event_id}: the source ends {float(available):.3f} s; the event stops there")
        frames = source_frames
    if start + frames > duration:
        warnings.append(f"{event_id}: trimmed at the end of the sequence (audio never lengthens it)")
        frames = duration - start
    require(frames >= 1, f"{event_id}: shorter than one frame")
    event = {"id": event_id, "asset": asset_id, **placement, "duration": frames, "source_in": source_in, "bus": item["bus"]}
    for field in ("gain_db", "fade", "duck_db", "note"):
        if field in item:
            event[field] = copy.deepcopy(item[field])
    row = {"id": event_id, "asset": asset_id, "bus": item["bus"], "start_frame": start, "start_seconds": float(Fraction(start) / fps),
           "duration_frames": frames, "source_in_pts": source_in, "actual_in": float(actual_in),
           "actual_out": float(actual_in + Fraction(frames) / fps)}
    return event, row


def _automatic_rate(project, spec, items):
    """The film's rate out of the recordings it is cut from: the one seen longest at normal speed decides."""
    from frame_rate import NTSC, WHOLE, camera_rate, choose, recorded_rate
    footage = []
    for _, _, item, _ in items:
        asset = project["assets"].get(item.get("asset")) if isinstance(item, dict) and isinstance(item.get("asset"), str) else None
        if not asset or asset["kind"] != "video":
            continue
        average, nominal = (Fraction(v) if re.fullmatch(r"[1-9]\d{0,8}/[1-9]\d{0,8}", v) else Fraction(0)
                            for v in (str(asset["probe"].get(k)) for k in ("fps", "nominal_fps")))
        if not 1 <= average <= 1000:
            continue                                    # a file that does not know its own rate decides nothing
        try:
            speed = _rate(item.get("speed", 1), "speed", Fraction(0), Fraction(4))
            seconds = (_seconds(item["out"], "out") - _seconds(item["in"], "in")) / speed if "in" in item and "out" in item else Fraction(1)
        except FrameCutError:
            continue                                    # the shot itself is refused with its name further on
        own = camera_rate(recorded_rate(average, nominal))
        slowed = own * speed                            # 50 at half speed shows 25 new pictures a second
        footage.append((slowed if speed < 1 and slowed in (*WHOLE, *NTSC) else own, max(0, float(seconds)) * (1 if speed == 1 else 0.001)))
    motion, place = (str(spec.get(k, default)) for k, default in (("motion", "calm"), ("place", "web")))
    try:
        return choose(motion, footage, place)
    except ValueError as error:
        require(False, str(error))


def plan_assembly(project, spec, grid=None):
    """Compile an assembly list into operations and a shot table; raises the engine's typed errors, saves nothing."""
    keys(spec, SPEC_FIELDS, ("sequence", "clips"))
    seq_id = identifier(spec["sequence"])
    existing = next((s for s in project["sequences"] if s["id"] == seq_id), None)
    require(isinstance(spec["clips"], list), "\"clips\" is a list of shots")
    items = [*([("intro", spec["intro"])] if spec.get("intro") else []), *(("clip", c) for c in spec["clips"]),
             *([("outro", spec["outro"])] if spec.get("outro") else [])]
    require(0 < len(items) <= MAX_SHOTS, f"Expected 1..{MAX_SHOTS} shots")
    choice = None
    if existing is not None:
        require(spec.get("replace") is True, f"Sequence {seq_id} exists; set \"replace\": true to rebuild its clips and audio "
                "from this list (its captions settings, titles and overlays are kept), or name a new sequence", "edit_conflict")
        fps = ratio(existing["fps"])
        if spec.get("fps", "auto") != "auto":
            require(_rate(spec["fps"], "fps") == fps, f"Sequence {seq_id} runs at {fps} fps; the list asks for another rate", "edit_conflict")
    readings, expanded, notes = {}, [], []
    count = 0
    for role, item in items:
        if role == "clip":
            count += 1
        name = item.get("id", role if role != "clip" else f"c{count:02d}") if isinstance(item, dict) else role
        expanded.extend((role, count, piece, said) for piece, said in _by_lines(project, item, name, notes, readings))
        require(len(expanded) <= MAX_SHOTS, f"Expected 1..{MAX_SHOTS} shots")
    if existing is None:
        if spec.get("fps", "auto") == "auto":
            choice = _automatic_rate(project, spec, expanded)
        fps = _rate(choice["fps"] if choice else spec["fps"], "fps", Fraction(0), Fraction(120))
    warnings, clips, shots, position = list(choice["warnings"]) if choice else [], [], [], 0
    song = None
    if spec.get("music"):
        from fc_music import open_music
        song, song_item, music_notes = open_music(project, spec["music"], grid, fps)
        warnings += music_notes
    warnings += notes
    used = set()
    for role, count, item, said in expanded:
        name = item.get("id", role if role != "clip" else f"c{count:02d}") if isinstance(item, dict) else role
        item, frames = _to_music(song, item, name, position, fps)
        clip, row = _shot(project, item, count, role, fps, warnings, frames)
        row.update(said or {})
        require(clip["id"] not in used, f"Duplicate shot id {clip['id']}")
        used.add(clip["id"])
        transition = clip.get("transition", 0)
        require(clips or not transition, f"{clip['id']}: the first shot has nothing to transition from")
        if transition:
            before = clips[-1]
            require(transition < clip["duration"] and transition + before.get("transition", 0) < before["duration"],
                    f"{clip['id']}: a {transition}-frame transition needs longer shots on both sides (handles: {before['id']} "
                    f"has {before['duration'] - before.get('transition', 0)} frames, {clip['id']} has {clip['duration']})")
        clip["start"] = position - transition
        position = clip["start"] + clip["duration"]
        row.update(start_frame=clip["start"], start_seconds=float(Fraction(clip["start"]) / fps))
        if song is not None:
            # The first shot starts with the song itself; `lead_frames` moves only the cuts.
            row["song"] = song.place(clip["start"] + transition + (song.lead if clips else 0))
        clips.append(clip)
        shots.append(row)
    duration = position
    audio, sounds = [], []
    for index, item in enumerate([*(spec.get("audio") or []), *([song_item] if song is not None else [])], 1):
        event, row = _audio(project, item, index, clips, duration, fps, warnings)
        require(event["id"] not in used, f"Duplicate event id {event['id']}")
        used.add(event["id"])
        audio.append(event)
        sounds.append(row)
    sequence = {"id": seq_id, "fps": fraction_data(fps), "duration": duration, "clips": clips}
    if audio:
        sequence["audio"] = audio
    if existing is None:
        sequence["captions"] = {"enabled": False, "font": CAPTION_FONT}
    if existing is not None:
        for field in KEPT_FROM_EXISTING:
            if field in existing:
                sequence[field] = copy.deepcopy(existing[field])
        dropped = [e["id"] for e in existing.get("audio", [])]
        if dropped:
            warnings.append(f"replaced audio events: {', '.join(dropped)} (list them under \"audio\" to keep them)")
    if "background" in spec:
        sequence["background"] = spec["background"]
    cutaways = _cutaways(project, sequence, spec.get("cutaways", []), fps, warnings)
    operations = [{"op": "set_sequence", "sequence": seq_id, "value": sequence} if existing is not None
                  else {"op": "add_sequence", "value": sequence}]
    if spec.get("deliverable"):
        wanted = {**spec["deliverable"], "sequence": seq_id}
        current = next((d for d in project["deliverables"] if d.get("id") == wanted.get("id")), None)
        if current is None:
            operations.append({"op": "set_deliverables", "value": [*copy.deepcopy(project["deliverables"]), wanted]})
        else:
            require(current == wanted, f"Deliverable {wanted.get('id')} exists with other settings; change it with set_deliverables", "edit_conflict")
    candidate, invalidated = apply_operations(project, operations)  # the engine's own validation: handles, overlaps, PTS
    from fc_edit import change_impact
    return {"status": "assembly_plan", "sequence": seq_id, "fps": f"{fps.numerator}/{fps.denominator}",
            **({"fps_choice": {k: choice[k] for k in ("sentence", "alternatives", "footage")}} if choice else {}),
            "base_revision": project["revision"], "duration_frames": duration, "duration_seconds": float(Fraction(duration) / fps),
            "shots": shots, "audio": sounds, "warnings": warnings, "operations": operations,
            **({"cutaways": cutaways} if cutaways else {}),
            "dry_run": {"status": "PASS", "invalidated": invalidated, "impact": change_impact(project, candidate)},
            "limitations": ["Seconds are rounded once to frames and source PTS with the engine's rounding; out_error_frames shows the "
                            "difference from the asked out point.",
                            "A transition overlaps the end of the previous shot and the start of this one: the film is shorter by its length.",
                            "Picture fades are opacity keyframes over the sequence background; audio fades are the shot's own \"fade\".",
                            "Nothing is saved: apply the operations file with --dry-run, review, then apply."]}
