"""Editor helpers that plan work for review: a silence cut plan as native operations, and a beat grid for cutting to music.
Neither applies anything; the host reviews the plan and runs `apply --dry-run` before saving a revision."""
import array
import math
import tempfile
from fractions import Fraction
from pathlib import Path
from fc_core import MAX_OPERATIONS, FrameCutError, apply_operations, event_start, integer, pace, ratio, require, round_boundary, span_seconds


def _frame_of(clip, rel_start, seconds, fps):
    speed = ratio(clip.get("speed", {"num": 1, "den": 1}))
    return clip["start"] + (Fraction(str(seconds)) - rel_start) / speed * fps


def _merge_cuts(cuts):
    """Combine duplicate or touching removals only after giving each pause its speech pads."""
    merged = []
    for cut in sorted(cuts, key=lambda c: c["start"]):
        if not merged or merged[-1]["clip"] != cut["clip"] or merged[-1]["end"] < cut["start"]:
            merged.append(cut)
            continue
        last = merged[-1]
        last["end"] = max(last["end"], cut["end"])
        last["frames"] = last["end"] - last["start"]
        last["source_seconds"][1] = max(last["source_seconds"][1], cut["source_seconds"][1])
        last["silence"] = [min(last["silence"][0], cut["silence"][0]), max(last["silence"][1], cut["silence"][1])]
    return merged[::-1]


