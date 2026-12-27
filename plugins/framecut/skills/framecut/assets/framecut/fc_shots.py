"""Shot list, shot cards, contact sheets and noise-aware pauses: what a person needs in order to look at footage.

One decoding pass writes every frame at 64x36 with its real timestamp; Pillow measures those small frames. A change is
accepted from several signals together, never from one fixed threshold:
  cut       the difference to the previous frame stands out from the frames around it, and the picture before it does
            not come back a moment later (after a photo flash it does)
  dissolve  the frames between two different pictures are a mix of both; frames of a pan or a passing object are not
  fade      the picture goes gradually to black or white, and a picture returns
  effect    several changes within a few frames: a glitch, punch-in or similar designed transition
Everything here is measured. What a shot shows, and whether it is good, is for whoever looks at the sheet.
"""
from __future__ import annotations

import math
import os
import re
import shutil
from array import array
from bisect import bisect_left
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from fc_core import FrameCutError, file_hash, require

W, H = 64, 36
FRAME = W * H * 3
CLOCK = 90000
MAX_CELLS = 240          # contact-sheet pictures per analysis; a longer film gets fewer pictures per shot
SHEET = 1540             # longest side in pixels: a vision model reads it without scaling it down


def available():
    try:
        import PIL  # noqa: F401
    except ImportError:
        return False
    return True


def picture_input(source, probe):
    """Keep the same error concealment on the sheet, in face checks and in the edit."""
    options = []
    if Path(source).suffix.lower() == ".avi" and any(s["index"] == probe.get("video_index") and s.get("codec_name") == "mpeg4"
                                                    for s in probe.get("streams", [])):
        # Parallel MPEG-4 recovery can produce a different face on each read. Prefer the previous
        # picture for lost blocks. This still cannot recover a gesture, so keep reporting the damage.
        options = ["-threads:v", "1", "-ec:v", "guess_mvs+deblock+favor_inter"]
    return [*options, "-i", str(source)]


