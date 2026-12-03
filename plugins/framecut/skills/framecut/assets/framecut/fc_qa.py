"""Dense QA frames from a rendered bundle: a grid over the whole film plus every frame around each cut and transition.

The frames come from the delivered video.mp4, not from stills, so they show what the viewer gets. Extracting them is not a
review: the host (or a fresh reviewer) looks at every sheet and records what it saw with `review`."""
import os
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from fc_core import atomic_json, confined, file_hash, fingerprint, number, ratio, read_json, require

MAX_FRAMES = 4000
FRAME_EDGE = 720  # long side of an extracted frame, in pixels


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


def frame_plan(seq, every=0.5, window=0.5, step=1):
    """Which frames to extract: a grid every `every` seconds and every `step`-th frame within `window` seconds of a join."""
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


def qa_frames(project, root, bundle_relative, out_relative, every=0.5, window=0.5, step=1, timeout=900):
    from fc_media import ffmpeg, run
    number(every, "--every seconds", 0.04, 10)
    number(window, "--window seconds", 0.04, 5)
    require(type(step) is int and 1 <= step <= 30, "--step must be 1..30 frames")
    bundle = confined(root, bundle_relative)
    receipt = read_json(confined(root, bundle_relative + "/receipt.json", True))
    require(receipt["project_hash"] == fingerprint(project), "Bundle belongs to a different project revision", "stale_revision")
    video = bundle / "video.mp4"
    require(video.is_file() and file_hash(video) == receipt["files"].get("video.mp4"), "Bundle video changed since render", "qa_failed")
    seq = next(s for s in project["sequences"] if s["id"] == receipt["sequence"])
    plan = frame_plan(seq, every, window, step)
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
        for name, subtitle, frames in boards:
            board = {"title": f"{project['id']} QA frames: {name}", "subtitle": f"Revision {project['revision']} | {receipt['deliverable']['id']} | {subtitle}",
                     "frame": aspect, "columns": columns, "page": "screen", "fit": "contain",
                     "panels": [dict(_label(seq, f, marks), image=f"../frames/f{f:06d}.jpg") for f in frames],
                     "notes": "Frames decoded from the delivered video.mp4. Look at every frame: text on screen, faces and subjects, flashes, "
                              "black or frozen frames, jumps at the join, and what the first frame after each cut shows."}
            atomic_json(folder / "boards" / f"{name}.json", board)
            run([sys.executable, str(script), str(folder / "boards" / f"{name}.json"), "--out-dir", str(folder / "sheets")], timeout)
            sheets[name] = sorted(p.name for p in (folder / "sheets").glob(f"{name}-p*.png"))
        for w in plan["windows"]:
            w["sheets"] = [f"sheets/{s}" for s in sheets[w["id"]]]
        manifest = {"schema_version": 1, "status": "frames_ready", "project_id": project["id"], "project_revision": project["revision"],
                    "project_hash": fingerprint(project), "bundle": bundle_relative, "video_hash": receipt["files"]["video.mp4"],
                    "sequence": seq["id"], "fps": plan["fps"], "every_seconds": every, "window_seconds": window,
                    "grid_step_frames": plan["grid_step_frames"], "window_frames": plan["window_frames"], "step_frames": step,
                    "grid": {"frames": plan["grid"], "sheets": [f"sheets/{s}" for s in sheets["grid"]]},
                    "windows": plan["windows"], "frame_count": len(plan["frames"]),
                    "review": "Extraction only. Looking at the sheets is the review: record what was watched with `review`.",
                    "files": {p.relative_to(folder).as_posix(): file_hash(p) for p in sorted(folder.rglob("*")) if p.is_file()}}
        atomic_json(folder / "qa-frames.json", manifest)
        require(not output.exists(), "QA frame output created concurrently")
        os.rename(folder, output)
    return {"status": "frames_ready", "output": out_relative, "frames": len(plan["frames"]), "windows": len(plan["windows"]),
            "grid_sheets": [f"{out_relative}/sheets/{s}" for s in sheets["grid"]],
            "window_sheets": {w["id"]: [f"{out_relative}/{s}" for s in w["sheets"]] for w in plan["windows"]},
            "manifest": f"{out_relative}/qa-frames.json"}
