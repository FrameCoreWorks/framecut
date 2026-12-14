"""Dense QA frames from a rendered bundle: a grid over the whole film plus every frame around each cut and transition.

The frames come from the delivered video.mp4, not from stills, so they show what the viewer gets. Extracting them is not a
review: the host (or a fresh reviewer) looks at every sheet and records what it saw with `review`."""
import os
import re
import resource
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path
from fc_core import FrameCutError, atomic_json, confined, file_hash, fingerprint, number, plugin_version, ratio, read_json, require

MAX_FRAMES = 4000
FRAME_EDGE = 720  # long side of an extracted frame, in pixels

# Memory model (2026-12-14, evaluation P0-3), measured in the Claude cloud sandbox on a synthetic 2:37 1080x1920 film with 17
# cuts (714 frames): the board composer keeps every page of a board in memory until it writes the PDF, so the 328-panel
# grid board (17 screen pages) peaked at 164 MB and grows with the film; the one-pass FFmpeg extraction peaked at 76 MB and
# depends on the frame size only. Boards are therefore split into parts small enough for the memory limit.
PAGE_MB = 10  # one screen page of contact-sheet frames in the composer
BOARD_BASE_MB = 40
MIN_PANELS_PER_PAGE = 12  # the fewest panels a screen page holds (6 landscape columns in two rows)
MAX_PANELS_PER_BOARD = 120
DECODE_BASE_MB, DECODE_MB_PER_MEGAPIXEL = 40, 18
DEFAULT_MEMORY_MB = 1024


def available_memory_mb():
    """Memory the system can give now (Linux MemAvailable, macOS free + inactive pages), or None when unknown."""
    try:
        if sys.platform.startswith("linux"):
            text = Path("/proc/meminfo").read_text()
            return int(re.search(r"^MemAvailable:\s+(\d+) kB", text, re.M).group(1)) // 1024
        if sys.platform == "darwin":
            text = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=10).stdout
            size = int(re.search(r"page size of (\d+) bytes", text).group(1))
            pages = sum(int(re.search(rf"^{name}:\s+(\d+)", text, re.M).group(1)) for name in ("Pages free", "Pages inactive", "Pages speculative"))
            return pages * size // 1024**2
    except (OSError, AttributeError, ValueError, subprocess.SubprocessError):
        pass
    return None


def peak_child_mb():
    """Peak resident memory of the largest finished child process so far (not the sum)."""
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return round(peak / 1024**2 if sys.platform == "darwin" else peak / 1024)