class Frames:
    """Small frames on disk with their timestamps; only the ones being compared are in memory."""

    def __init__(self, source, stream, seconds, fps, folder, run, probe=None):
        self.raw, clock = Path(folder) / ".frames.raw", Path(folder) / ".frames.txt"
        need = int(seconds * fps * FRAME * 1.1)
        require(shutil.disk_usage(folder).free > need, f"Shot analysis needs {need // 2**20} MB of temporary disk space; "
                "free some or analyze a shorter stretch with --max-seconds", "resource_limit")
        # -t belongs to one output. Limit both or the timestamp file will decode
        # the entire recording even for a short look at the start.
        encode = ["-t", str(seconds), "-fps_mode", "passthrough", "-enc_time_base", f"1:{CLOCK}"]
        try:
            _, errors = run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-threads", "2", *picture_input(source, probe or {}),
                             "-filter_complex", f"[0:{stream}]setpts=PTS-STARTPTS,scale={W}:{H}:flags=area,format=rgb24,split[a][b]",
                             "-map", "[a]", *encode, "-f", "rawvideo", str(self.raw),
                             "-map", "[b]", *encode, "-f", "framecrc", str(clock)], max(60, int(seconds * 3)))
            self.errors = bool(errors.strip())
            with clock.open() as rows:
                self.times = [int(line.split(",", 3)[2]) / CLOCK for line in rows if line.strip() and not line.startswith("#")]
            del self.times[self.raw.stat().st_size // FRAME:]
        finally:
            clock.unlink(missing_ok=True)
        self.file = self.raw.open("rb")
        self.get, self.grey, self.even = (lru_cache(400)(f) for f in (self._get, self._grey, self._even))

    def __len__(self):
        return len(self.times)

    def close(self):
        self.file.close()
        self.raw.unlink(missing_ok=True)

    def _get(self, i):
        from PIL import Image
        self.file.seek(i * FRAME)
        return Image.frombytes("RGB", (W, H), self.file.read(FRAME))

    def _grey(self, i):
        return self.get(i).convert("L")

    def tone(self, i):
        """(mean, contrast) of the luma, 0-255."""
        from PIL import ImageStat
        stat = ImageStat.Stat(self.grey(i))
        return stat.mean[0], stat.stddev[0]

    def _even(self, i):
        """Luma with its level and contrast normalized, so a light change alone does not look like another picture."""
        mean, contrast = self.tone(i)
        gain = 40 / max(contrast, 3)
        return self.grey(i).point([max(0, min(255, round(128 + (v - mean) * gain))) for v in range(256)])

    def difference(self, i, j):
        return mean_difference(self.get(i), self.get(j))

    def relit(self, i, j):
        """How much differs once level and contrast are equal, without moving the picture: 0 same, about 1 unrelated."""
        return mean_difference(self.even(i), self.even(j)) / 45

    def unlike(self, i, j):
        """The same after the best shift of the picture, so a moved camera still counts as the same place."""
        a, b, best = self.even(i), self.even(j), (9.0, 0, 0)

        def at(dx, dy):
            box = (max(0, dx), max(0, dy), min(W, W + dx), min(H, H + dy))
            return mean_difference(a.crop(box), b.crop((box[0] - dx, box[1] - dy, box[2] - dx, box[3] - dy))) / 45, dx, dy

        for dx in range(-24, 25, 2):
            for dy in range(-9, 10, 3):
                best = min(best, at(dx, dy))
        _, x, y = best
        return min(at(max(-24, min(24, x + dx)), max(-9, min(9, y + dy))) for dx in (-1, 0, 1) for dy in (-1, 0, 1))[0]


def mean_difference(a, b):
    from PIL import ImageChops, ImageStat
    values = ImageStat.Stat(ImageChops.difference(a, b)).mean
    return sum(values) / len(values)


def find_cuts(frames, steps):
    """(cut frame numbers, light flashes as frame ranges). `steps[i]` is the difference between frames i-1 and i."""
    cuts, flashes, until = [], [], 0
    for i in range(1, len(frames)):
        if i < until or steps[i] < 1.5:
            continue
        low = max(1, min(i - 6, len(frames) - 13))      # twelve neighbours, also next to the film's first and last frame
        near = sorted(steps[low:i] + steps[i + 1:low + 13])
        # The third largest neighbour keeps animation drawn on twos or threes (still, still, step) from looking like cuts.
        level = max(near[len(near) // 2], .6 * near[-3] if len(near) > 2 else 0) if near else 0
        stands_out = steps[i] / (level + .5)
        if stands_out < 1.5:
            continue
        other = frames.unlike(i - 1, i)
        blank = frames.tone(i)[1] < 12
        if stands_out >= 3 and (blank or other < .4):
            back = next((j for j in range(i + 1, min(len(frames), i + 7))
                         if frames.difference(i - 1, j) < .4 * steps[i] and frames.unlike(i - 1, j) < .3), None)
            if back is not None:
                flashes.append((i, back))
                until = back + 1
                continue
        if (stands_out >= 3 and other >= .4) or (other >= .75 and steps[i] >= 12):
            pass
        elif stands_out >= 7 and steps[i] >= 3 and frames.relit(i - 1, i) >= .15:
            pass                        # one framing with a jump in it
        else:
            continue
        if cuts and i - cuts[-1] <= 3 and all(frames.tone(k)[1] < 12 for k in range(cuts[-1], i)):
            continue                    # a flash laid over the cut: one change, not two
        cuts.append(i)
    return cuts, flashes


def find_fades(frames, tones, fps):
    """[(first, last)] frame ranges in which a picture goes to black or white and a picture returns."""
    def blank(i):
        mean, contrast = tones[i]
        return contrast < 1.3 and (mean < 22 or mean > 232)

    fades, i, reach = [], 0, int(3 * fps)
    while i < len(frames):
        if not blank(i):
            i += 1
            continue
        first = i
        while i < len(frames) and blank(i):
            i += 1
        if first == 0 or i == len(frames):
            continue                    # the film's own opening or closing fade is no change between two shots
        a, b = first - 1, i
        while a > 0 and first - a < reach and tones[a - 1][1] > tones[a][1] * 1.015:
            a -= 1
        while b + 1 < len(frames) and b - i < reach and tones[b + 1][1] > tones[b][1] * 1.015:
            b += 1
        if first - a >= 3 or b - i >= 3:
            fades.append((a, b))
    return fades


def mix_share(frames, a, b):
    """A function giving how much of frame b (0-1) is in frame i, by least squares between frames a and b."""
    first, last = frames.grey(a).tobytes(), frames.grey(b).tobytes()
    step = [y - x for x, y in zip(first, last)]
    size = sum(v * v for v in step) or 1
    return lambda i: sum((v - x) * s for v, x, s in zip(frames.grey(i).tobytes(), first, step)) / size


def find_dissolves(frames, steps, low, high, fps):
    """[(first, last)] frame ranges inside low..high (exclusive) where one picture turns gradually into another."""
    from PIL import Image
    found = []
    for seconds in (.32, .64, 1, 1.6, 2.4):
        half = max(3, round(seconds * fps / 2))
        for middle in range(low + half, high - half, max(1, half // 3)):
            a, b = middle - half, middle + half
            apart = frames.difference(a, b)
            if apart < 3:
                continue
            # A mix goes straight from one picture to the other; a camera move takes a far longer way to the same end.
            usual = min(median(steps[max(low + 1, a - half):a + 1]), median(steps[b:min(high, b + half)]))
            if sum(max(0, s - usual) for s in steps[a + 1:b + 1]) > 1.6 * apart:
                continue
            # Every frame on the way has to be such a mix, not only the middle one: a fast pan can pass one check by luck.
            rest = max(min(mean_difference(frames.get(i), Image.blend(frames.get(a), frames.get(b), s)) for s in (0, .15, .3, .5, .7, .85, 1))
                       for i in (middle - half // 2, middle, middle + half // 2)) / apart
            if rest < .3 and frames.unlike(a, b) >= .4:
                found.append((apart * (1 - rest), a, b, middle))
    result = []
    for _, a, b, middle in sorted(found, reverse=True):
        if any(a < y and b > x for x, y in result):
            continue
        share = mix_share(frames, a, b)
        shares = {i: share(i) for i in range(a, b + 1)}
        centre = min(shares, key=lambda i: abs(shares[i] - .5))
        first = next((i for i in range(centre, a - 1, -1) if shares[i] <= .06), a)
        last = next((i for i in range(centre, b + 1) if shares[i] >= .94), b)
        # A real mix climbs steadily. A cut inside a moving shot jumps, and find_cuts already judged it.
        if last - first >= 4 and max(shares[i + 1] - shares[i] for i in range(first, last)) < .5:
            result.append((first, last))
    return sorted(result)


def join_changes(changes):
    """Changes at most three frames apart are one effect transition (glitch, punch-in), not shots of one or two frames."""
    result = []
    for kind, a, b in changes:
        if result and a - result[-1][2] <= (3 if "dissolve" in (kind, result[-1][0]) else 2):
            result[-1] = ("effect", result[-1][1], max(b, result[-1][2]))
        else:
            result.append((kind, a, b))
    return result


def camera_steps(frames):
    """Picture shift between neighbouring frames, (x, y) as shares of the frame, from its column and row profiles."""
    from PIL import Image

    def profiles(i):
        grey = frames.grey(i).convert("F")
        return [array("f", grey.resize(size, Image.Resampling.BOX).tobytes()) for size in ((W, 1), (1, H))]

    def shift(p, q, reach):
        n, cost = len(p), {}
        for s in range(-reach, reach + 1):
            pairs = range(max(0, s), min(n, n + s))
            cost[s] = sum(abs(p[k] - q[k - s]) for k in pairs) / len(pairs)
        best = min(cost, key=lambda s: (cost[s], abs(s)))
        if abs(best) == reach:
            return float(best)
        left, right = cost[best - 1] - cost[best], cost[best + 1] - cost[best]
        return best + (.5 * (left - right) / max(left, right) if max(left, right) > 0 else 0)

    result, before = [(0.0, 0.0)], profiles(0)
    for i in range(1, len(frames)):
        now = profiles(i)
        result.append((shift(before[0], now[0], 8) / W, shift(before[1], now[1], 5) / H))
        before = now
    return result


def frame_rate(probe):
    for key in ("fps", "nominal_fps"):
        top, _, bottom = str(probe.get(key, "")).partition("/")
        if top.isdigit() and int(top) and (bottom or "1").isdigit() and int(bottom or 1):
            return min(240.0, int(top) / int(bottom or 1))
    return 25.0


def picture_errors(source, probe, seconds, run):
    """Only after a decode error. A predicted picture can carry damage until the next keyframe."""
    unknown = [{"start": 0, "end": seconds, "until": "unlocated"}]
    try:
        listing, _ = run(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-threads", "1",
                          "-select_streams", str(probe["video_index"]), "-read_intervals", f"%+{seconds}",
                          "-show_frames", "-show_log", "16", "-show_entries", "frame=key_frame,best_effort_timestamp:log=level",
                          "-of", "compact", str(source)], max(60, int(seconds * 3)))
    except FrameCutError as exc:
        if exc.code not in ("render_failed", "resource_limit"):
            raise
        return unknown
    windows, opened = [], None
    tick = Fraction(probe["time_base"])
    for line in re.finditer(r"^frame\|.*", listing, re.M):
        row = line.group()
        stamp = re.search(r"\|best_effort_timestamp=(-?\d+)", row)
        if not stamp:
            return unknown
        at = round(float((int(stamp[1]) - probe["start_pts"]) * tick), 6)
        if "|log|level=" in row:
            if opened is None and at < seconds:
                opened = max(0, at)
        elif opened is not None and "|key_frame=1|" in row and opened < at <= seconds:
            windows.append({"start": opened, "end": at, "until": "keyframe"})
            opened = None
    if opened is not None:
        windows.append({"start": opened, "end": seconds, "until": "analysis_end"})
    return windows or unknown


def shot_list(source, probe, seconds, folder, run):
    """Changes, flashes and shots with their measured cards. Times are seconds from the first picture."""
    fps = frame_rate(probe)
    frames = Frames(source, probe["video_index"], seconds, fps, folder, run, probe)
    try:
        count = len(frames)
        require(count > 0, "No picture could be decoded", "invalid_media")
        steps = [0.0] + [frames.difference(i - 1, i) for i in range(1, count)]
        tones = [frames.tone(i) for i in range(count)]
        fades = find_fades(frames, tones, fps)
        cuts, flashes = find_cuts(frames, steps)
        cuts = [c for c in cuts if not any(a <= c <= b + 1 for a, b in fades)]
        changes = [("cut", c, c) for c in cuts] + [("fade", a, b) for a, b in fades]
        edges = [0, *sorted(x for _, a, b in changes for x in (a, b)), count]
        for low, high in zip(edges, edges[1:]):
            if any(k == "fade" and (a, b) == (low, high) for k, a, b in changes):
                continue
            changes += [("dissolve", a, b) for a, b in find_dissolves(frames, steps, low, high, fps)]
        changes = join_changes(sorted(changes, key=lambda c: (c[1], c[2])))
        moves = camera_steps(frames)
        times = frames.times
        length = max(times[-1] + 1 / fps, times[-1])
        shots, start = [], 0
        for kind, a, b in [*changes, ("end", count, count)]:
            stop = a if kind in ("cut", "end") else a + 1
            if stop > start:
                shots.append(card(len(shots) + 1, start, stop, times, length, steps, tones, moves))
            start = b
        return {"changes": [{"kind": k, "start": round(times[a], 3), "end": round(times[b], 3)} for k, a, b in changes],
                "flashes": [round(times[a], 3) for a, _ in flashes], "shots": shots,
                "picture_errors": picture_errors(source, probe, seconds, run) if frames.errors else []}, times
    finally:
        frames.close()


def median(values):
    values = sorted(values)
    return values[len(values) // 2] if values else 0.0


def card(number, a, b, times, length, steps, tones, moves):
    start, end = times[a], times[b] if b < len(times) else length
    inside = moves[a + 1:b]
    jitter = [math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(inside, inside[1:])]
    seconds = max(end - start, 1e-3)
    return {"shot": number, "start": round(start, 3), "end": round(end, 3), "seconds": round(end - start, 3), "frames": b - a,
            "brightness": round(sum(t[0] for t in tones[a:b]) / (b - a) / 2.55, 1), "contrast": round(sum(t[1] for t in tones[a:b]) / (b - a) / 2.55, 1),
            "motion": round(sum(steps[a + 1:b]) / max(1, b - a - 1) / 2.55, 2),
            "pan": [round(-100 * sum(m[k] for m in inside) / seconds, 1) for k in (0, 1)],
            "shake": round(100 * median(jitter), 2)}


def pictures_per_shot(shots):
    """1 to 6 pictures by length; fewer when the film has many shots."""
    counts = [1 if s["seconds"] < .5 else min(6, 3 + int(s["seconds"] // 8)) if s["seconds"] >= 1.5 else 2 for s in shots]
    while sum(counts) > MAX_CELLS and max(counts) > 1:
        top = max(counts)
        counts = [min(c, top - 1) for c in counts]
    return counts


def stamp(seconds):
    return f"{int(seconds // 60):02d}:{seconds % 60:05.2f}"


def shape(probe):
    """Displayed height over width: pixel aspect and rotation applied, as FFmpeg shows the picture."""
    top, _, bottom = str(probe.get("sar") or "1:1").partition(":")
    pixel = int(top) / int(bottom) if top.isdigit() and bottom.isdigit() and int(top) and int(bottom) else 1
    ratio = probe["height"] / (probe["width"] * pixel)
    return 1 / ratio if round(abs(probe.get("rotation", 0))) % 180 == 90 else ratio


def batch_stills(source, probe, samples, ffmpeg):
    """One decode for a small, nearby set of pictures. Keep separate seeks for long or expensive reads."""
    if not (3 <= len(samples) <= 16 and probe.get("start_pts") == 0 and probe.get("format_start") in ("0", "0.000000")
            and sum(s.get("codec_type") == "video" for s in probe.get("streams", [])) == 1):
        return False
    end = max(float(t) for t, _, _ in samples)
    if end > 30 or end * frame_rate(probe) * probe["width"] * probe["height"] > 20_000_000 * len(samples):
        return False
    graph = [f"[0:{probe['video_index']}]split={len(samples)}" + "".join(f"[p{i}]" for i in range(len(samples)))]
    outputs = []
    for i, (time, filters, path) in enumerate(samples):
        graph.append(f"[p{i}]trim=start={time},trim=end_frame=1,{filters}[o{i}]")
        outputs += ["-map", f"[o{i}]", "-frames:v", "1", str(path)]
    try:
        ffmpeg([*picture_input(source, probe), "-filter_complex", ";".join(graph), *outputs], 60)
        if all(path.is_file() for _, _, path in samples):
            return True
    except FrameCutError as exc:
        if exc.code != "render_failed":
            raise
    # An older FFmpeg or a missing last picture may need individual seeks.
    for _, _, path in samples:
        path.unlink(missing_ok=True)
    return False


def contact_sheets(source, probe, shots, times, folder, ffmpeg, onto=None, batch=True):
    """Labelled sheets of one source; every cell names its shot and source time. Adds `sharpness` to each card."""
    cells, omitted = [], 0
    for shot, wanted in zip(shots, pictures_per_shot(shots)):
        if len(cells) >= MAX_CELLS:
            omitted += 1
            continue
        first = bisect_left(times, shot["start"] - 5e-4)
        for i in sorted({first + min(shot["frames"] - 1, int((k + .5) * shot["frames"] / wanted)) for k in range(wanted)}):
            cells.append({"source": source, "probe": probe, "onto": onto, "shot": shot["shot"], "source_seconds": round(times[i], 3)})
    sheets, detail = draw_sheets(cells, folder, "sheet", ffmpeg, batch)
    for shot in shots:
        if shot["shot"] in detail:
            shot["sharpness"] = round(median(detail[shot["shot"]]), 1)
    return sheets, omitted


def overview(entries, folder, ffmpeg, prefix="overview"):
    """One set of sheets for many clips: `entries` are (asset id, source, probe, shots, onto); `onto` gives the filters for a size. Long shots show two pictures."""
    total = sum(len(shots) for _, _, _, shots, _ in entries)
    cells = [{"source": source, "probe": probe, "onto": onto, "asset": name, "shot": shot["shot"], "source_seconds": round(shot["start"] + share * shot["seconds"], 3)}
             for name, source, probe, shots, onto in entries for shot in shots for share in ((.25, .75) if shot["seconds"] >= 2 and total <= MAX_CELLS / 2 else (.5,))]
    return draw_sheets(cells[:MAX_CELLS], folder, prefix, ffmpeg)[0], max(0, len(cells) - MAX_CELLS)


def found_sheet(project, root, shots, target):
    """The middle picture of the first 24 shots found, on one sheet, in the order found."""
    import tempfile
    from fc_camera import camera_filters
    from fc_core import confined
    from fc_media import ffmpeg
    cells = []
    for shot in shots[:24]:
        asset = project["assets"][shot["asset"]]
        cells.append({"source": confined(root, asset["path"], True), "probe": asset["probe"], "onto": lambda size, asset=asset: camera_filters(root, asset, size),
                      "asset": shot["asset"], "shot": shot["shot"], "source_seconds": round((shot["start"] + shot["end"]) / 2, 3)})
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".framecut-found-", dir=target.parent) as tmp:
        sheets, _ = draw_sheets(cells, Path(tmp), "found", ffmpeg)
        os.replace(Path(tmp) / sheets[0]["file"], target)


def draw_sheets(cells, folder, prefix, ffmpeg, single_source=False):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageStat
    if not cells:
        return [], {}
    tall = median([shape(c["probe"]) for c in cells])
    width = 300 if tall <= 1 else 190
    height, bar, gap = min(SHEET - 40, max(8, round(width * tall))), 22, 6
    columns, rows = (SHEET - gap) // (width + gap), max(1, (SHEET - gap) // (height + bar + gap))
    try:
        font = ImageFont.load_default(15)
    except TypeError:                   # Pillow before 10.1 has only the small bitmap font
        font = ImageFont.load_default()
    sheets, detail = [], {}
    def sample(cell, n):
        own = shape(cell["probe"])
        fit = (width, max(2, round(width * own))) if own <= height / width else (max(2, round(height / own)), height)
        filters = ",".join(cell["onto"](fit)) if cell["onto"] else f"scale={fit[0]}:{fit[1]}"
        return f"{max(0, cell['source_seconds'] - .002):.4f}", filters, Path(folder) / f".cell-{n}.png"

    for page in range(0, len(cells), columns * rows):
        part = cells[page:page + columns * rows]
        used = min(columns, len(part))
        sheet = Image.new("RGB", (gap + used * (width + gap), gap + math.ceil(len(part) / columns) * (height + bar + gap)), (24, 24, 26))
        draw = ImageDraw.Draw(sheet)
        samples = [sample(cell, n) for n, cell in enumerate(part)]
        ready = single_source and batch_stills(part[0]["source"], part[0]["probe"], samples, ffmpeg)
        for n, cell in enumerate(part):
            seek, filters, still = samples[n]
            if not ready:
                ffmpeg(["-ss", seek, *picture_input(cell["source"], cell["probe"]), "-map", f"0:{cell['probe']['video_index']}",
                        "-frames:v", "1", "-vf", filters, str(still)], 60)
            with Image.open(still) as opened:
                picture = opened.convert("RGB")
            fit = picture.size
            still.unlink()
            edges = picture.convert("L").filter(ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), 1, 128))
            detail.setdefault(cell["shot"], []).append(ImageStat.Stat(edges.crop((1, 1, max(2, fit[0] - 1), max(2, fit[1] - 1)))).stddev[0])
            x, y = gap + n % columns * (width + gap), gap + n // columns * (height + bar + gap)
            sheet.paste(picture, (x + (width - fit[0]) // 2, y + bar + (height - fit[1]) // 2))
            label = f"S{cell['shot']:02d}  {stamp(cell['source_seconds'])}"
            if "asset" in cell:
                label = f"{cell['asset'][:14]} {label}"
            draw.text((x + 2, y + 2), label, fill=(255, 214, 90), font=font)
        name = f"{prefix}-{len(sheets) + 1:02d}.jpg"
        sheet.save(Path(folder) / name, quality=88)
        sheets.append({"file": name, "cells": [{k: v for k, v in c.items() if k not in ("source", "probe", "onto")} for c in part],
                       "sha256": file_hash(Path(folder) / name)})
    return sheets, detail


STEP = .02


def sound_levels(source, stream, seconds, run, origin=None, onto_clock=()):
    """RMS level in dBFS for every 20 ms."""
    import tempfile
    from fc_audio import audio_window
    clock = "asetpts=PTS-STARTPTS,aresample=16000" if origin is None else ",".join(audio_window(origin, seconds, 16000))
    clock = ",".join([*onto_clock, clock])
    filters = (f"{clock},aformat=channel_layouts=mono,asetnsamples=n=320,"
               "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
               "ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=")

    def measure(target, cwd=None):
        out, _ = run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-threads", "2", "-copyts", "-i", str(Path(source).absolute()),
                      "-t", str(seconds), "-map", f"0:{stream}", "-af", filters + target, "-f", "null", "-"], max(60, int(seconds * 2)), cwd=cwd)
        return out

    values = re.compile(r"RMS_level=(-?[\d.]+|-inf|nan)")
    if seconds <= 3600:
        return [max(-100.0, float(v)) for v in values.findall(measure("-"))]
    # The timestamped log of a long interview can exceed the process output limit.
    # Read it line by line. A relative name keeps temporary paths out of FFmpeg filter syntax.
    with tempfile.TemporaryDirectory(prefix="framecut-levels-") as folder:
        measure("levels.txt", folder)
        with (Path(folder) / "levels.txt").open(encoding="ascii") as rows:
            return array("d", (max(-100.0, float(m[1])) for line in rows if (m := values.search(line))))


def pauses(levels, length, shortest=.35):
    """(pauses, gate): the gate sits between this recording's own quiet and loud parts instead of at one fixed level."""
    if not levels:
        return [], None
    ordered = sorted(levels)
    quiet, loud = ordered[int(.05 * (len(ordered) - 1))], ordered[int(.9 * (len(ordered) - 1))]
    gate = min(max(-35.0, quiet + .35 * (loud - quiet)), loud - 10)
    if loud <= -70:                     # nothing but digital silence
        gate = -60.0
    found, first = [], None
    for i, level in enumerate([*levels, 0.0]):
        # One loud 20 ms step (a click) inside a pause does not end it.
        still = level < gate or (first is not None and 0 < i < len(levels) - 1 and levels[i + 1] < gate and levels[i - 1] < gate)
        if still and i < len(levels):
            first = i if first is None else first
        elif first is not None:
            start, end = first * STEP, min(length, i * STEP)
            if end - start >= shortest:
                found.append({"start": round(start, 3), "end": round(end, 3)})
            first = None
    return found, {"threshold_db": round(gate, 1), "quiet_db": round(quiet, 1), "loud_db": round(loud, 1)}


def level_between(levels, start, end):
    part = levels[int(start / STEP):max(int(start / STEP) + 1, int(end / STEP))]
    return round(10 * math.log10(max(1e-10, sum(10 ** (v / 10) for v in part) / len(part))), 1) if part else None
