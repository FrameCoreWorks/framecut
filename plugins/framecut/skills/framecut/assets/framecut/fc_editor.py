"""Editor helpers that plan work for review: a silence cut plan as native operations, and a beat grid for cutting to music.
Neither applies anything; the host reviews the plan and runs `apply --dry-run` before saving a revision."""
import array
import copy
import math
import tempfile
from fractions import Fraction
from pathlib import Path
from fc_core import FrameCutError, apply_operations, event_start, integer, ratio, require, span_seconds


def _frame_of(clip, rel_start, seconds, fps):
    speed = ratio(clip.get("speed", {"num": 1, "den": 1}))
    return clip["start"] + (Fraction(str(seconds)) - rel_start) / speed * fps


def plan_silence_cuts(project, sequence_id, silences, asset_id=None, pre_pad=3, post_pad=6, min_cut=6):
    """Turn detected silences (source seconds from the asset's start) into split/remove operations with speech pads.

    post_pad keeps frames after the last sound (its decay); pre_pad keeps frames before the next word (its attack).
    Cuts run from the end of the timeline backwards, so each one leaves the earlier frame numbers intact."""
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    fps = ratio(seq["fps"])
    for value, name in ((pre_pad, "pre pad"), (post_pad, "post pad")):
        integer(value, name, 0, 120)
    integer(min_cut, "minimum cut", 1, 100000)
    require(isinstance(silences, list) and len(silences) <= 5000, "Silences must be a bounded list")
    clips = seq["clips"]
    assets = {c["asset"] for c in clips}
    if asset_id is None:
        require(len(assets) == 1, "Several assets on this sequence: name the asset the silences belong to")
        asset_id = next(iter(assets))
    require(asset_id in project["assets"], "Unknown asset")
    asset = project["assets"][asset_id]
    words = [w for w in project.get("analyses", {}).get(asset_id, {}).get("words", []) if w.get("start") is not None and w.get("end") is not None]
    ids = {e["id"] for lane in ("clips", "audio", "overlays", "texts") for e in seq.get(lane, [])}
    cuts, skipped = [], []
    for index, clip in enumerate(clips):
        if clip["asset"] != asset_id:
            continue
        rel_start, length = span_seconds(asset, clip, fps)
        end_frame = clip["start"] + clip["duration"]
        for silence in silences:
            s, e = Fraction(str(silence["start"])), Fraction(str(silence["end"]))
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
            if any(Fraction(str(w["start"])) < source[1] and Fraction(str(w["end"])) > source[0] for w in words):
                skipped.append({**where, "reason": "overlaps_timed_word"})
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
    cuts.sort(key=lambda c: c["start"], reverse=True)
    operations, counter = [], 0

    def fresh(base):
        nonlocal counter
        while True:
            counter += 1
            name = f"{base}-{counter}"
            if name not in ids:
                ids.add(name)
                return name
    for cut in cuts:
        clip = next(c for c in clips if c["id"] == cut["clip"])
        clip_end = clip["start"] + clip["duration"]
        if cut["end"] < clip_end:
            operations.append({"op": "split_clip", "sequence": sequence_id, "id": clip["id"], "value": {"frame": cut["end"], "right_id": fresh(clip["id"] + "-keep")}})
        target = clip["id"]
        if cut["start"] > clip["start"]:
            target = fresh(clip["id"] + "-cut")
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
        simulated, _ = apply_operations(project, operations)
        after = next(s for s in simulated["sequences"] if s["id"] == sequence_id)
        tail = max(event_start(x, after) + x["duration"] for lane in ("clips", "audio", "overlays", "texts") for x in after.get(lane, []))
        if tail < after["duration"]:
            shortened = copy.deepcopy(after)
            shortened["duration"] = tail
            operations.append({"op": "set_sequence", "sequence": sequence_id, "value": shortened})
        plan["duration_after"] = tail
    return plan


def _decode(path, rate, max_seconds, timeout, audio_filter=None):
    from fc_media import ffmpeg
    with tempfile.TemporaryDirectory(prefix=".framecut-beats-") as tmp:
        pcm = Path(tmp) / "mono.pcm"
        extra = ["-af", audio_filter] if audio_filter else []
        ffmpeg(["-i", str(path), "-t", str(max_seconds), "-vn", *extra, "-ac", "1", "-ar", str(rate), "-f", "s16le", str(pcm)], timeout)
        samples = array.array("h")
        samples.frombytes(pcm.read_bytes())
    return samples