def memory_plan(width, height, limit_mb=None):
    """Panels per board part and the expected peak for a memory limit; refuses a limit below the fixed decoding need."""
    available = available_memory_mb()
    limit = limit_mb if limit_mb is not None else min(DEFAULT_MEMORY_MB, available // 2) if available else DEFAULT_MEMORY_MB
    decode = DECODE_BASE_MB + DECODE_MB_PER_MEGAPIXEL * width * height / 1e6
    board_floor = BOARD_BASE_MB + PAGE_MB
    require(limit >= max(decode, board_floor), f"QA frames need about {round(max(decode, board_floor))} MB for this frame size and "
            f"{limit} MB are allowed{f' ({available} MB available)' if available is not None else ''}; free memory or raise --max-memory-mb",
            "resource_limit")
    pages = max(1, int((limit - BOARD_BASE_MB) // PAGE_MB))
    panels = max(MIN_PANELS_PER_PAGE, min(MAX_PANELS_PER_BOARD, pages * MIN_PANELS_PER_PAGE))
    board = BOARD_BASE_MB + PAGE_MB * -(-panels // MIN_PANELS_PER_PAGE)
    return {"memory_limit_mb": limit, "available_mb": available, "panels_per_board": panels,
            "estimated_peak_mb": round(max(decode, board)), "limit_source": "explicit" if limit_mb is not None else "available memory"}


def boundaries(seq):
    """Picture joins of the base track: hard cuts, transitions and gaps, plus the opening and the ending."""
    marks = [{"kind": "opening", "frame": 0, "last": 0}]
    previous_end = None
    for clip in sorted(seq["clips"], key=lambda c: c["start"]):
        start, end = clip["start"], clip["start"] + clip["duration"]
        if previous_end is not None:
            transition = clip.get("transition", 0)
            if transition:
                marks.append({"kind": "transition", "frame": start, "last": start + transition - 1,
                              "style": clip.get("transition_style", "dissolve"), "clip": clip["id"]})
            elif start > previous_end:
                marks.append({"kind": "gap", "frame": previous_end, "last": start, "clip": clip["id"]})
            else:
                marks.append({"kind": "cut", "frame": start, "last": start, "clip": clip["id"]})
        previous_end = end if previous_end is None else max(previous_end, end)
    marks.append({"kind": "ending", "frame": seq["duration"] - 1, "last": seq["duration"] - 1})
    return marks


def frame_plan(seq, every=0.5, window=0.5, step=1, fit=False):
    """Which frames to extract: a grid every `every` seconds and every `step`-th frame within `window` seconds of a join.

    With `fit`, a plan over MAX_FRAMES is thinned (window step first, then the grid) instead of refused, and the plan's
    `density` says what was asked and what was kept."""
    requested = {"every_seconds": every, "step_frames": step}
    while True:
        try:
            plan = _frame_plan(seq, every, window, step)
            break
        except FrameCutError:
            if not fit:
                raise
            if step < 30:
                step = min(30, step * 2)
            else:
                every = every * 2
                require(every <= 600, "The film is too long for QA frames even at a sparse grid", "resource_limit")
    plan["density"] = {"requested": requested, "actual": {"every_seconds": every, "step_frames": step},
                       "reduced": (every, step) != (requested["every_seconds"], requested["step_frames"]),
                       "reason": None if (every, step) == (requested["every_seconds"], requested["step_frames"])
                       else f"more than {MAX_FRAMES} frames at the asked density; the window step and then the grid were widened"}
    return plan


def _frame_plan(seq, every=0.5, window=0.5, step=1):
    fps = ratio(seq["fps"])
    duration = seq["duration"]
    grid_step = max(1, round(Fraction(str(every)) * fps))
    reach = max(1, round(Fraction(str(window)) * fps))
    grid = sorted(set(range(0, duration, grid_step)) | {duration - 1})
    windows = []
    for mark in boundaries(seq):
        lo, hi = max(0, mark["frame"] - reach), min(duration - 1, mark["last"] + reach)
        if mark["kind"] == "opening":
            lo = 0
        if windows and lo <= windows[-1]["to"] + 1:
            windows[-1]["to"] = max(windows[-1]["to"], hi)
            windows[-1]["marks"].append(mark)
        else:
            windows.append({"from": lo, "to": hi, "marks": [mark]})
    for i, w in enumerate(windows, 1):
        w["id"] = f"w{i:02d}"
        w["frames"] = sorted(set(range(w["from"], w["to"] + 1, step)) | {m["frame"] for m in w["marks"]})
    frames = sorted(set(grid).union(*(w["frames"] for w in windows)))
    require(len(frames) <= MAX_FRAMES, f"{len(frames)} QA frames exceed {MAX_FRAMES}; raise --every or --step, or lower --window", "resource_limit")
    return {"fps": str(fps), "grid_step_frames": grid_step, "window_frames": reach, "step_frames": step,
            "grid": grid, "windows": windows, "frames": frames}


def _select(frames):
    """An FFmpeg select expression for a sorted frame list, as ranges so it stays short."""
    ranges, start = [], frames[0]
    for a, b in zip(frames, frames[1:] + [None]):
        if b != a + 1:
            ranges.append((start, a))
            start = b
    return "+".join(f"eq(n\\,{a})" if a == b else f"between(n\\,{a}\\,{b})" for a, b in ranges)


def _label(seq, frame, mark_by_frame):
    fps = ratio(seq["fps"])
    panel = {"id": f"f{frame}", "time": f"{float(Fraction(frame) / fps):.3f}s"}
    if frame in mark_by_frame:
        panel["action"] = mark_by_frame[frame]
    return panel


def _compose(project, receipt, seq, marks, aspect, columns, script, folder, name, subtitle, frames, timeout, run):
    board = {"title": f"{project['id']} QA frames: {name}", "subtitle": f"Revision {project['revision']} | {receipt['deliverable']['id']} | {subtitle}",
             "frame": aspect, "columns": columns, "page": "screen", "fit": "contain",
             "panels": [dict(_label(seq, f, marks), image=f"../frames/f{f:06d}.jpg") for f in frames],
             "notes": "Frames decoded from the delivered video.mp4. Look at every frame: text on screen, faces and subjects, flashes, "
                      "black or frozen frames, jumps at the join, and what the first frame after each cut shows."}
    atomic_json(folder / "boards" / f"{name}.json", board)
    run([sys.executable, str(script), str(folder / "boards" / f"{name}.json"), "--out-dir", str(folder / "sheets")], timeout)
    pages = sorted(folder.joinpath("sheets").glob(f"{name}-p*.png"), key=lambda p: int(p.stem.rsplit("-p", 1)[1]))
    return [p.name for p in pages]


def qa_frames(project, root, bundle_relative, out_relative, every=0.5, window=0.5, step=1, timeout=None, max_memory_mb=None):
    from fc_media import ffmpeg, run
    began = time.monotonic()
    number(every, "--every seconds", 0.04, 10)
    number(window, "--window seconds", 0.04, 5)
    require(type(step) is int and 1 <= step <= 30, "--step must be 1..30 frames")
    bundle = confined(root, bundle_relative)
    receipt = read_json(confined(root, bundle_relative + "/receipt.json", True))
    require(receipt["project_hash"] == fingerprint(project), "Bundle belongs to a different project revision", "stale_revision")
    video = bundle / "video.mp4"
    require(video.is_file() and file_hash(video) == receipt["files"].get("video.mp4"), "Bundle video changed since render", "qa_failed")
    seq = next(s for s in project["sequences"] if s["id"] == receipt["sequence"])
    plan = frame_plan(seq, every, window, step, fit=True)
    every, step = plan["density"]["actual"]["every_seconds"], plan["density"]["actual"]["step_frames"]
    memory = memory_plan(receipt["deliverable"]["width"], receipt["deliverable"]["height"], max_memory_mb)
    if timeout is None:
        from fc_render import estimate_render_time
        timeout = max(900, estimate_render_time(seq, receipt["deliverable"])["step_timeout_seconds"])
    output = confined(root, out_relative)
    require(not output.exists(), "QA frame output exists; choose a new folder")
    output.parent.mkdir(parents=True, exist_ok=True)
    d = receipt["deliverable"]
    edge = "scale=w='min(%d,iw)':h=-2" % FRAME_EDGE if d["width"] >= d["height"] else "scale=w=-2:h='min(%d,ih)'" % FRAME_EDGE
    marks = {}
    for w in plan["windows"]:
        for m in w["marks"]:
            text = {"cut": "CUT: next shot", "gap": "GAP starts", "opening": "OPENING", "ending": "ENDING",
                    "transition": f"{m.get('style')} starts"}[m["kind"]]
            marks[m["frame"]] = text
            if m["kind"] == "transition":
                marks[m["last"]] = f"{m.get('style')} ends"
            if m["kind"] == "gap":
                marks[m["last"]] = "GAP ends: next shot"
    with tempfile.TemporaryDirectory(prefix=".framecut-qa-", dir=output.parent) as tmp:
        folder = Path(tmp)
        raw = folder / "raw"
        raw.mkdir()
        ffmpeg(["-i", str(video), "-an", "-vf", f"select='{_select(plan['frames'])}',{edge}", "-fps_mode", "passthrough",
                "-q:v", "3", str(raw / "%06d.jpg")], timeout)
        extracted = sorted(raw.glob("*.jpg"))
        require(len(extracted) == len(plan["frames"]), f"Extracted {len(extracted)} frames, expected {len(plan['frames'])}", "qa_failed")
        (folder / "frames").mkdir()
        for path, frame in zip(extracted, plan["frames"]):
            os.rename(path, folder / "frames" / f"f{frame:06d}.jpg")
        raw.rmdir()
        ratios = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1, "4:5": 4 / 5, "2.39:1": 2.39, "4:3": 4 / 3}
        aspect = min(ratios, key=lambda k: abs(ratios[k] - d["width"] / d["height"]))
        columns = 6 if d["width"] >= d["height"] else 10
        script = Path(__file__).resolve().parents[1] / "board/board_compose.py"
        boards = [("grid", f"Every {plan['grid_step_frames']} frames ({every} s), whole film", plan["grid"])]
        boards += [(w["id"], f"Frames {w['from']}-{w['to']} around {', '.join(m['kind'] for m in w['marks'])}", w["frames"]) for w in plan["windows"]]
        (folder / "boards").mkdir()
        sheets = {}
        size = memory["panels_per_board"]
        for owner, subtitle, all_frames in boards:
            # The composer holds a whole board in memory: a long film's board is split into parts within the memory limit.
            parts = [all_frames[i:i + size] for i in range(0, len(all_frames), size)]
            sheets[owner] = []
            for number_, frames in enumerate(parts, 1):
                name = owner if len(parts) == 1 else f"{owner}-{number_:02d}"
                part = "" if len(parts) == 1 else f" | part {number_} of {len(parts)}"
                sheets[owner] += _compose(project, receipt, seq, marks, aspect, columns, script, folder, name, subtitle + part, frames, timeout, run)
        for w in plan["windows"]:
            w["sheets"] = [f"sheets/{s}" for s in sheets[w["id"]]]
        resources = {**memory, "measured_peak_child_mb": peak_child_mb(), "seconds": round(time.monotonic() - began, 1),
                     "note": "Peak of the largest child process (FFmpeg or the board composer), not the sum; the main process is not counted."}
        manifest = {"schema_version": 1, "status": "frames_ready", "project_id": project["id"], "project_revision": project["revision"],
                    "project_hash": fingerprint(project), "bundle": bundle_relative, "video_hash": receipt["files"]["video.mp4"],
                    "sequence": seq["id"], "fps": plan["fps"], "every_seconds": every, "window_seconds": window,
                    "grid_step_frames": plan["grid_step_frames"], "window_frames": plan["window_frames"], "step_frames": step,
                    "grid": {"frames": plan["grid"], "sheets": [f"sheets/{s}" for s in sheets["grid"]]},
                    "windows": plan["windows"], "frame_count": len(plan["frames"]), "density": plan["density"],
                    "resources": resources, "plugin_version": plugin_version(),
                    "review": "Extraction only. Looking at the sheets is the review: record what was watched with `review`.",
                    "files": {p.relative_to(folder).as_posix(): file_hash(p) for p in sorted(folder.rglob("*")) if p.is_file()}}
        atomic_json(folder / "qa-frames.json", manifest)
        require(not output.exists(), "QA frame output created concurrently")
        os.rename(folder, output)
    return {"status": "frames_ready", "output": out_relative, "frames": len(plan["frames"]), "windows": len(plan["windows"]),
            "grid_sheets": [f"{out_relative}/sheets/{s}" for s in sheets["grid"]],
            "window_sheets": {w["id"]: [f"{out_relative}/{s}" for s in w["sheets"]] for w in plan["windows"]},
            "manifest": f"{out_relative}/qa-frames.json", "density": plan["density"], "resources": resources,
            "warnings": [f"density_reduced: {plan['density']['reason']}; look closer at a join with a shorter --window or a later range"]
            if plan["density"]["reduced"] else []}
