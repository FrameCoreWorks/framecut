#!/usr/bin/env python3
"""Music map of a song: beats, tempo changes, bars, sections and energy, with stated doubt. Needs only FFmpeg.

    python3 music_map.py song.wav [--bpm 128] [--beats-per-bar 3] [--downbeat 1.84] [--json map.json]

FrameCut owns this file and FrameMotion keeps a byte-identical copy, so a film cut in one and animated in the other
follows one map. How it works:
  onsets    energy rises in three bands (kick, body, hats), measured every 5 ms
  tempo     autocorrelation in 8 s windows joined into one path, so the tempo may change during the song
  beats     the best chain of beats along that path (dynamic programming), then a line fit wherever the tempo is steady
  bars      which beat carries the kick, the chord change and the level change; 3 or 4 beats per bar
  sections  bars that differ in level, brightness and harmony from the bars before them, on bar lines
Every part says how sure it is. A person or the lyrics, not this file, decide which section is the chorus.
"""
from __future__ import annotations

import argparse
import array
import json
import math
import subprocess
import sys

RATE = 200                # envelope steps per second
SCHEMA = "framecore-music-map/1"
NOTES = [55 * 2 ** (n / 12) for n in range(12, 48)]         # A2 to G#5: three octaves of chord tones
NOTE_RATE = 2000


class MusicMapError(Exception):
    pass


