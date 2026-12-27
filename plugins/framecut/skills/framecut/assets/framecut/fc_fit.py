"""Music cut to a length: `fit-music` leaves out or repeats whole bars where the song resembles itself, and keeps its own ending.

Every beat gets a small portrait: its chord and how loud its low, middle and high parts are. A join from one beat to another is good
when the four beats before and after it look alike on both sides, on the same count of the bar. The cheapest chain of such joins that
gives the length wins; what is left over is taken up by a slightly different speed. Needs only FFmpeg."""
from __future__ import annotations

import copy
import math
import re
import wave
from contextlib import nullcontext
from fractions import Fraction
from os import PathLike

from fc_core import apply_operations, integer, number, ratio, require
from fc_music import fit_fade, music_overlaps, previous_music
from fc_time import audio_start, fraction_data
from music_map import RATE, _floats, envelopes, note_changes

AROUND = 4                 # beats compared on each side of a join
SHORTEST = 8               # beats played between two joins
JOIN = .1                  # what any join costs, so one good join beats three
CLEAR, FAIR = .16, .28     # a join up to the first is hardly noticed; above the second it is likely heard
FINE = 8000                # samples a second for laying two attacks on each other


def portraits(path, beats, seconds):
    """(chord as a unit vector or None, levels in dB of three bands in both halves of the beat) for every beat."""
    bands = envelopes(path, seconds)
    _, chords = note_changes(path, beats, seconds)
    ends = [*beats[1:], beats[-1] + (beats[-1] - beats[-2])]
    peaks = [max(band) + 1e-10 for band in bands]
    rows = []
    for a, b, chord in zip(beats, ends, chords):
        size = math.sqrt(sum(v * v for v in chord)) if chord else 0
        levels = []
        for band, peak in zip(bands, peaks):
            for x, y in ((a, (a + b) / 2), ((a + b) / 2, b)):
                part = band[int(x * RATE):max(int(x * RATE) + 1, int(y * RATE))] or [0.0]
                levels.append(max(-45.0, 10 * math.log10(sum(part) / len(part) / peak + 1e-10)))
        rows.append(([v / size for v in chord] if size else None, levels))
    return rows


def unlike(a, b):
    """0 for two beats that sound the same, 1 for two that have nothing in common."""
    if a[0] and b[0]:
        chord = min(1.0, 2.5 * (1 - sum(p * q for p, q in zip(a[0], b[0]))))
    else:
        chord = 0.0 if a[0] is b[0] else 1.0
    return .55 * chord + .45 * min(1.0, sum(abs(p - q) for p, q in zip(a[1], b[1])) / len(a[1]) / 9)


def joins(rows, beats, meter, first, words, longer):
    """[(cost, unlikeness, leave at beat, enter at beat)], the best few for every number of beats left out or repeated."""
    n, found = len(rows), []
    half = meter // 2 if meter and meter % 2 == 0 else None
    busy = [any(a + .03 < beat < b - .03 for a, b in words) for beat in beats[:n]]
    weights = [1.0 if k in (-1, 0) else .7 for k in range(-AROUND, AROUND)]
    scale = sum(weights)
    # Neighbouring joins that skip the same length share seven of eight beat comparisons.
    # Finish one length at a time so even a concert needs only one row of scores in memory.
    for distance in range(meter or 4, n - 2 * SHORTEST):
        step = -distance if longer else distance
        extra = 0.0
        if meter and step % meter:
            if step % meter != half:
                continue
            extra += .12
        if meter and step % (4 * meter):
            extra += .03
        start = SHORTEST + max(0, -step)
        end = n - SHORTEST - max(0, step)
        scores = [unlike(rows[k], rows[k + step]) for k in range(start - AROUND, end + AROUND - 1)]
        best = []
        for pos, i in enumerate(range(start, end)):
            j = i + step
            penalty = extra + (.03 if meter and (i - first) % meter else 0)
            penalty += .25 * (busy[i] + busy[j])
            differs = sum(w * v for w, v in zip(weights, scores[pos:pos + len(weights)])) / scale
            best.append((differs + penalty + JOIN, differs, i, j))
            if len(best) > 24:
                best.sort()
                del best[6:]
        found.extend(sorted(best)[:4])
    return found