def plan_silence_cuts(project, sequence_id, silences, asset_id=None, pre_pad=None, post_pad=None, min_cut=None):
    """Turn detected silences (source seconds from the asset's start) into split/remove operations with speech pads.

    post_pad keeps frames after the last sound (its decay); pre_pad keeps frames before the next word (its attack).
    Cuts run from the end of the timeline backwards, so each one leaves the earlier frame numbers intact."""
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    fps = ratio(seq["fps"])
    pre_pad, post_pad, min_cut = (round_boundary(frames * pace(fps)) if given is None else given
                                  for given, frames in ((pre_pad, 3), (post_pad, 6), (min_cut, 6)))
    for value, name in ((pre_pad, "pre pad"), (post_pad, "post pad")):
        integer(value, name, 0, 120)
    integer(min_cut, "minimum cut", 1, 100000)
    clips = seq["clips"]
    assets = {c["asset"] for c in clips}
    if asset_id is None:
        require(len(assets) == 1, "Several assets on this sequence: name the asset the silences belong to")
        asset_id = next(iter(assets))
    require(asset_id in project["assets"], "Unknown asset")
    asset = project["assets"][asset_id]
    if isinstance(silences, dict):
        if "source_hash" in silences:
            require(silences["source_hash"] == asset["sha256"], f"Pauses belong to a different recording. Use the analysis for {asset_id}.")
            probe = asset["probe"]
            if sum(s.get("codec_type") == "audio" for s in probe.get("streams", [])) > 1:
                require(silences.get("audio_index") == probe["audio_index"],
                        f"Pauses are from a different or unknown microphone. Analyze {asset_id} again with a new --out folder.")
        silences = silences.get("silences")
    require(isinstance(silences, list) and len(silences) <= 5000, "Silences must be a bounded list")
    from fc_captions import WordTimes
    from fc_speech import _touches, _untimed
    speech = project.get("analyses", {}).get(asset_id, {})
    units = speech.get("words") or speech.get("segments", [])
    words = WordTimes([w for w in units if w.get("start") is not None and w.get("end") is not None])
    gaps = list(_untimed(units)) if len(words.units) < len(units) else []
    pauses = WordTimes(silences) if len(clips) > 1 else None
    ids = {e["id"] for lane in ("clips", "audio", "overlays", "texts") for e in seq.get(lane, [])}
    cuts, skipped = [], []
    for index, clip in enumerate(clips):
        if clip["asset"] != asset_id:
            continue
        rel_start, length = span_seconds(asset, clip, fps)
        end_frame = clip["start"] + clip["duration"]
        nearby = pauses.near(rel_start, rel_start + length) if pauses else ((row, None) for row in silences)
        for silence, span in nearby:
            s, e = span or (Fraction(str(silence["start"])), Fraction(str(silence["end"])))
            if e <= rel_start or s >= rel_start + length:
                continue
            where = {"clip": clip["id"], "silence": [float(s), float(e)]}
            if clip.get("speed_curve") or clip.get("freeze") or clip.get("transition") or (index + 1 < len(clips) and clips[index + 1].get("transition")):
                skipped.append({**where, "reason": "retimed_frozen_or_transition_clip"})
                continue
            start = max(clip["start"], math.ceil(_frame_of(clip, rel_start, max(s, rel_start), fps)) + (post_pad if s > rel_start else 0))
            end = min(end_frame, math.floor(_frame_of(clip, rel_start, min(e, rel_start + length), fps)) - (pre_pad if e < rel_start + length else 0))
            if end - start < min_cut:
                skipped.append({**where, "reason": "shorter_than_min_cut"})
                continue
            speed = ratio(clip.get("speed", {"num": 1, "den": 1}))
            source = (rel_start + Fraction(start - clip["start"]) / fps * speed, rel_start + Fraction(end - clip["start"]) / fps * speed)
            if any(a < source[1] and b > source[0] for _, (a, b) in words.near(*source)):
                skipped.append({**where, "reason": "overlaps_timed_word" if speech.get("words") else "overlaps_timed_segment"})
                continue
            if any(_touches(gap, *source) for gap in gaps):
                skipped.append({**where, "reason": "unknown_timing"})
                continue
            anchored = [x["id"] for lane in ("audio", "overlays", "texts") for x in seq.get(lane, [])
                        if x.get("anchor", {}).get("clip") == clip["id"] and x["anchor"]["offset"] < end - clip["start"]
                        and x["anchor"]["offset"] + x["duration"] > start - clip["start"]]
            absolute = [x["id"] for lane in ("audio", "overlays", "texts") for x in seq.get(lane, [])
                        if "anchor" not in x and x["start"] < end and x["start"] + x["duration"] > start]
            if anchored or absolute:
                skipped.append({**where, "reason": "event_inside_cut", "events": anchored + absolute})
                continue
            cuts.append({"clip": clip["id"], "start": start, "end": end, "frames": end - start,
                         "source_seconds": [float(source[0]), float(source[1])], "silence": [float(s), float(e)]})
    cuts = _merge_cuts(cuts)
    if cuts and sum(c["frames"] for c in cuts) == sum(c["duration"] for c in clips):
        skipped.extend({"clip": c["clip"], "silence": c["silence"], "reason": "would_remove_all_picture"} for c in cuts)
        cuts = []
    operations, counter = [], 0

    def fresh(base, part):
        nonlocal counter
        while True:
            counter += 1
            suffix = f"-{part}-{counter}"
            name = base[:64 - len(suffix)] + suffix
            if name not in ids:
                ids.add(name)
                return name
    for cut in cuts:
        clip = next(c for c in clips if c["id"] == cut["clip"])
        clip_end = clip["start"] + clip["duration"]
        if cut["end"] < clip_end:
            operations.append({"op": "split_clip", "sequence": sequence_id, "id": clip["id"], "value": {"frame": cut["end"], "right_id": fresh(clip["id"], "keep")}})
        target = clip["id"]
        if cut["start"] > clip["start"]:
            target = fresh(clip["id"], "cut")
            operations.append({"op": "split_clip", "sequence": sequence_id, "id": clip["id"], "value": {"frame": cut["start"], "right_id": target}})
        operations.append({"op": "remove_clip", "sequence": sequence_id, "id": target, "value": {"ripple": True, "dependents": "reject"}})
    removed = sum(c["frames"] for c in cuts)
    plan = {"status": "plan_needs_review", "sequence": sequence_id, "asset": asset_id, "cuts": cuts, "skipped": skipped,
            "removed_frames": removed, "removed_seconds": float(Fraction(removed) / fps),
            "pads": {"pre_pad_frames": pre_pad, "post_pad_frames": post_pad, "min_cut_frames": min_cut},
            "operations": operations,
            "review": "Listen to every join: keep breaths that carry rhythm, purposeful pauses and pauses before a punchline. "
                      "Silence is detected by level, not meaning; run apply --dry-run, then a storyboard or preview of the joins."}
    if operations:
        # Simulate whole cuts. A split may create a temporary extra clip until its removal.
        simulated, first = project, 0
        while first < len(operations):
            stop = min(first + MAX_OPERATIONS, len(operations))
            while operations[stop - 1]["op"] != "remove_clip":
                stop -= 1
            simulated, _ = apply_operations(simulated, operations[first:stop])
            first = stop
        after = next(s for s in simulated["sequences"] if s["id"] == sequence_id)
        tail = max(event_start(x, after) + x["duration"] for lane in ("clips", "audio", "overlays", "texts") for x in after.get(lane, []))
        if tail < after["duration"]:
            after["duration"] = tail
            operations.append({"op": "set_sequence", "sequence": sequence_id, "value": after})
        if len(operations) > MAX_OPERATIONS:
            # Keep the complete review list, but save the simulated timeline and crops as one revision.
            compact = [{"op": "set_sequence", "sequence": sequence_id, "value": after}]
            for old, new in zip(project["deliverables"], simulated["deliverables"]):
                if old.get("framing") != new.get("framing"):
                    compact.append({"op": "set_framing", "sequence": sequence_id,
                                    "value": {"deliverable": new["id"], "framing": new["framing"]}})
            apply_operations(project, compact)  # Whole-sequence edits also protect existing hiding masks.
            plan["operations"] = compact
        plan["duration_after"] = tail
    return plan