def _floats(path, chain, seconds, complex_graph=False):
    command = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-t", str(seconds), "-vn"]
    command += ["-filter_complex", chain, "-map", "[out]"] if complex_graph else ["-af", chain]
    done = subprocess.run([*command, "-f", "f32le", "-"], capture_output=True, stdin=subprocess.DEVNULL)
    if b"matches no streams" in done.stderr or b"does not contain any stream" in done.stderr:
        raise MusicMapError("This file has no sound")
    if done.returncode:
        raise MusicMapError(f"FFmpeg could not read the sound: {done.stderr.decode('utf-8', 'replace')[-400:]}")
    values = array.array("f")
    values.frombytes(done.stdout[:len(done.stdout) // 4 * 4])
    return values


def envelopes(path, seconds):
    """Energy of the low, middle and high band, RATE values a second."""
    band = {"a": "lowpass=f=150,lowpass=f=150", "b": "highpass=f=150,lowpass=f=2500", "c": "highpass=f=2500,highpass=f=2500"}
    graph = "[0:a:0]aformat=sample_fmts=fltp:channel_layouts=mono,aresample=22050,asplit=3[a][b][c];"
    graph += "".join(f"[{k}]{f},asplit=2[{k}1][{k}2];[{k}1][{k}2]amultiply,aresample={RATE}[{k}3];" for k, f in band.items())
    merged = _floats(path, graph + "[a3][b3][c3]join=inputs=3:channel_layout=2.1[out]", seconds, True)
    return [[max(0.0, v) for v in merged[k::3]] for k in range(3)]


def rises(energy):
    """Positive jumps of the level, so a quiet verse and a loud chorus give onsets of similar size."""
    floor = max(1e-10, 1e-4 * sum(energy) / max(1, len(energy)))
    level = [math.log(floor + v) for v in energy]
    out = [0.0] * len(level)
    for i in range(3, len(level) - 1):
        out[i] = max(0.0, (level[i] + level[i + 1]) - (level[i - 3] + level[i - 2])) / 2
    return out


def blend(bands):
    """One onset curve: each band against its own usual size, hats counted least because they fill the off-beats."""
    total = [0.0] * len(bands[0])
    for curve, weight in zip(bands, (1.0, 1.0, .45)):
        peak = sorted(curve)[int(.98 * (len(curve) - 1))]
        if peak > .15:
            for i, v in enumerate(curve):
                total[i] += weight * min(2.0, v / peak)
    return total


def tempo_path(onset, low, high):
    """[(beat length in steps, strength)] for every second, following one path through the windows."""
    coarse = [onset[i] + onset[i + 1] for i in range(0, len(onset) - 1, 2)]
    rate, half = RATE / 2, int(4 * RATE / 2)
    tempi = [low * 2 ** (k / 48) for k in range(int(48 * math.log2(high / low)) + 1)]
    longest = int(4 * 60 * rate / low) + 2
    rows = []
    for second in range(max(1, len(coarse) // int(rate))):
        middle = int((second + .5) * rate)
        a = max(0, min(middle - half, len(coarse) - 2 * half))
        window = coarse[a:a + 2 * half]
        middle_level = sum(window) / max(1, len(window))
        window = [v - middle_level for v in window]
        power = sum(v * v for v in window) or 1.0
        reach = min(longest, int(.75 * len(window)))
        same = [sum(map(float.__mul__, window[lag:], window)) / power * len(window) / (len(window) - lag) if lag else 1.0 for lag in range(reach)]

        def at(lag):
            i = int(lag)
            return same[i] + (same[i + 1] - same[i]) * (lag - i) if i + 1 < reach else 0.0
        scores = []
        for bpm in tempi:
            beat = 60 * rate / bpm
            comb = (at(beat) + .7 * at(2 * beat) + .4 * max(at(3 * beat), at(4 * beat))) / 2.1
            scores.append(comb * math.exp(-.5 * (math.log2(bpm / 118) / .85) ** 2))
        rows.append(scores)
    # One path: staying near the last tempo is free, a jump costs more than one weak window can win.
    n, best, back = len(tempi), rows[0][:], []
    for scores in rows[1:]:
        top = max(range(n), key=best.__getitem__)
        step, links = [], []
        for k in range(n):
            near = max(range(max(0, k - 3), min(n, k + 4)), key=lambda j: best[j] - .02 * abs(j - k))
            stay, jump = best[near] - .02 * abs(near - k), best[top] - .9
            links.append(near if stay >= jump else top)
            step.append(scores[k] + max(stay, jump))
        best = step
        back.append(links)
    k = max(range(n), key=best.__getitem__)
    path = [k]
    for links in reversed(back):
        k = links[k]
        path.append(k)
    path.reverse()
    overall = [mean([r[j] for r in rows]) for j in range(n)]
    peaks = sorted((j for j in range(n) if overall[j] == max(overall[max(0, j - 3):j + 4])), key=overall.__getitem__, reverse=True)[:4]
    return [(60 * RATE / tempi[k], rows[i][k]) for i, k in enumerate(path)], [(tempi[j], overall[j]) for j in peaks]


def one_tempo(onset, candidates):
    """(beat seconds, first beat, other counts that fit) when one unchanging tempo runs through the whole song, else None.

    Most produced music is made to a click. A sparse intro or a busy fill can throw a beat follower off, but the onsets
    of the whole song still line up on one grid, and every stretch of it agrees on where the grid sits."""
    peaks = [(i, onset[i]) for i in range(1, len(onset) - 1) if onset[i] > .1 and onset[i - 1] <= onset[i] > onset[i + 1]]
    if len(peaks) < 16:
        return None
    span = (peaks[-1][0] - peaks[0][0]) / RATE
    weight = sum(w for _, w in peaks)

    def turn(rate, part):
        real = imag = 0.0
        for i, w in part:
            angle = 2 * math.pi * rate * i / RATE
            real += w * math.cos(angle)
            imag += w * math.sin(angle)
        return real, imag

    def lock(near):
        """(rate, agreement, size) of the most regular turn close to a rate in beats a second."""
        step = 1 / (4 * span)
        reach = int(.012 * near / step) + 1
        size, rate = max((math.hypot(*turn(near + k * step, peaks)) / weight, near + k * step) for k in range(-reach, reach + 1))
        for fine in (step / 4, step / 16):
            size, rate = max((math.hypot(*turn(rate + k * fine, peaks)) / weight, rate + k * fine) for k in range(-3, 4))
        whole = math.atan2(*reversed(turn(rate, peaks)))
        groups, length = {}, 8 / rate * RATE
        for i, w in peaks:
            groups.setdefault(int(i / length), []).append((i, w))
        rows = []
        for part in groups.values():
            real, imag = turn(rate, part)
            off = abs((math.atan2(imag, real) - whole + math.pi) % (2 * math.pi) - math.pi) / (2 * math.pi)
            rows.append((math.hypot(real, imag), sum(w for _, w in part), off <= .09))
        total = sum(share for share, _, _ in rows)
        agree = sum(share for share, _, near in rows if near)
        firm = .25 * sorted(share / w for share, w, _ in rows)[int(.75 * len(rows))]
        third = max(1, math.ceil(len(rows) / 3))
        thirds = [rows[k:k + third] for k in range(0, len(rows), third)]
        whole_song = all(sum(w for share, w, near in part if near and share / w >= firm) >= .4 * sum(w for _, w, _ in part)
                         for part in thirds if sum(w for _, w, _ in part) > .1 * weight)
        # A song that changes tempo keeps the grid in one part only.
        return rate, agree / total if total and whole_song else 0.0, size

    # Equal hits on and off the beat cancel out at the beat itself, so the proof may come from every second beat or from
    # shorter notes instead.
    readings = []
    for bpm, score in candidates:
        for times in (1, .5, 2, 3, 4) if bpm <= 160 else (1, 2, 4):
            rate, agree, size = lock(bpm / 60 * times)
            if agree >= .84 and size >= .095:
                readings.append((score * agree * (.9 if times == 3 else 1), rate / times, agree))
    if not readings:
        return None
    best, rate, agree = max(readings)
    # Two against three: the same hits also carry another count, so the ear has to choose.
    others = sorted({round(60 * r, 1) for s, r, _ in readings if s >= .7 * best and min(abs(r / rate - x) for x in (2 / 3, 3 / 4, 4 / 3, 3 / 2)) < .01})
    # Where the beat sits: the place in the beat where the most attack gathers. The average direction would land between
    # the beat and a swung or off-beat hat.
    slots = [0.0] * 48
    for i, w in peaks:
        place = i / RATE * rate % 1 * 48
        for k in range(-2, 3):
            slot = int(place) + k
            slots[slot % 48] += w * max(0.0, 1 - abs(slot + .5 - place) / 2.5)
    return 1 / rate, (max(range(48), key=slots.__getitem__) + .5) / 48 / rate, others


def settle(onset, beat, first, count):
    """The grid of one tempo laid exactly on the attacks near it."""
    for reach in (7, 4):
        near = []
        for k in range(count):
            t, strength = anchor(onset, round((first + k * beat) * RATE), reach)
            if strength > .12:
                near.append((strength, k, t))
        near = sorted(near, reverse=True)[:max(8, int(.7 * len(near)))]
        points = [(k, t) for _, k, t in near if abs(t - first - k * beat) < .035]
        if len(points) < 8:
            break
        start, slope = line(points)
        if abs(slope / beat - 1) > .002:
            break
        first, beat = start, slope
    return beat, first


def chain_beats(onset, lengths):
    """The chain of beats with the strongest onsets whose spacing stays close to the tempo path."""
    count = len(onset)
    usual = sum(onset) / count
    spread = math.sqrt(sum((v - usual) ** 2 for v in onset) / count) or 1.0
    # A little blur lets a beat sit on a rise that is 10 ms wide.
    gain = [(onset[max(0, i - 1)] + 2 * onset[i] + onset[min(count - 1, i + 1)]) / 4 / spread for i in range(count)]
    score, before = gain[:], [-1] * count
    costs = {}
    for i in range(count):
        beat = lengths[min(len(lengths) - 1, i // RATE)][0]
        if beat not in costs:
            costs[beat] = [(d, 90 * math.log(d / beat) ** 2) for d in range(int(.75 * beat), int(1.33 * beat) + 1)]
        top, link = 0.0, -1
        for d, cost in costs[beat]:
            if d > i:
                break
            value = score[i - d] - cost
            if value > top:
                top, link = value, i - d
        score[i] += top
        before[i] = link
    tail = int(lengths[-1][0] * 1.2)
    i = max(range(max(0, count - tail), count), key=score.__getitem__)
    beats = []
    while i >= 0:
        beats.append(i)
        i = before[i]
    return beats[::-1]


def anchor(onset, step, reach=7):
    """(exact time, strength) of the onset at a beat, or the beat itself where nothing sounds."""
    lo, hi = max(1, step - reach), min(len(onset) - 1, step + reach + 1)
    if lo >= hi:
        return step / RATE, 0.0
    k = max(range(lo, hi), key=lambda j: onset[j] - .01 * abs(j - step))
    a, b, c = onset[k - 1], onset[k], onset[min(len(onset) - 1, k + 1)]
    curve = a - 2 * b + c
    return (k + (.5 * (a - c) / curve if curve < 0 else 0)) / RATE, b


def line(points):
    n = len(points)
    mk, mt = sum(k for k, _ in points) / n, sum(t for _, t in points) / n
    size = sum((k - mk) ** 2 for k, _ in points)
    slope = sum((k - mk) * (t - mt) for k, t in points) / size if size else 0
    return mt - slope * mk, slope


def fit(points, within=.02):
    """Line through (beat number, time), without the outliers; None when it does not describe the beats."""
    if len(points) < 6:
        return None
    first, slope = line(points)
    for limit in (.06, .03, .02):
        kept = [(k, t) for k, t in points if abs(t - first - slope * k) <= limit]
        if len(kept) < max(6, .6 * len(points)):
            return None
        first, slope = line(kept)
    off = sorted(abs(t - first - slope * k) for k, t in points)
    return (first, slope) if off[int(.8 * (len(off) - 1))] <= within else None


def steady_parts(points, total):
    """[(first beat, last beat, line)] covering the song when a few steady tempos explain it, else None."""
    whole = fit(points)
    if whole:
        return [(0, total - 1, whole)]
    parts, start = [], 0
    while start < len(points):
        good, size = None, 12
        while start + size <= len(points):
            found = fit(points[start:start + size], .008)
            if not found:
                break
            good, size = (size, found), size + 4
        if not good:
            if len(points) - start < 12 and parts:
                break
            return None
        size, found = good
        # The next tempo starts at the first beat that leaves this line for good.
        while start + size < len(points) and abs(points[start + size][1] - found[0] - found[1] * points[start + size][0]) <= .025:
            size += 1
        size = max(8, next((n for n in range(size, 8, -1) if abs(points[start + n - 1][1] - found[0] - found[1] * points[start + n - 1][0]) <= .025), size))
        found = fit(points[start:start + size]) or found
        parts.append([start, start + size, found])
        start += size
    # Programmed tempos hold for a while; many short pieces are a player who breathes, not steps.
    if len(parts) < 2 or any(b - a < 12 for a, b, _ in parts) or len(points) < 28 * len(parts):
        return None
    result = []
    for n, (a, b, found) in enumerate(parts):
        first = 0 if n == 0 else result[-1][1] + 1
        last = total - 1 if n == len(parts) - 1 else points[b - 1][0]
        result.append((first, last, found))
    return result


def note_changes(path, beats, seconds):
    """How much the chord differs from the one a beat earlier (0-1), and the chord itself, for every beat."""
    sound = _floats(path, f"aformat=sample_fmts=fltp:channel_layouts=mono,aresample={NOTE_RATE}", seconds)
    turns = [2 * math.cos(2 * math.pi * f / NOTE_RATE) for f in NOTES]
    chords = []
    for a, b in zip(beats, [*beats[1:], beats[-1] + (beats[-1] - beats[-2] if len(beats) > 1 else .5)]):
        i, j = max(0, int((a + .04) * NOTE_RATE)), int(b * NOTE_RATE)
        part = sound[i:min(j, i + NOTE_RATE)]
        tones = [0.0] * 12
        if len(part) > 100:
            size = len(part)
            part = [v * math.sin(math.pi * n / size) for n, v in enumerate(part)]
            for note, turn in enumerate(turns):
                s1 = s2 = 0.0
                for v in part:
                    s1, s2 = v + turn * s1 - s2, s1
                tones[note % 12] += math.sqrt(max(0.0, s1 * s1 + s2 * s2 - turn * s1 * s2))
        size = math.sqrt(sum(v * v for v in tones))
        chords.append([v / size for v in tones] if size > 1e-6 else None)
    changes = [0.0]
    for before, now in zip(chords, chords[1:]):
        changes.append(1 - sum(map(float.__mul__, before, now)) if before and now else 0.0)
    return changes, chords


def scaled(values):
    """Against the usual size: 0 for the middle value, about 1 for a clear accent, at most 3."""
    ordered = sorted(values)
    middle, high = ordered[len(ordered) // 2], ordered[int(.9 * (len(ordered) - 1))]
    return [max(-1.0, min(3.0, (v - middle) / (high - middle))) if high - middle > 1e-6 else 0.0 for v in values]


def find_bars(accents, meters):
    """(beats per bar, number of the first downbeat, confidence 0-1): the reading whose bar lines carry the accents."""
    readings = []
    for meter in meters:
        for shift in range(meter):
            on = [v for k, v in enumerate(accents) if k % meter == shift]
            off = [v for k, v in enumerate(accents) if k % meter != shift]
            if len(on) < 3:
                continue
            gap = sum(on) / len(on) - sum(off) / len(off)
            spread = math.sqrt(sum((v - sum(on) / len(on)) ** 2 for v in on) / len(on) / len(on)
                               + sum((v - sum(off) / len(off)) ** 2 for v in off) / len(off) / len(off))
            readings.append((gap, spread, meter, shift))
    if not readings:
        return meters[-1], 0, 0.0
    readings.sort(reverse=True)
    gap, spread, meter, shift = readings[0]
    second = next((r[0] for r in readings[1:]), 0.0)
    clear = (gap - max(0.0, second)) / (gap + .25) if gap > 0 else 0.0
    proof = min(1.0, max(0.0, gap / (3 * spread))) if spread else float(gap > 0)
    return meter, shift, max(0.0, min(1.0, 2 * clear * proof))


def mean(values):
    return sum(values) / len(values) if values else 0.0


def find_sections(bars, chords, per_bar):
    """Section starts (bar indexes) where four bars differ from the four before them; four-bar phrases are preferred."""
    n = len(bars)
    if n < 8:
        return [0]
    rows = []
    for i, bar in enumerate(bars):
        part = [c for c in chords[bar["beat"]:bar["beat"] + per_bar] if c]
        tone = [mean([c[k] for c in part]) for k in range(12)] if part else [0.0] * 12
        rows.append([*(max(-40.0, bar[k]) / 6 for k in ("low_db", "mid_db", "high_db")), *(1.5 * v for v in tone)])

    def apart(i):
        before, w = min(4, i), min(4, n - i)
        if before < 2:
            return 0.0
        a = [mean([r[k] for r in rows[i - before:i]]) for k in range(len(rows[0]))]
        b = [mean([r[k] for r in rows[i:i + w]]) for k in range(len(rows[0]))]
        inner = mean([math.dist(r, a) for r in rows[i - before:i]] + [math.dist(r, b) for r in rows[i:i + w]])
        return math.dist(a, b) - .6 * inner

    values = [apart(i) for i in range(n)]
    starts = [0]
    order = sorted(range(2, n), key=lambda i: -values[i] * (1.15 if (i - 0) % 4 == 0 else 1.0))
    for i in order:
        # A closing hit or one last quiet bar is a part of its own only when it differs plainly.
        if values[i] >= (.5 if n - i > 1 else 1.0) and values[i] >= max(values[max(0, i - 2):i + 3]) * .87 and all(abs(i - s) >= 4 for s in starts):
            starts.append(i)
    return sorted(starts)


def name_sections(bars, chords, starts, per_bar):
    loud = sorted(b["level_db"] for b in bars)
    top, bottom = loud[int(.9 * (len(loud) - 1))], loud[int(.1 * (len(loud) - 1))]
    result, kinds = [], []
    for n, a in enumerate(starts):
        b = starts[n + 1] if n + 1 < len(starts) else len(bars)
        part = bars[a:b]
        level = mean([x["level_db"] for x in part])
        part_chords = [c for x in part for c in chords[x["beat"]:x["beat"] + per_bar] if c]
        row = [*(mean([max(-40.0, x[k]) for x in part]) / 4 for k in ("low_db", "mid_db", "high_db")),
               *(2 * mean([c[k] for c in part_chords]) for k in range(12))]
        same = next((letter for letter, other in kinds if math.dist(row, other) < .8), None)
        if result and same == result[-1]["letter"] and abs(level - result[-1]["level_db"]) < 2.5:
            result[-1].update(end=part[-1]["end"], bars=[result[-1]["bars"][0], part[-1]["bar"]])
            continue
        if same is None:
            same = chr(65 + len({k for k, _ in kinds}) % 26)
        kinds.append((same, row))
        share = (level - bottom) / (top - bottom) if top - bottom > 2 else .5
        before = result[-1]["level_db"] if result else None
        climb = mean([x["level_db"] for x in part[-2:]]) - mean([x["level_db"] for x in part[:2]])
        result.append({"start": part[0]["start"], "end": part[-1]["end"], "bars": [part[0]["bar"], part[-1]["bar"]], "letter": same,
                       "energy": "high" if share > .67 else "low" if share < .33 else "middle", "level_db": round(level, 1),
                       "enters": "start" if before is None else "lift" if level - before > 2.5 else "drop_out" if level - before < -2.5 else "even",
                       "builds": climb > 3})
    return result


def music_map(path, bpm=None, beats_per_bar=None, downbeat=None, max_seconds=900):
    """The map as a dictionary. `bpm`, `beats_per_bar` and `downbeat` (seconds) replace detection when somebody knows them."""
    if bpm is not None and not 20 <= float(bpm) <= 300:
        raise MusicMapError("The tempo must be between 20 and 300 BPM")
    energy = envelopes(path, max_seconds)
    seconds = len(energy[0]) / RATE
    result = {"schema": SCHEMA, "analyzed_seconds": round(seconds, 3), "pulse": "none", "tempo": {"kind": "none", "segments": []}, "meter": None,
              "beats": [], "strength": [], "bars": [], "sections": [], "carried": [], "warnings": [],
              "limitations": ["Half or double tempo is a matter of reading: check that the count feels right.",
                              "Section letters mark similar-sounding parts; the lyrics or a person say which one is the chorus."]}
    onset_bands = [rises(e) for e in energy]
    onset = blend(onset_bands)
    nothing = "no_pulse: no steady beat was found; cut to the phrases by ear, or give the tempo."
    if seconds < 4 or max(onset, default=0) == 0:
        result["warnings"].append(nothing)
        return result
    low, high = (float(bpm) * .97, float(bpm) * 1.03) if bpm else (55, 200)
    lengths, candidates = tempo_path(onset, low, high)
    steady = None if bpm else one_tempo(onset, candidates)
    if bpm:
        lengths = [(60 * RATE / float(bpm), s) for _, s in lengths]
        steps = chain_beats(onset, lengths)
    elif steady:
        heard = [i for i, v in enumerate(onset) if v > .12] or [0]
        if steady[2]:
            result["warnings"].append("The same hits also carry a count of " + " or ".join(f"{b:g}" for b in steady[2]) + " BPM: listen, and pass --bpm if that one feels right.")
        steady = settle(onset, steady[0], steady[1], int(seconds / steady[0]) + 1)
        start, stop = math.ceil((heard[0] / RATE - .05 - steady[1]) / steady[0]), int((heard[-1] / RATE + .05 - steady[1]) / steady[0])
        steps = [round((steady[1] + k * steady[0]) * RATE) for k in range(start, stop + 1)]
        steady = (steady[1] + start * steady[0], steady[0])
    else:
        steps = chain_beats(onset, lengths)
    if len(steps) < 8:
        result["warnings"].append(nothing)
        return result
    found = [anchor(onset, s) for s in steps]
    usual = sorted(s for _, s in found)[len(found) // 2]
    sounding = [s >= .3 * usual and s > .12 for _, s in found]
    # How far the beats stand above everything between them, 0-1.
    clarity = max(0.0, min(1.0, 1 - mean([onset[min(len(onset) - 1, (a + b) // 2 + d)] for a, b in zip(steps, steps[1:]) for d in (-3, 0, 3)]) / (mean([s for _, s in found]) or 1)))
    periodic = sorted(s for _, s in lengths)[len(lengths) // 2]
    if not bpm and not steady and (periodic < .08 or clarity < .25 or usual < .12):
        result["warnings"].append(nothing)
        return result
    points = [(k, t) for k, ((t, _), ok) in enumerate(zip(found, sounding)) if ok]
    if bpm:
        beat = 60 / float(bpm)
        offs = sorted(t - k * beat for k, t in points) or [found[0][0]]
        parts = [(0, len(found) - 1, (offs[len(offs) // 2], beat))]
    else:
        parts = [(0, len(found) - 1, steady)] if steady else steady_parts(points, len(found))
    if parts:
        times = [None] * len(found)
        segments = []
        for a, b, (first, beat) in parts:
            for k in range(a, b + 1):
                times[k] = first + beat * k
            segments.append({"start": round(times[a], 4), "end": round(times[b] + beat, 4), "bpm": round(60 / beat, 3), "first_beat": round(times[a], 4), "period": round(beat, 6)})
        if times[0] - parts[0][2][1] >= -.01:                       # beats before the first sound that the grid still reaches
            missing = int((times[0] + .01) // parts[0][2][1])
            lead = [times[0] - parts[0][2][1] * k for k in range(missing, 0, -1)]
            lead = [t for t in lead if sum(e[min(len(e) - 1, max(0, int(t * RATE)) + 4)] for e in energy) > 1e-7]
            times, sounding, found = lead + times, [False] * len(lead) + sounding, [(t, 0.0) for t in lead] + found
            if lead:
                segments[0].update(start=round(lead[0], 4), first_beat=round(lead[0], 4))
        kind = "supplied" if bpm else "steady" if len(segments) == 1 else "steps"
        result["tempo"] = {"kind": kind, "bpm": segments[0]["bpm"] if len(segments) == 1 else None, "segments": segments}
        if len(segments) == 1:
            result["tempo"]["grid"] = {"first_beat": segments[0]["first_beat"], "period": segments[0]["period"]}
    else:
        times = follow(found, sounding)
        local = [60 / max(.05, b - a) for a, b in zip(times, times[1:])]
        smooth = [mean(local[max(0, i - 4):i + 5]) for i in range(len(local))]
        result["tempo"] = {"kind": "varying", "bpm": None, "range_bpm": [round(min(smooth), 1), round(max(smooth), 1)],
                           "segments": [{"start": round(times[i], 4), "end": round(times[min(len(times) - 1, i + 16)], 4), "bpm": round(60 * (min(len(times) - 1, i + 16) - i) / (times[min(len(times) - 1, i + 16)] - times[i]), 2)}
                                        for i in range(0, len(times) - 1, 16)]}
        result["warnings"].append(f"tempo_varies: the tempo moves between {result['tempo']['range_bpm'][0]} and {result['tempo']['range_bpm'][1]} BPM; "
                                  "use the listed beat times, never one BPM for the whole song.")
    if result["tempo"]["kind"] == "steps":
        result["warnings"].append("tempo_changes: " + ", then ".join(f"{s['bpm']} BPM from {s['start']:.2f} s" for s in result["tempo"]["segments"]) + ".")
    # Following a tempo that also wanders needs stronger proof than one grid that the whole song agrees on.
    proof = .3 if result["tempo"]["kind"] == "varying" else .1
    result["pulse"] = "clear" if clarity >= .5 and mean([float(v) for v in sounding]) >= .6 and periodic >= proof else "weak"
    if result["pulse"] == "weak":
        result["warnings"].append("weak_pulse: the beats are faint or uneven; check the click file against the song before cutting to them.")
    result["clarity"], result["periodicity"] = round(clarity, 2), round(periodic, 2)
    result["beats"] = [round(max(0.0, t), 4) for t in times]
    result["strength"] = [round(s, 3) for _, s in found]
    result["attacks"] = [round(t, 4) if ok else None for (t, _), ok in zip(found, sounding)]
    add_carried(result, sounding)
    add_bars(result, path, energy, onset_bands, beats_per_bar, downbeat, max_seconds)
    return result


def follow(found, sounding):
    """Played, not programmed: every beat where it sounds, slightly smoothed; silent beats are spread between them."""
    times = [t for t, _ in found]
    known = [k for k, ok in enumerate(sounding) if ok]
    for a, b in zip(known, known[1:]):
        for k in range(a + 1, b):
            times[k] = times[a] + (times[b] - times[a]) * (k - a) / (b - a)
    smooth = times[:]
    for k in range(2, len(times) - 2):
        guess = line([(j, times[j]) for j in range(k - 2, k + 3)])
        smooth[k] = .5 * times[k] + .5 * (guess[0] + guess[1] * k)
    return smooth


def add_carried(result, sounding):
    """Stretches where the beat is only counted on, because almost nothing marks it."""
    beats, i, n = result["beats"], 0, len(sounding)
    quiet = [mean([float(v) for v in sounding[max(0, k - 3):k + 5]]) <= .4 for k in range(n)]
    while i < n:
        if quiet[i]:
            j = i
            while j < n and quiet[j]:
                j += 1
            if j - i >= 6:
                result["carried"].append({"start": beats[i], "end": beats[min(n - 1, j)]})
            i = j
        i += 1


def add_bars(result, path, energy, onset_bands, beats_per_bar, downbeat, max_seconds):
    beats = result["beats"]
    ends = [*beats[1:], min(result["analyzed_seconds"], beats[-1] + beats[-1] - beats[-2])]

    def level(curve, a, b):
        i, j = int(a * RATE), max(int(a * RATE) + 1, int(b * RATE))
        return 10 * math.log10(1e-10 + mean(curve[i:j] or [0.0]))
    changes, chords = note_changes(path, beats, max_seconds)
    total = [sum(v) for v in zip(*energy)]
    levels = [level(total, a, b) for a, b in zip(beats, ends)]
    floor = max(levels) - 40
    jump = [0.0] + [min(12.0, abs(max(floor, b) - max(floor, a))) for a, b in zip(levels, levels[1:])]
    kick = [max(onset_bands[0][max(0, int(t * RATE) - 6):int(t * RATE) + 7] or [0.0]) for t in beats]
    accents = [.8 * a + 1.2 * b + .4 * c for a, b, c in zip(scaled(kick), scaled(changes), scaled(jump))]
    meter, shift, sure = find_bars(accents, [beats_per_bar] if beats_per_bar else [3, 4])
    source = "detected"
    if downbeat is not None:
        shift, sure, source = min(range(len(beats)), key=lambda k: abs(beats[k] - downbeat)) % meter, 1.0, "supplied"
    word = "clear" if sure >= .5 else "likely" if sure >= .25 else "uncertain"
    result["meter"] = {"beats_per_bar": meter, "first_downbeat": beats[shift] if shift < len(beats) else None, "confidence": word, "score": round(sure, 2), "source": source}
    if word == "uncertain":
        result["warnings"].append("downbeat_uncertain: nothing marks where the bar starts, and the count may even sit on the off-beat; find beat one by ear and pass it with --downbeat.")
    peak = max(total)
    for k in range(shift, len(beats), meter):                     # the last one may be cut short by the end of the song
        a, b = beats[k], ends[min(len(beats), k + meter) - 1]
        result["bars"].append({"bar": len(result["bars"]) + 1, "beat": k, "start": a, "end": round(b, 4), "level_db": round(level(total, a, b) - 10 * math.log10(peak + 1e-10), 1),
                               **{name: round(level(e, a, b) - 10 * math.log10(peak + 1e-10), 1) for name, e in zip(("low_db", "mid_db", "high_db"), energy)}})
    if result["bars"]:
        result["sections"] = name_sections(result["bars"], chords, find_sections(result["bars"], chords, meter), meter)


def report(m):
    """The map in the few lines a person needs before cutting."""
    tempo = m["tempo"]
    lines = [f"pulse {m['pulse']}; tempo {tempo['kind']}" + (f" {tempo['bpm']} BPM" if tempo.get("bpm") else ": " + ", ".join(f"{s['bpm']} from {s['start']:.2f}s" for s in tempo["segments"][:8]))]
    if m["meter"]:
        lines.append(f"{m['meter']['beats_per_bar']} beats a bar, first bar at {m['meter']['first_downbeat']:.3f} s, downbeat {m['meter']['confidence']}")
    lines += [f"{s['letter']}  {s['start']:7.2f}-{s['end']:7.2f} s  bars {s['bars'][0]}-{s['bars'][1]}  energy {s['energy']}, {s['enters']}" + (", builds" if s["builds"] else "") for s in m["sections"]]
    lines += [f"beat only counted, not heard: {c['start']:.2f}-{c['end']:.2f} s" for c in m["carried"]]
    return "\n".join(lines + m["warnings"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("track")
    parser.add_argument("--bpm", type=float, help="the tempo, when the artist or the project file gives it")
    parser.add_argument("--beats-per-bar", type=int, choices=range(2, 13), metavar="2-12")
    parser.add_argument("--downbeat", type=float, help="seconds of any beat one you can hear")
    parser.add_argument("--json", help="write the whole map here")
    args = parser.parse_args()
    try:
        found = music_map(args.track, args.bpm, args.beats_per_bar, args.downbeat)
    except MusicMapError as error:
        sys.exit(f"music_map: {error}")
    print(report(found))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(found, f, indent=1)


if __name__ == "__main__":
    main()