def chain(edges, beats, total, wanted, stretch, most):
    """The cheapest joins that bring `total` seconds to `wanted`: (cost, [edges], seconds played at normal speed)."""
    def judged(cost, moved):
        length = total + moved
        speed = length / wanted
        if speed > 1 + stretch or length <= 0:
            return None
        short = max(0.0, wanted - length / (1 - stretch))
        return cost + .06 * min(1, abs(speed - 1) / max(stretch, 1e-6)) + .25 * short + (10 if short > 2.5 else 0)
    best, need = None, wanted - total
    start = judged(0.0, 0.0)
    if start is not None:
        best = (start, [], total)
    edges = sorted(edges)
    layer = {0: [(0.0, 0, [], 0.0)]}
    for _ in range(most):
        following = {}
        for kept in layer.values():
            for cost, last, path, moved in kept:
                for edge in edges:
                    now = cost + edge[0]
                    if best is not None and now >= best[0]:
                        break
                    if edge[2] < last + SHORTEST:
                        continue
                    gone = moved + beats[edge[2]] - beats[edge[3]]
                    if (need < 0 and total + gone < wanted * (1 - stretch) - 2.5) or (need > 0 and total + gone > wanted * (1 + stretch)):
                        continue
                    again = .04 * sum(1 for e in path if e[2:] == edge[2:])
                    full = judged(now + again, gone)
                    if full is not None and (best is None or full < best[0]):
                        best = (full, [*path, edge], total + gone)
                    row = following.setdefault((round(gone, 1), edge[3] // 16), [])
                    row.append((now + again, edge[3], [*path, edge], gone))
                    if len(row) > 6:
                        row.sort(key=lambda r: (r[0], r[1]))
                        del row[2:]
        layer = {k: sorted(v, key=lambda r: (r[0], r[1]))[:2] for k, v in following.items()}
        if not layer:
            break
    return best


def exact(seconds):
    return Fraction(round(seconds * 1_000_000), 1_000_000)


def aligned(samples, leave, enter):
    """Seconds to add to `enter` so the attacks of both places fall together, within 20 ms, and how alike they are there."""
    size, reach = int(.35 * FINE), int(.02 * FINE)
    a, b = int((leave - .15) * FINE), int((enter - .15) * FINE)
    if a < 0 or b - reach < 0 or a + size > len(samples) or b + reach + size > len(samples):
        return 0.0, 0.0
    here = samples[a:a + size:2]
    energy = math.sqrt(sum(v * v for v in here))
    best = (0.0, 0)
    for shift in range(-reach, reach + 1):
        there = samples[b + shift:b + shift + size:2]
        size_there = math.sqrt(sum(v * v for v in there))
        if energy and size_there:
            score = sum(p * q for p, q in zip(here, there)) / energy / size_there - .0005 * abs(shift)
            best = max(best, (score, shift))
    return (best[1] / FINE, best[0]) if best[0] > .5 else (0.0, best[0])


def vocal_gap(words, song, stop, lap, leave, enter, begin, last):
    """Move only the overlap, keeping the same two beats aligned and the same total length."""
    def touched(frame):
        found = []
        for shift in (0, enter - leave):
            a, b = song(frame - lap) + shift, song(frame) + shift
            found.extend(w["text"] for w, (x, y) in words.near(a, b) if a < y and b > x)
        return list(dict.fromkeys(found))

    crossing = touched(stop)
    if crossing:
        # Stay inside the 350 ms compared in aligned(), and off the attack itself.
        step = song(stop) - song(stop - 1)
        beat = stop + (leave - song(stop)) / step
        before = max(begin + lap, math.ceil(beat - Fraction(15, 100) / step) + lap)
        after = min(last - 1, math.floor(beat + Fraction(20, 100) / step))
        for frame in sorted(range(before, after + 1), key=lambda f: abs(f - stop)):
            if frame > stop and song(frame - lap) < leave + Fraction(8, 1000):
                continue
            if not touched(frame):
                return frame, []
    return stop, crossing


def plan_fit(project, sequence_id, asset_id, source, ending, grid, start_frame=0, end_frame=None, stretch=2.0, most=6, event_id="music", gain_db=0.0, duck_db=None):
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    asset = project["assets"].get(asset_id)
    require(asset is not None and asset["probe"].get("has_audio"), "The music asset has no audio stream")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,50}", event_id), "Invalid --id")
    fps = ratio(seq["fps"])
    end_frame = seq["duration"] if end_frame is None else integer(end_frame, "end frame", 1, seq["duration"])
    integer(start_frame, "start frame", 0, end_frame - 1)
    stretch = number(stretch, "--stretch", 0, 4) / 100
    integer(most, "--max-joins", 0, 40)
    wanted = float(Fraction(end_frame - start_frame) / fps)
    beats = [float(b) for b in grid.get("beats", []) if float(b) < ending]
    require(len(beats) >= 2 * SHORTEST + AROUND, "This song has no steady beat to cut on; use backtime-music, which keeps the ending and cuts the head", "unsupported_operation")
    meter = grid.get("meter") or {}
    known = meter.get("confidence") in ("clear", "likely") and grid.get("bars")
    count, first = (meter["beats_per_bar"], grid["bars"][0]["beat"]) if known else (None, 0)
    analysis = project["analyses"].get(asset_id, {})
    timed = [w for w in analysis.get("words", []) if w.get("start") is not None]
    words = [(w["start"], w["end"]) for w in timed]
    longer = wanted > ending
    warnings = [] if known else ["bars_unknown: the bar lines of this song are uncertain; listen to every join, or run `beats` again with --downbeat-at"]
    mapped = min(ending, grid.get("analyzed_seconds", beats[-1] + beats[-1] - beats[-2]))
    if mapped + .1 < ending:
        warnings.append(f"partial_map: joins can only use the first {mapped:g} s. The original ending is at {ending:g} s.")
    # A full-length fit within the allowed speed costs at most .06 in chain().
    # Every cut costs at least JOIN (.1), so comparing beats cannot improve that fit.
    search = most and not 1 - stretch <= ending / wanted <= 1 + stretch
    if search:
        require(ending - beats[-1] <= wanted * (1 + stretch),
                "The music after the last mapped beat alone exceeds the slot. Use backtime-music to keep the ending.", "unsupported_operation")
    # A path is ready to read. Enter a selected-track window only if a join could win.
    window = nullcontext(source) if not search or isinstance(source, (str, PathLike)) else source
    with window as track:
        edges = joins(portraits(track, beats, mapped + 1), beats, count, first, words, longer) if search else []
        best = chain(edges, beats, ending, wanted, stretch, most)
        require(best is not None, f"No chain of up to {most} joins brings {ending:.1f} s to {wanted:.1f} s. Raise --max-joins or --stretch, or use backtime-music", "unsupported_operation")
        _, path, _ = best
        sound = _floats(track, f"aformat=sample_fmts=fltp:channel_layouts=mono,aresample={FINE}", mapped + 1) if path else []
    told, moves = [], []
    for cost, differs, i, j in path:
        shift, alike = aligned(sound, beats[i], beats[j])
        moves.append((exact(beats[i]), exact(beats[j] + shift)))
        sections = [next((s["letter"] for s in grid.get("sections", []) if s["start"] - .05 <= beats[k] < s["end"] - .05), None) for k in (i, j)]
        told.append({"leaves": round(beats[i], 3), "enters": round(beats[j] + shift, 3), "bars": round((j - i) / count, 2) if count else None, "beats": j - i, "sections": sections,
                     "unlike": round(differs, 3), "verdict": "clean" if differs <= CLEAR else "listen" if differs <= FAIR else "likely heard"})
    # Use the actual aligned splices and the file boundary on one clock. Rounding
    # speed before deciding how many frames fit can drop the entire last attack.
    skipped = sum(enter - leave for leave, enter in moves)
    available = Fraction(str(asset["probe"]["duration"])) - skipped
    length = min(available, exact(ending) - skipped)
    limit = Fraction(str(stretch)).limit_denominator(10**9)
    frames = min(end_frame - start_frame, math.floor((available + Fraction(1, 1000)) * fps / (1 - limit)))
    require(frames > 0 and length > 0, "No music left after the joins. Try backtime-music.", "unsupported_operation")
    speed = max(1 - limit, min(1 + limit, length * fps / frames))
    if abs(speed - 1) < Fraction(1, 20000) and length <= frames / fps <= available:
        speed = Fraction(1)
    last = start_frame + min(frames, math.ceil(length * fps / speed))
    clipped = length - speed * (last - start_frame) / fps
    if clipped > 0:
        warnings.append(f"tail_clipped: the speed limit leaves {float(clipped * 1000):.1f} ms of the song outside the fit. "
                        "Check the last note, allow more stretch or use backtime-music.")
    early = wanted - min(float(length / speed), float((last - start_frame) / fps))

    # Place the blend just before the beat when possible.
    vocals = None
    if timed and path:
        from fc_captions import WordTimes
        vocals = WordTimes(timed)
    lap = max(1, round(fps / 30))
    events, begin, offset = [], start_frame, Fraction(0)              # song second = offset + speed * seconds since start_frame
    def song(frame):
        return offset + speed * Fraction(frame - start_frame) / fps
    for n, (leave, enter) in enumerate([*moves, (None, None)]):
        if leave is None:
            stop = last
        else:
            beat = start_frame + (leave - offset) / speed * fps
            stop = math.floor(beat - Fraction(8, 1000) * fps)
            if vocals:
                original = stop
                stop, crossing = vocal_gap(vocals, song, stop, lap, leave, enter, begin, last)
                if crossing:
                    told[n]["timed_words"] = crossing
                    if told[n]["verdict"] == "clean":
                        told[n]["verdict"] = "listen"
                    warnings.append(f"vocal_join: the blend at {float(stop / fps):.2f} s crosses timed singing. Listen to both sides before applying, "
                                    "or keep the phrase whole and change the film length.")
                elif original != stop:
                    told[n]["shift_frames"] = stop - original
        event = {"id": event_id if not n else f"{event_id}-{n + 1}", "asset": asset_id, "start": begin, "duration": stop - begin, "bus": "music"}
        event.update(audio_start(asset, max(0, song(begin))))
        if speed != 1:
            event["speed_curve"] = [{"frame": f, "speed": fraction_data(speed)} for f in (0, stop - begin)]
        if gain_db:
            event["gain_db"] = gain_db
        if duck_db is not None:
            event["duck_db"] = duck_db
        if n:
            event["fade"] = float(Fraction(lap) / fps)
        elif leave is not None:
            event["keyframes"] = fit_fade(stop - begin, lap)
        events.append(event)
        if leave is not None:
            told[n]["frame"] = stop
            told[n]["at"] = round(float(Fraction(stop) / fps), 2)
            begin = stop - lap
            offset += enter - leave
    tail = events[-1]
    old, replaced = previous_music(seq, event_id)
    names = {e["id"] for e in events}
    for other in old:
        require(other["id"] not in names, f"{other['id']} belongs to another sound. Choose a different --id for this fit.", "edit_conflict")
    warnings.extend(music_overlaps(project, seq, old, start_frame, tail["start"] + tail["duration"]))
    clean = None
    if any(j["verdict"] == "likely heard" for j in told):
        once = [beats[i] - beats[j] for _, differs, i, j in edges if differs <= CLEAR]
        lengths = {round(ending + a + b, 2) for a in once for b in [0.0, *once] if ending + a + b > 2 * SHORTEST * (beats[1] - beats[0])}
        clean = []
        for value in sorted(lengths, key=lambda v: abs(v - wanted)):
            if all(abs(value - other) > .5 for other in clean) and len(clean) < 3:
                clean.append(value)
        warnings.append("weak_join: the song does not repeat well enough here; listen, " + (f"move the end to one of {sorted(clean)} s after the music starts, " if clean else "") + "or use backtime-music")
    if early > .75:
        warnings.append(f"ends_early: the song's last sound comes {early:.1f} s before the end; let the picture end with it, or raise --stretch")
    operation = {"op": "set_audio", "sequence": sequence_id, "value": [*copy.deepcopy(old), *events]}
    apply_operations(project, [operation])
    return {"status": "fit_plan", "sequence": sequence_id, "asset": asset_id, "song_seconds": round(ending, 3), "wanted_seconds": round(wanted, 3), "joins": told,
            **({"replaced": replaced} if replaced else {}),
            **({"clean_lengths_seconds": sorted(clean)} if clean else {}), "speed_percent": round(float(speed) * 100, 3), "ends_early_seconds": round(max(0.0, early), 3), "events": [e["id"] for e in events], "warnings": warnings, "operations": [operation],
            "limitations": ["The joins are chosen by measured likeness of chords and levels, not by ear: listen to each one, above all under singing."]}


def write_joins(root, project, plan, cache, out, around=4.0):
    """A WAV with every join as the film will play it: `around` seconds on each side, half a second of silence between two joins."""
    from fc_render import soundtrack
    from fc_time import trim_time
    seq = copy.deepcopy(next(s for s in project["sequences"] if s["id"] == plan["sequence"]))
    names = set(plan["events"])
    events = [e for e in plan["operations"][0]["value"] if e["id"] in names]
    fps, starts, wrote = ratio(seq["fps"]), [], 0
    # Keep every source start (including its resampling phase). Skip only leading silence
    # on a whole sample boundary, and leave a second after the excerpts for fades and limiter lookahead.
    joins = [j["frame"] for j in plan["joins"]]
    pad = math.ceil((Fraction(str(around)) + 1) * fps)
    period = (48000 / fps).denominator
    shift = max(0, min(events[0]["start"], min(joins)) - pad) // period * period
    stop = min(seq["duration"], max(joins) + pad)
    seq["duration"], seq["audio"] = stop - shift, []
    for event in events:
        length = stop - event["start"]
        if length < event["duration"]:
            event = trim_time(event, 0, length, project["assets"][event["asset"]], fps)
        seq["audio"].append({**event, "start": event["start"] - shift})
    seq["tracks"] = []
    seq["clips"] = []
    mix = soundtrack(root, project, seq, {}, cache)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(mix), "rb") as reader, wave.open(str(out), "wb") as writer:
        rate, size = reader.getframerate(), reader.getnchannels() * reader.getsampwidth()
        writer.setparams(reader.getparams())
        for join in plan["joins"]:
            middle = int(Fraction(join["frame"] - shift) / fps * rate)
            first, last = max(0, middle - int(around * rate)), min(reader.getnframes(), middle + int(around * rate))
            reader.setpos(first)
            starts.append(round((wrote + middle - first) / rate, 2))
            writer.writeframes(reader.readframes(last - first) + bytes(size * (rate // 2)))
            wrote += last - first + rate // 2
    return starts