def beat_grid(path, fps=None, max_seconds=900, min_bpm=60, max_bpm=200, timeout=300, bpm=None, accents=False):
    """Tempo and beat times of a music file from its energy onsets (a steady grid snapped to nearby onsets).

    Suits music with a clear pulse; rubato, live drift and beatless pads give low confidence. Bars and downbeats
    are not detected: the host counts them from the first strong beat and checks by ear.

    The tempo is refined over the whole song by a straight-line fit through the beats that land on clear onsets, so
    `bpm_precise` holds over minutes (a two-decimal tempo drifts about 0.3 s over four minutes); `drift` reports how far
    the snapped beats wander from that steady line in 20 s windows. `bpm` replaces the detected tempo when the artist
    or the project file gives it. `accents` adds the low-band (30-120 Hz, kick) energy of every beat relative to the
    song's median beat, so the edit can tell hits from ordinary beats."""
    rate, hop = 11025, 128
    samples = _decode(path, rate, max_seconds, timeout)
    require(len(samples) > rate * 2, "Need at least two seconds of audio for a beat grid")
    count = len(samples) // hop
    energy = [math.log10(1e-3 + sum(v * v for v in samples[k * hop:(k + 1) * hop]) / hop) for k in range(count)]
    onset = [0.0] + [max(0.0, energy[k] - energy[k - 1]) for k in range(1, count)]
    mean = sum(onset) / len(onset)
    centred = [v - mean for v in onset]
    per_second = rate / hop
    best = None
    scores = {}
    for lag in range(int(per_second * 60 / max_bpm), int(per_second * 60 / min_bpm) + 2):
        value = sum(centred[k] * centred[k + lag] for k in range(count - lag)) / (count - lag)
        tempo = 60 * per_second / lag
        weight = math.exp(-0.5 * (math.log2(tempo / 120) / 0.9) ** 2)
        scores[lag] = value
        if best is None or value * weight > best[1]:
            best = (lag, value * weight)
    lag = best[0]
    left, mid, right = scores.get(lag - 1, scores[lag]), scores[lag], scores.get(lag + 1, scores[lag])
    denominator = left - 2 * mid + right
    period = lag + (0.5 * (left - right) / denominator if denominator < 0 else 0)
    period = min(per_second * 60 / min_bpm, max(per_second * 60 / max_bpm, period))
    if bpm is not None:
        require(20 <= float(bpm) <= 300, "--bpm must be between 20 and 300")
        period = per_second * 60 / float(bpm)
    phase_scores = []
    for phase in range(int(period) + 1):
        total, k = 0.0, 0
        while phase + k * period < count:
            n = min(count - 1, int(round(phase + k * period)))
            total += max(onset[max(0, n - 1):n + 2])
            k += 1
        phase_scores.append(total)
    phase = max(range(len(phase_scores)), key=phase_scores.__getitem__)
    def snap(phase, period):
        beats, strength, anchored = [], [], []
        k = 0
        while phase + k * period < count:
            n = min(count - 1, int(round(phase + k * period)))
            window = range(max(0, n - 3), min(count, n + 4))
            peak = max(window, key=onset.__getitem__)
            if onset[peak] > mean * 2:
                n = peak
                anchored.append((k, (n + 0.5) * hop / rate))
            beats.append(round((n + 0.5) * hop / rate, 4))
            strength.append(round(onset[n], 4))
            k += 1
        return beats, strength, anchored

    beats, strength, anchored = snap(phase, period)
    fit = None
    if bpm is None:
        # The autocorrelation tempo is only good to about half a percent, so a grid built from it slips by a beat over
        # a long song. Number every clear onset by its distance from the previous one (an exact whole number of beats),
        # fit a line through them, then snap a grid built from that line.
        peaks = [n for n in range(1, count - 1) if onset[n] > mean * 2 and onset[n] == max(onset[max(0, n - 3):n + 4])]
        numbered, k, last = [], 0, None
        for n in peaks:
            if last is not None:
                steps = (n - last) / period
                if abs(steps - round(steps)) > 0.2 or round(steps) == 0:
                    continue
                k += round(steps)
            numbered.append((k, (n + 0.5) * hop / rate))
            last = n
        fit = _fit_grid(numbered, period * hop / rate, phase * hop / rate)
        if fit:
            period = fit[1] * rate / hop
            phase = (fit[0] * rate / hop - 0.5) % period
            beats, strength, anchored = snap(phase, period)
            fit = _fit_grid(anchored, period * hop / rate, phase * hop / rate)
    variance = sum(v * v for v in centred) / count
    # Periodicity of the onsets at the chosen lag relative to their total variance: near 1 for a steady pulse.
    confidence = max(0.0, min(1.0, scores[lag] / variance)) if variance > 0 else 0.0
    result = {"status": "beat_grid", "bpm": round(60 * per_second / period, 2), "confidence": round(confidence, 3),
              "beats": beats, "strength": strength, "analyzed_seconds": round(len(samples) / rate, 3),
              "method": "energy onsets, autocorrelation tempo, steady grid snapped to onsets within 3 hops (35 ms)",
              "limitations": ["Downbeats and bars are not detected; count them from a strong beat and check by ear.",
                              "Tempo changes, rubato and beatless music give an unreliable grid.",
                              "Half or double tempo is possible; check against the music before cutting."]}
    typical = sorted(strength)[len(strength) // 2] if strength else 0
    if typical < 0.15:
        # The grid lands on rises of under about 1.5 dB: a periodic level ripple, not audible beats.
        confidence = min(confidence, 0.2)
        result["confidence"] = round(confidence, 3)
    warnings = []
    if confidence < 0.3:
        warnings.append("low_confidence: no steady pulse found; cut to the music by ear or supply the tempo.")
    if bpm is not None:
        first = _fit_phase(anchored, period * hop / rate, phase * hop / rate)
        result["bpm_precise"] = round(float(bpm), 3)
        result["grid"] = {"first_beat": round(first, 4), "period": round(60 / float(bpm), 6), "source": "supplied tempo"}
        result["drift"] = _drift(anchored, first, 60 / float(bpm))
    elif fit:
        first, beat_period = fit
        result["bpm_precise"] = round(60 / beat_period, 3)
        result["grid"] = {"first_beat": round(first, 4), "period": round(beat_period, 6),
                          "source": f"line fit through {len(anchored)} onset beats"}
        result["drift"] = _drift(anchored, first, beat_period)
    if result.get("drift", {}).get("max_ms", 0) > 20:
        warnings.append(f"tempo_drift: the snapped beats wander up to {result['drift']['max_ms']} ms from a steady grid "
                        "(live playing or a tempo change); cut to the snapped beats and check by ear.")
    if warnings:
        result["warnings"] = warnings
    if accents:
        result["accents"] = beat_accents(path, beats, max_seconds, timeout)
    if fps is not None:
        rate_fps = Fraction(str(fps)) if not isinstance(fps, Fraction) else fps
        result["fps"] = str(rate_fps)
        result["beat_frames"] = [int(round(Fraction(str(b)) * rate_fps)) for b in beats]
    return result


def _fit_phase(anchored, period, fallback):
    if not anchored:
        return fallback
    offsets = sorted(t - k * period for k, t in anchored)
    return offsets[len(offsets) // 2]


def _fit_grid(anchored, period, fallback):
    """Least-squares line t = first + k * period through the onset-anchored beats, after dropping outliers over 40 ms."""
    if len(anchored) < 8:
        return None
    points = anchored
    for _ in range(2):
        n = len(points)
        mk = sum(k for k, _ in points) / n
        mt = sum(t for _, t in points) / n
        sxx = sum((k - mk) ** 2 for k, _ in points)
        if sxx == 0:
            return None
        slope = sum((k - mk) * (t - mt) for k, t in points) / sxx
        first = mt - slope * mk
        kept = [(k, t) for k, t in points if abs(t - first - k * slope) <= 0.04]
        if len(kept) < 8 or len(kept) == len(points):
            break
        points = kept
    if abs(slope - period) > 0.05 * period:
        return None
    return first, slope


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
            "note": "Onsets are measured on 11.6 ms steps; under about 10 ms is measurement noise."}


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


def audible_end(path, threshold_db=-50, max_seconds=1200, timeout=300):
    """Seconds from the file's start to the end of its last sound above threshold_db (10 ms blocks): the track's real ending,
    without trailing digital silence."""
    rate, block = 11025, 110
    samples = _decode(path, rate, max_seconds, timeout)
    require(len(samples) > block, "The music file has no decodable audio")
    limit = (32768 * 10 ** (threshold_db / 20)) ** 2
    for k in range(len(samples) // block - 1, -1, -1):
        chunk = samples[k * block:(k + 1) * block]
        if sum(v * v for v in chunk) / block > limit:
            return round((k + 1) * block / rate, 4)
    raise FrameCutError("invalid_input", f"No sound above {threshold_db} dBFS in the music file")


def plan_music_backtime(project, sequence_id, asset_id, ending, end_frame=None, start_frame=0, land_at=None, beats=None,
                        fade_in_frames=None, event_id="music", gain_db=0):
    """Back-time a music track: start it early enough (cutting its head) that its real ending lands on end_frame.

    `ending` is the track's audible end in seconds (from audible_end); `land_at` is the moment of the track to land on
    end_frame (default: the ending itself, so the last sound stops on that frame; pass the final hit to let the tail ring on).
    With a beat grid the entry moves to the next beat (at most one frame early, so its attack is kept). The head is
    cut, so the entry gets a short gain ramp; the ending never fades. Returns a plan and one set_audio operation to review."""
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    asset = project["assets"].get(asset_id)
    require(asset is not None and asset["probe"].get("has_audio"), "The music asset has no audio stream")
    fps = ratio(seq["fps"])
    end_frame = seq["duration"] if end_frame is None else integer(end_frame, "end frame", 1, seq["duration"])
    integer(start_frame, "start frame", 0, end_frame - 1)
    ending = Fraction(str(ending))
    land = ending if land_at is None else Fraction(str(land_at))
    require(0 < land <= ending, "--land-at must be inside the track, at or before its audible end")
    warnings, snapped = [], None
    # The entry frame for a given point of the track: the track time t plays at timeline frame end_frame - (land - t) * fps.
    whole = end_frame - math.floor(land * fps) > start_frame  # the whole track fits: it starts at its own beginning
    start = end_frame - math.floor(land * fps) if whole else start_frame
    head = land - Fraction(end_frame - start) / fps
    if beats is not None and not whole:
        candidates = [b for b in (Fraction(str(v)) for v in beats["beats"]) if b < land
                      and end_frame - math.ceil((land - b) * fps) >= start]
        if candidates:
            snapped = candidates[0]
            start = end_frame - math.ceil((land - snapped) * fps)
            head = land - Fraction(end_frame - start) / fps
            if Fraction(start - start_frame) / fps > 2:
                warnings.append(f"beat_shift: the entry moved {float(Fraction(start - start_frame) / fps):.2f} s later to reach a beat; "
                                "listen, or pass a lower --start-frame")
        else:
            warnings.append("no_beat: no beat left between the entry and the landing point; the entry is not on a beat")
    if not whole and beats is None:
        warnings.append("entry_not_on_beat: without --beats the track enters mid-bar; run `beats` and pass it, then listen to the entry")
    if whole:
        warnings.append(f"music_shorter_than_slot: no music from frame {start_frame} to {start}; extend the track by whole bars, "
                            "loop a phrase or start the picture later")
    tail = ending - land
    event_end = min(seq["duration"], end_frame + math.ceil(tail * fps))
    duration = event_end - start
    tb, origin = Fraction(asset["probe"]["time_base"]), Fraction(asset["probe"]["start_pts"]) * Fraction(asset["probe"]["time_base"])
    source_in = round((max(head, Fraction(0)) + origin) / tb)
    if fade_in_frames is None:
        fade_in_frames = 0 if whole else max(1, round(fps / 10)) if snapped is not None else round(fps / 2)
    fade_in_frames = integer(fade_in_frames, "fade-in frames", 0, max(0, duration - 1))
    event = {"id": event_id, "asset": asset_id, "start": start, "duration": duration, "source_in": source_in, "bus": "music",
             "note": f"Back-timed: track {float(land):.3f} s lands on frame {end_frame}; head cut {float(max(head, 0)):.3f} s."}
    if gain_db:
        event["gain_db"] = gain_db
    if fade_in_frames:
        event["keyframes"] = {"gain_db": [{"frame": 0, "value": -40, "easing": "smooth"}, {"frame": fade_in_frames, "value": 0}]}
    audio = [e for e in seq.get("audio", []) if e["id"] != event_id]
    for other in audio:
        if other.get("bus") == "music" and other.get("start", 0) < event_end and other.get("start", 0) + other["duration"] > start:
            warnings.append(f"music_overlap: {other['id']} also plays music in this span; remove or shorten it")
    operation = {"op": "set_audio", "sequence": sequence_id, "value": [*audio, event]}
    apply_operations(project, [operation])  # validates the event against the asset (handles, PTS, bus)
    return {"status": "backtime_plan", "sequence": sequence_id, "asset": asset_id, "event": event,
            "entry_frame": start, "landing_frame": end_frame, "track_landing_seconds": float(land), "track_ending_seconds": float(ending),
            "head_cut_seconds": float(max(head, Fraction(0))), "entry_beat_seconds": float(snapped) if snapped is not None else None,
            "fade_in_frames": fade_in_frames, "warnings": warnings, "operations": [operation],
            "limitations": ["The ending is the last sound above the threshold; a long reverb tail can make it later than the final hit "
                            "(pass --land-at with the hit time).",
                            "Bars and downbeats are not detected: check that the entry sits on a bar's first beat by ear.",
                            "A cut inside the track (removing bars to fit) is not planned here; split the music by hand on a downbeat."]}