def _decode(path, rate, max_seconds, timeout, audio_filter=None, *, start=0):
    extra = ["-af", audio_filter] if audio_filter else []
    seek = ["-ss", f"{start:.9f}"] if start else []
    return _mono([*seek, "-i", str(path), *extra], rate, max_seconds, timeout)


def _mono(inputs, rate, max_seconds, timeout):
    from fc_media import ffmpeg
    with tempfile.TemporaryDirectory(prefix=".framecut-beats-") as tmp:
        pcm = Path(tmp) / "mono.pcm"
        ffmpeg([*inputs, "-t", str(max_seconds), "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", str(pcm)], timeout)
        samples = array.array("h")
        samples.frombytes(pcm.read_bytes())
    return samples


def beat_grid(path, fps=None, max_seconds=900, timeout=300, bpm=None, accents=False, beats_per_bar=None, downbeat=None):
    """Beats, bars, sections and tempo of a music file: the music map (music_map.py) plus what an edit needs.

    `bpm`, `beats_per_bar` and `downbeat` (seconds of any beat one) replace detection when somebody knows them. A steady
    song has `grid` and `bpm_precise`, which hold over minutes; `drift` reports how far the played attacks wander from that
    grid in 20 s windows. A song whose tempo changes has no single grid: use its `beats` and `tempo.segments`. `accents`
    adds the low-band (30-120 Hz, kick) energy of every beat, so the edit can tell hits from ordinary beats."""
    from music_map import MusicMapError, music_map
    try:
        song = music_map(path, bpm=bpm, beats_per_bar=beats_per_bar, downbeat=downbeat, max_seconds=max_seconds)
    except MusicMapError as error:
        raise FrameCutError("invalid_input", str(error)) from error
    attacks = song.pop("attacks", [])
    tempo, beats = song["tempo"], song["beats"]
    confidence = {"clear": round(0.6 + 0.4 * song.get("clarity", 0), 3), "weak": 0.4, "none": 0.1}[song["pulse"]]
    typical = tempo.get("bpm") or (sorted(s["bpm"] for s in tempo["segments"])[len(tempo["segments"]) // 2] if tempo["segments"] else None)
    result = {"status": "beat_grid", "bpm": round(typical, 2) if typical else None, "confidence": confidence, **song}
    if song["pulse"] != "clear":
        result["warnings"] = ["low_confidence: " + ("no steady pulse found; cut to the music by ear or supply the tempo." if song["pulse"] == "none"
                              else "the pulse is faint; listen to the click file before cutting to it."), *song["warnings"]]
    if "grid" in tempo:
        first, period = tempo["grid"]["first_beat"], tempo["grid"]["period"]
        result["bpm_precise"] = round(60 / period, 3)
        result["grid"] = {**tempo["grid"], "source": "supplied tempo" if bpm is not None else "one tempo through the whole song"}
        result["drift"] = _drift([(k, t) for k, t in enumerate(attacks) if t is not None], first, period)
        if result["drift"]["max_ms"] > 20:
            result["warnings"].append(f"tempo_drift: the played beats wander up to {result['drift']['max_ms']} ms from the steady grid; check by ear.")
    if accents:
        result["accents"] = beat_accents(path, beats, max_seconds, timeout)
    if fps is not None:
        rate_fps = Fraction(str(fps)) if not isinstance(fps, Fraction) else fps
        result["fps"] = str(rate_fps)
        result["beat_frames"] = [round_boundary(Fraction(str(b)) * rate_fps) for b in beats]
        result["bar_frames"] = [round_boundary(Fraction(str(b["start"])) * rate_fps) for b in song["bars"]]
    return result


def _drift(anchored, first, period, window=20.0):
    """Median offset of the anchored beats from the steady grid, per window of the song, in milliseconds."""
    groups = {}
    for k, t in anchored:
        groups.setdefault(int(t // window), []).append((t - first - k * period) * 1000)
    rows = []
    for index in sorted(groups):
        values = sorted(groups[index])
        rows.append({"from": index * window, "median_ms": round(values[len(values) // 2], 1), "beats": len(values)})
    return {"window_seconds": window, "windows": rows, "max_ms": max((abs(r["median_ms"]) for r in rows), default=0.0),
            "note": "Attacks are measured on 5 ms steps; under about 10 ms is measurement noise."}


def beat_accents(path, beats, max_seconds=900, timeout=300):
    """Low-band (30-120 Hz) energy of each beat, relative to the median beat: about 1 for an ordinary beat, 1.5 and up for a
    kick or a hit. Use it to land cuts and flashes on the accents the ear hears, not on every beat."""
    rate = 4000
    samples = _decode(path, rate, max_seconds, timeout, "highpass=f=30,lowpass=f=120")
    values = []
    for beat in beats:
        start, end = max(0, int((beat - 0.02) * rate)), min(len(samples), int((beat + 0.08) * rate))
        chunk = samples[start:end]
        values.append(math.sqrt(sum(v * v for v in chunk) / len(chunk)) if chunk else 0.0)
    median = sorted(values)[len(values) // 2] if values else 0.0
    ratios = [round(v / median, 3) if median > 0 else 0.0 for v in values]
    return {"band": "30-120 Hz", "ratio": ratios, "strong": [i for i, r in enumerate(ratios) if r >= 1.5],
            "note": "Ratio to the median beat; check the strong beats by ear before cutting to them."}


def write_click(path, out, grid, seconds=None, accent_every=None, downbeat=0, timeout=300):
    """The song with a click on every grid beat (louder on downbeats when accent_every is given), mono WAV at 22.05 kHz,
    for checking the grid by ear before any cut is placed on it."""
    import wave
    rate = 22050
    samples = _decode(path, rate, seconds or 900, timeout)
    mixed = array.array("h", (v // 2 for v in samples))
    for index, beat in enumerate(grid):
        loud = accent_every and (index - downbeat) % accent_every == 0
        pitch, level = (2000, 16000) if loud else (1200, 9000)
        start = int(beat * rate)
        for i in range(int(0.025 * rate)):
            if start + i >= len(mixed):
                break
            value = mixed[start + i] + int(level * math.exp(-i / (0.004 * rate)) * math.sin(2 * math.pi * pitch * i / rate))
            mixed[start + i] = max(-32768, min(32767, value))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as handle:
        handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(rate); handle.writeframes(mixed.tobytes())
    return {"path": str(out), "clicks": len(grid), "seconds": round(len(mixed) / rate, 3)}


def audible_end(path, threshold_db=-50, max_seconds=1200, timeout=300, *, duration=None):
    """Find the final sound above threshold in 10 ms blocks. Bound each decode, not the track."""
    if duration is None:
        from fc_media import probe
        duration = probe(path)["duration"]
    return _last_sound(duration, threshold_db, max_seconds,
                       lambda start, length, rate: _decode(path, rate, length, timeout, start=start))


def music_end(root, asset, threshold_db, max_seconds=1200, timeout=300):
    """Use the same stream, delay and optional voice as the track on the timeline."""
    from fc_audio import audio_input
    from fc_core import confined
    from fc_music import music_track
    duration = asset["probe"]["duration"]
    if not music_track(asset):
        return audible_end(confined(root, asset["path"], True), threshold_db, max_seconds, timeout, duration=duration)

    def read(start, length, rate):
        opened, stream, filters = audio_input(root, asset, Fraction(str(start)), Fraction(str(length)), rate)
        return _mono([*opened, "-map", f"0:{stream}", "-af", ",".join(filters)], rate, length, timeout)

    return _last_sound(duration, threshold_db, max_seconds, read)


def _last_sound(duration, threshold_db, max_seconds, read):
    rate, block = 11025, 110
    require(max_seconds > 0, "Music analysis window must be positive")
    limit = (32768 * 10 ** (threshold_db / 20)) ** 2
    stop = duration
    window = min(60, max_seconds) if duration > max_seconds else max_seconds
    while stop > 0:
        start = max(0, stop - window)
        samples = read(start, stop - start, rate)
        for first in reversed(range(0, len(samples), block)):
            chunk = samples[first:first + block]
            if sum(v * v for v in chunk) / len(chunk) > limit:
                return min(stop, round(start + (first + len(chunk)) / rate, 4))
        stop, window = start, max_seconds
    raise FrameCutError("invalid_input", f"No sound above {threshold_db} dBFS in the music file")


def plan_music_backtime(project, sequence_id, asset_id, ending, end_frame=None, start_frame=0, land_at=None, beats=None,
                        fade_in_frames=None, event_id="music", gain_db=0):
    """Back-time a music track: start it early enough (cutting its head) that its real ending lands on end_frame.

    `ending` is the track's audible end in seconds (from audible_end); `land_at` is the moment of the track to land on
    end_frame (default: the ending itself, so the last sound stops on that frame; pass the final hit to let the tail ring on).
    With a beat grid the entry moves to the next bar, or beat when the bars are unknown (at most one frame early, so its attack is kept). The head is
    cut, so the entry gets a short gain ramp; the ending never fades. Returns a plan and one set_audio operation to review."""
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    asset = project["assets"].get(asset_id)
    require(asset is not None and asset["probe"].get("has_audio"), "The music asset has no audio stream")
    fps = ratio(seq["fps"])
    end_frame = seq["duration"] if end_frame is None else integer(end_frame, "end frame", 1, seq["duration"])
    integer(start_frame, "start frame", 0, end_frame - 1)
    extent = Fraction(str(asset["probe"]["duration"]))
    ending = min(Fraction(str(ending)), extent)  # Decoding the last AAC packet can include padding.
    land = ending if land_at is None else Fraction(str(land_at))
    require(0 < land <= ending, "--land-at must be inside the track, at or before its audible end")
    warnings, snapped = [], None
    # The entry frame for a given point of the track: the track time t plays at timeline frame end_frame - (land - t) * fps.
    whole = end_frame - math.floor(land * fps) > start_frame  # the whole track fits: it starts at its own beginning
    start = end_frame - math.floor(land * fps) if whole else start_frame
    head = land - Fraction(end_frame - start) / fps
    if beats is not None and not whole:
        # A bar line is the natural place to come in; a beat is the fallback when nothing shows where the bars start.
        bars = [b["start"] for b in beats.get("bars", [])] if (beats.get("meter") or {}).get("confidence") in ("clear", "likely") else []
        candidates = [b for b in (Fraction(str(v)) for v in bars or beats["beats"]) if b < land
                      and end_frame - math.ceil((land - b) * fps) >= start]
        if candidates:
            snapped = candidates[0]
            start = end_frame - math.ceil((land - snapped) * fps)
            head = land - Fraction(end_frame - start) / fps
            if Fraction(start - start_frame) / fps > 2:
                warnings.append(f"beat_shift: the entry moved {float(Fraction(start - start_frame) / fps):.2f} s later to reach a {'bar' if bars else 'beat'}; "
                                "listen, or pass a lower --start-frame")
        else:
            warnings.append("no_beat: no beat left between the entry and the landing point; the entry is not on a beat")
    if not whole and beats is None:
        warnings.append("entry_not_on_beat: without --beats the track enters mid-bar; run `beats` and pass it, then listen to the entry")
    tail = ending - land
    event_end = min(seq["duration"], end_frame + math.ceil(tail * fps))
    # Rounding the ringing tail up can ask for part of a frame beyond the file.
    # Keep the ending and let the hit land that far inside the requested frame.
    late = max(0, land + Fraction(event_end - end_frame) / fps - extent)
    if late:
        head -= late
        if head < 0:
            start += 1
            head += 1 / fps
        warnings.append(f"tail_to_frame: keeping the tail places the hit {float(late * 1000):.2f} ms into frame {end_frame}. Listen to the landing.")
    if whole:
        warnings.append(f"music_shorter_than_slot: no music from frame {start_frame} to {start}; extend the track by whole bars, "
                        "loop a phrase or start the picture later")
    duration = event_end - start
    require(duration > 0, "The selected music is shorter than one frame")
    tb, origin = Fraction(asset["probe"]["time_base"]), Fraction(asset["probe"]["start_pts"]) * Fraction(asset["probe"]["time_base"])
    source_in = round((max(head, Fraction(0)) + origin) / tb)
    if fade_in_frames is None:
        fade_in_frames = 0 if whole else max(1, round(fps / 10)) if snapped is not None else round(fps / 2)
        fade_in_frames = min(fade_in_frames, duration - 1)
    fade_in_frames = integer(fade_in_frames, "fade-in frames", 0, max(0, duration - 1))
    event = {"id": event_id, "asset": asset_id, "start": start, "duration": duration, "source_in": source_in, "bus": "music",
             "note": f"Back-timed: track {float(land):.3f} s lands on frame {end_frame}; head cut {float(max(head, 0)):.3f} s."}
    if gain_db:
        event["gain_db"] = gain_db
    if fade_in_frames:
        event["keyframes"] = {"gain_db": [{"frame": 0, "value": -40, "easing": "smooth"}, {"frame": fade_in_frames, "value": 0}]}
    from fc_music import previous_music
    audio, replaced = previous_music(seq, event_id)
    for other in audio:
        if other.get("bus") == "music" and other.get("start", 0) < event_end and other.get("start", 0) + other["duration"] > start:
            warnings.append(f"music_overlap: {other['id']} also plays music in this span; remove or shorten it")
    operation = {"op": "set_audio", "sequence": sequence_id, "value": [*audio, event]}
    apply_operations(project, [operation])  # validates the event against the asset (handles, PTS, bus)
    return {"status": "backtime_plan", "sequence": sequence_id, "asset": asset_id, "event": event,
            **({"replaced": replaced} if replaced else {}),
            "entry_frame": start, "landing_frame": end_frame, "track_landing_seconds": float(land), "track_ending_seconds": float(ending),
            "head_cut_seconds": float(max(head, Fraction(0))), "entry_beat_seconds": float(snapped) if snapped is not None else None,
            "fade_in_frames": fade_in_frames, "warnings": warnings, "operations": [operation],
            "limitations": ["The ending is the last sound above the threshold; a long reverb tail can make it later than the final hit "
                            "(pass --land-at with the hit time).",
                            "The bars come from the beat file: check by ear that the entry sits on a bar's first beat.",
                            "This keeps the ending and loses the opening; `fit-music` keeps both by leaving out or repeating whole bars."]}
