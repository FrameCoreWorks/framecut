#!/usr/bin/env python3
"""FrameCut: local, revisioned editing CLI. Run --help; commands return structured JSON."""
from __future__ import annotations

import argparse
import copy
import csv
import importlib.util
import json
import os
import shlex
import shutil
import signal
import sys
import tempfile
import threading
from fractions import Fraction
from pathlib import Path

from fc_core import (MAX_ASSETS, FrameCutError, apply_operations, atomic_json, commit_revision, confined, confined_output, file_hash,
                     fingerprint, identifier, keys, ratio, read_json, require, round_boundary, span_seconds, validate)
from fc_media import capabilities, ingest, inspect_media, probe, transcribe, transcript_import
from fc_render import bind_motion, compile_project, motion_request, render, validate_review, verify_delivery


def project_file(argument):
    """Absolute project path with its folder canonicalized (macOS /var -> /private/var, a symlinked
    home or volume folder); the project file itself must still not be a symlink."""
    path = Path(os.path.abspath(argument))
    return Path(os.path.realpath(path.parent)) / path.name


def dry_run_command(path, revision, ops, reason):
    """A plan may live in a project folder far from the running script and the caller."""
    args = [sys.executable, str(Path(__file__).resolve()), "apply", str(path), "--ops", str(path.parent / ops),
            "--base-revision", str(revision), "--reason", reason, "--dry-run"]
    if sys.platform == "win32":  # PowerShell
        return "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in args)
    return shlex.join(args)


def project_init(path, name, brief=None):
    path = project_file(path)
    require(not path.is_symlink() and path.parent.resolve() == path.parent, "Project path contains a symlink")
    project = {"schema_version": 1, "id": identifier(name), "revision": 1, "brief": brief or {}, "authorization": None,
               "assets": {}, "analyses": {}, "sequences": [], "deliverables": [], "locks": [], "status": "draft", "history": None}
    validate(project)
    atomic_json(path, project)
    return project


def ingest_sources(path, project, args):
    """Probe and hash the selected files together. Only the complete set becomes an undoable revision."""
    root = path.parent
    require(project["revision"] == args.base_revision, "Project revision changed", "stale_revision")
    if args.batch is None:
        require(args.media, "Supply --media with --asset, or use --batch")
        rows = [{"asset": args.asset, "media": args.media, "audio_index": args.audio_index}]
    else:
        require(args.media is None and args.audio_index is None, "With --batch put media and audio_index on each entry")
        rows = read_json(confined(root, args.batch, True))
        require(isinstance(rows, list) and rows, "--batch needs a nonempty JSON array of sources")
    require(len(rows) + len(project["assets"]) <= MAX_ASSETS, f"A project holds at most {MAX_ASSETS} assets", "resource_limit")
    ids = set(project["assets"])
    for row in rows:
        keys(row, ("asset", "media", "rights", "provenance", "audio_index"), ("asset", "media"))
        name = identifier(row["asset"])
        require(name not in ids, f"Asset ID already exists: {name}. Preserve immutable source identities")
        ids.add(name)
        require(all(isinstance(row[k], str) for k in ("rights", "provenance") if k in row), f"{name} needs text for rights and provenance")
        confined(root, row["media"], True)
    added = {}
    for row in rows:
        name = row["asset"]
        try:
            added[name] = ingest(root, row["media"], name, row.get("rights", args.rights), row.get("provenance", args.provenance), row.get("audio_index"))
        except FrameCutError as error:
            raise FrameCutError(error.code, f"{name}: {error}") from error
    project["assets"].update(added)
    saved = commit_revision(path, project, args.base_revision, "ingest source" if args.batch is None else f"ingest {len(rows)} sources")
    return saved if args.batch is None else {"status": "ingested", "revision": saved["revision"], "assets": list(added)}


def propose(project, asset_id):
    require(asset_id in project["assets"], "Unknown asset")
    analysis = project["analyses"].get(asset_id, {})
    segments = analysis.get("segments", [])
    if not segments:
        return {"status": "needs_editorial_analysis", "asset": asset_id, "candidates": [],
                "next": "Inspect visual/scene evidence and the brief, or import a checked source transcript. No speech is invented."}
    return {"status": "candidates_need_editorial_review", "asset": asset_id, "source_hash": project["assets"][asset_id]["sha256"],
            "candidates": [{"id": "candidate-" + s["id"], "start": s["start"], "end": s["end"], "text": s["text"],
                            "context_before": segments[i-1]["text"] if i else "",
                            "context_after": segments[i+1]["text"] if i+1 < len(segments) else "",
                            "completeness": "unreviewed", "rationale": "Transcript interval only; the host must assess meaning, context, visual support and relevance to the brief."}
                           for i, s in enumerate(segments) if s["start"] is not None],
            "warnings": ["No automatic last-take-wins, filler removal or virality score. Review negations, numbers, qualifiers and joins."]}


def export_edit(project, root, sequence_id, relative, use_otio=False, deliverable=None, media_root=None):
    validate(project, root, True)
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    sizes = [d for d in project["deliverables"] if d["sequence"] == sequence_id and deliverable in (None, d["id"])]
    require(sizes or deliverable is None, f"No deliverable {deliverable!r} for this sequence")
    output = confined_output(root, relative)
    require(not output.exists(), "Export directory already exists")
    # Built beside the target and renamed at the end: a failed export leaves no half-written directory to block a retry.
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".framecut-export-", dir=output.parent))
    try:
        result = write_export(project, seq, staging, relative, Path(root), sizes[0] if sizes else None, media_root, use_otio)
        os.rename(staging, output)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return result


def spreadsheet_safe(value):
    """CSV cells that start like a formula are prefixed so a spreadsheet shows them as text."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def write_timelines(project, seq, output, relative, root, delivery, media_root):
    """`timeline.xml` and `timeline.otio`; returns what they cannot carry."""
    from fc_interchange import Edit, otio, xml_rate, xmeml
    if delivery is None:
        first = next((project["assets"][c["asset"]]["probe"] for c in seq["clips"]), {})
        delivery = {"id": "", "sequence": seq["id"], "width": first.get("width", 1920), "height": first.get("height", 1080)}
    edit = Edit(project, seq, root, output, relative, delivery, media_root)
    if xml_rate(edit.fps):
        (output / "timeline.xml").write_text(xmeml(edit), encoding="utf-8")
    else:
        edit.lose(f"timeline.xml is left out: the format has no frame rate of {float(edit.fps):g}.")
    atomic_json(output / "timeline.otio", otio(edit))
    return [f"Laid out for {delivery['width']}x{delivery['height']}" + (f" ({delivery['id']})" if delivery["id"] else "") + ".", *edit.losses,
            "timeline.otio carries cuts, dissolves, constant speed, tracks and markers; framing, opacity and sound levels are in timeline.xml only."]


def write_export(project, seq, output, relative, root, delivery, media_root, check_otio):
    fps = ratio(seq["fps"])
    losses = write_timelines(project, seq, output, relative, root, delivery, media_root)
    events = []
    complex_edit = False
    for c in seq["clips"]:
        a = project["assets"][c["asset"]]
        start, length = span_seconds(a, c, fps)
        complex_edit |= bool(c.get("transition") or c.get("speed_curve") or c.get("freeze") or ratio(c.get("speed", {"num": 1, "den": 1})) != 1)
        events.append({"source": a["path"], "in": float(start), "out": float(start+length), "record_in": float(Fraction(c["start"])/fps),
                       "name": c["id"], "note": c.get("note", ""), "source_hash": a["sha256"], "record_frames": [c["start"], c["start"]+c["duration"]]})
    if complex_edit:
        losses.append("Transitions or speed changes do not fit a plain EDL, so picture.edl is withheld; use timeline.xml.")
    atomic_json(output / "framecut-project.json", project)
    atomic_json(output / "relink.json", {"base": "original project root", "assets": {k: {"path": a["path"], "sha256": a["sha256"], **({"voice": a["voice"]} if a.get("voice") else {})} for k, a in project["assets"].items()},
                                          "note": "Media is not copied; relink to the original project root. This snapshot is not a standalone media bundle."})
    with (output / "shots.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=("source", "in", "out", "record_in", "name", "note", "source_hash", "record_frames"))
        writer.writeheader(); writer.writerows({k: (spreadsheet_safe(v) if k in ("source", "name", "note") else v) for k, v in e.items()} for e in events)
    if not complex_edit and events:
        legacy_path = Path(__file__).resolve().parents[2] / "scripts/edit_export.py"
        spec = importlib.util.spec_from_file_location("framecut_legacy_export", legacy_path)
        legacy = importlib.util.module_from_spec(spec); spec.loader.exec_module(legacy)
        try:
            timeline = legacy.build({"title": seq["id"], "fps": float(fps), "clips": events})
        except legacy.InputError as error:
            raise FrameCutError("unsupported_operation", f"EDL export is unavailable for this sequence: {error}. Use the native project and CSV files") from None
        (output / "picture.edl").write_text(legacy.edl(timeline), encoding="utf-8")
        losses.append("CMX EDL is picture-only non-drop-frame at a nominal timebase; source PTS/VFR precision remains in source-map/native project. Named editor import is unverified.")
    checked = False
    if check_otio:
        try:
            import opentimelineio
        except ImportError:
            losses.append("The OpenTimelineIO library is not installed, so timeline.otio was not read back by it.")
        else:
            read = opentimelineio.adapters.read_from_file(str(output / "timeline.otio"))
            last = max((c["start"] + c["duration"] for c in seq["clips"]), default=0)
            require(not last or round_boundary(Fraction(str(read.video_tracks()[0].duration().to_seconds())) * fps) == last, "OTIO round-trip duration differs", "qa_failed")
            checked = True
    atomic_json(output / "loss-report.json", {"losses": losses, "editor_import": "NOT_RUN", "official_otio": checked, "project_revision": project["revision"]})
    return {"status": "exported", "output": relative, "files": sorted(p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()), "losses": losses, "editor_import": "NOT_RUN"}


def analysis_summary(data, out):
    """What to read first: the sheets to open and one line per shot. Everything else stays in analysis.json."""
    kinds = [c["kind"] for c in data.get("changes", [])]
    table = []
    for s in data.get("shots", []):
        start, end = (f"{int(t // 60):02d}:{t % 60:05.2f}" for t in (s["start"], s["end"]))
        table.append(f"S{s['shot']:02d} {start}-{end} bright {s['brightness']:.0f} contrast {s['contrast']:.0f} sharp {s.get('sharpness', '-')} "
                     f"motion {s['motion']} pan {s['pan'][0]}/{s['pan'][1]} shake {s['shake']}" + (f" sound {s['level_db']} dB" if s.get("level_db") is not None else ""))
    return {"out": out, "analyzed_seconds": data["analyzed_seconds"], "partial": data["partial"], "shots": len(table),
            "picture_errors": data.get("picture_errors", []),
            "changes": {k: kinds.count(k) for k in sorted(set(kinds))}, "flashes": data.get("flashes", []), "silences": len(data["silences"]),
            "silence_gate": data.get("silence_gate"), "sheets": [f"{out}/{s['file']}" for s in data.get("sheets", [])],
            "table": table[:150], "limitations": data["limitations"] + ([f"The table shows 150 of {len(table)} shots; the rest is in analysis.json."] if len(table) > 150 else [])}


def analysis_overview(folder, entries, key):
    """Reuse complete overviews only. Adding footage keeps the previous pages intact."""
    from fc_shots import available, overview
    from fc_media import ffmpeg
    if not entries or not available():
        return [], 0
    record = confined(folder, f".overview-{key}.json")
    if record.is_file():
        data = read_json(record)
        message = "Saved overview has changed. Use a new --out folder."
        require(isinstance(data, dict) and data.get("proof") == fingerprint([key, data.get("sheets"), data.get("omitted")]), message)
        for sheet in data["sheets"]:
            page = confined(folder, sheet["file"])
            require(page.is_file() and file_hash(page) == sheet["sha256"], message)
        return data["sheets"], data["omitted"]
    prefix = f"overview-{key[:16]}" if any(folder.glob("overview-*.jpg")) else "overview"
    with tempfile.TemporaryDirectory(dir=folder) as stage:
        sheets, omitted = overview(entries, Path(stage), ffmpeg, prefix)
        for sheet in sheets:
            target = confined(folder, sheet["file"])
            require(not target.exists(), "Overview page exists. Use a new --out folder.")
            os.link(Path(stage) / sheet["file"], target)
        atomic_json(record, {"sheets": sheets, "omitted": omitted, "proof": fingerprint([key, sheets, omitted])})
    return sheets, omitted


def analyze_all(root, project, out, max_seconds, thumbnails):
    """Every picture and sound source, each in its own folder, plus one overview; finished analyses are reused."""
    from fc_camera import camera_filters
    from fc_media import analysis_tools, inspection_key
    folder = confined_output(root, out)
    folder.mkdir(parents=True, exist_ok=True)
    tools = analysis_tools()
    assets, entries, limits, views = {}, [], [], []
    for name, asset in project["assets"].items():
        if asset["kind"] == "image":
            continue
        key = inspection_key(asset, max_seconds, thumbnails, tools)
        data = inspect_media(root, asset, confined_output(root, f"{out}/{name}"), max_seconds, thumbnails,
                             reuse_key=key, cache_project=project.get("id"))
        summary = analysis_summary(data, f"{out}/{name}")
        assets[name] = {k: summary[k] for k in ("out", "analyzed_seconds", "partial", "shots", "changes", "silences", "picture_errors")}
        if summary["picture_errors"]:
            limits.append(f"{name} — {summary['limitations'][0]}")
        if data.get("shots"):
            views.append((name, key))
            entries.append((name, confined(root, asset["path"], True), asset["probe"], data["shots"], lambda size, asset=asset: camera_filters(root, asset, size)))
    require(assets, "The project has no video or audio to analyze")
    sheets, left_out = analysis_overview(folder, entries, fingerprint(views))
    if left_out:
        limits.append(f"The overview leaves out {left_out} pictures; read those clips' own sheets.")
    return {"out": out, "assets": assets, "overview": sheets, "limitations": limits}


def main(argv=None):
    # SIGTERM cancels like Ctrl-C, so the running child is stopped and the render lock is cleaned up.
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("capabilities", help="Offline capability probe; never installs")
    q = sub.add_parser("effects", help="List versioned effects or run their fixtures")
    q.add_argument("--check", action="store_true")
    q = sub.add_parser("init", help="Create a project; its parent is the explicit allowed media/output root")
    q.add_argument("project"); q.add_argument("--id", required=True); q.add_argument("--brief")
    for name in ("ingest", "validate", "analyze", "import-transcript", "align-script", "align-words", "transcribe", "propose", "apply", "undo", "compile", "render", "verify", "export", "motion-request", "attach-motion", "review", "timeline-read", "preview-frame", "storyboard", "job-start", "job-status", "job-cancel", "job-resume", "job-worker", "plan-cuts", "plan-assembly", "beats", "backtime-music", "fit-music", "qa-frames", "task-result", "read-speech", "check-speech", "check-music", "sound-cues", "check-edit", "compare-edits", "blind-pack", "blind-result", "check-colour", "plan-reframe", "plan-punch-in", "compare-takes", "sync-recordings", "plan-cameras", "clean-voice", "camera-colour", "plan-steady", "plan-mask", "read-edit", "check-legibility", "check-heard", "log-shots", "find-shots"):
        q = sub.add_parser(name); q.add_argument("project")
        if name in ("analyze", "import-transcript", "align-script", "align-words", "transcribe", "propose", "attach-motion", "beats", "backtime-music", "fit-music", "read-speech", "compare-takes", "clean-voice"):
            q.add_argument("--asset", required=True, help="Asset ID; `all` analyzes every video and audio source and draws one overview" if name == "analyze" else None)
        if name == "ingest":
            selection = q.add_mutually_exclusive_group(required=True)
            selection.add_argument("--asset", help="One asset ID, with --media")
            selection.add_argument("--batch", help="Project-relative JSON array of asset and media entries for one revision")
            q.add_argument("--media", help="Path relative to the project root")
            q.add_argument("--audio-index", type=int, help="Agreed absolute FFprobe stream index for speech and the mix")
            q.add_argument("--rights", default="unknown"); q.add_argument("--provenance", default="user-supplied")
        if name in ("ingest", "import-transcript", "align-script", "align-words", "transcribe", "attach-motion", "apply", "undo"):
            q.add_argument("--base-revision", type=int, required=True)
        if name in ("analyze", "compile", "render", "export", "motion-request", "preview-frame", "storyboard", "plan-cuts", "plan-assembly", "beats", "backtime-music", "fit-music", "qa-frames", "read-speech", "check-speech", "check-music", "sound-cues", "check-edit", "compare-edits", "blind-pack", "blind-result", "check-colour", "plan-reframe", "plan-punch-in", "compare-takes", "sync-recordings", "plan-cameras", "clean-voice", "camera-colour", "plan-steady", "plan-mask", "read-edit", "check-legibility", "check-heard"):
            q.add_argument("--out", required=True, help="New project-relative output path")
        if name == "analyze":
            q.add_argument("--max-seconds", type=int, default=1800); q.add_argument("--thumbnails", type=int, default=8)
        if name == "import-transcript": q.add_argument("--transcript", required=True)
        if name == "align-script":
            q.add_argument("--script", required=True, help="Text file with the known script (UTF-8)")
            q.add_argument("--min-match", type=float, default=0.6, help="Refuse when less than this share of the script matches the speech")
        if name == "align-words":
            q.add_argument("--python", required=True, help="Python with numpy, torch and transformers (an isolated runtime)")
            q.add_argument("--align-model", required=True, help="Local wav2vec2 CTC model folder for the speech language")
            q.add_argument("--min-score", type=float, default=0.3, help="Below this alignment score a word keeps its earlier time")
            q.add_argument("--timeout", type=int, default=1800)
        if name in ("transcribe", "check-heard"):
            q.add_argument("--no-cache", action="store_true", help="Recognise afresh without reading or saving a local speech draft in the project cache")
        if name == "check-speech":
            q.add_argument("--no-cache", action="store_true", help="Measure sound levels again without reading or saving a local measurement")
        if name == "transcribe":
            q.add_argument("--python", required=True); q.add_argument("--model", required=True); q.add_argument("--language", default="auto")
            q.add_argument("--word-times", action="store_true", help="Request approximate ASR token word times; review them before kinetic delivery")
        if name == "apply":
            q.add_argument("--ops", required=True); q.add_argument("--reason", required=True)
            q.add_argument("--dry-run", action="store_true", help="Validate the transaction and report impact without saving")
        if name == "undo": q.add_argument("--revision", type=int, required=True)
        if name in ("compile", "render", "motion-request", "preview-frame", "storyboard"): q.add_argument("--deliverable", required=True)
        if name == "render":
            q.add_argument("--mode", choices=("preview", "final", "master"), default="preview",
                           help="master: a final plus ProRes 422 HQ, a copy without words and separate sound parts")
            q.add_argument("--timeout", type=int, help="Seconds each render step may take (default: from the render time estimate)")
            q.add_argument("--max-disk-mb", type=int, help="cache budget; left out, it follows the size of the film")
            q.add_argument("--estimate", action="store_true", help="Report the time estimate and the step budget; render nothing")
            q.add_argument("--foreground", action="store_true", help="Render here even when the estimate says to use a background job")
        if name in ("verify", "review"): q.add_argument("--bundle", required=True)
        if name in ("check-speech", "check-music", "sound-cues", "check-edit", "check-colour"): q.add_argument("--sequence", required=True)
        if name == "check-edit":
            from fc_craft import INTENTS
            q.add_argument("--intent", choices=INTENTS, help="Choose a moment to review for this film. Add --format for opening and hold length warnings.")
            q.add_argument("--analysis", help="Folder from analyze --asset all. Locate visible decoder errors in this edit.")
            q.add_argument("--format", choices=("short", "long"), help="What the lengths are measured against (default: short up to 90 seconds)")
            q.add_argument("--sheet", help="New project-relative .jpg: both sides of every join side by side")
            q.add_argument("--python", help="Python with onnxruntime and numpy, for closed eyes at a cut (default: the one running FrameCut)")
        if name == "check-heard":
            q.add_argument("--bundle", required=True, help="A finished render of the current revision")
            q.add_argument("--python", required=True, help="Python with PyWhisperCpp"); q.add_argument("--model", required=True, help="Local ggml model file")
            q.add_argument("--language", help="Default: the language of the project's transcripts")
        if name in ("log-shots", "find-shots"):
            q.add_argument("--log", default="shot-log.json", help="Project-relative file that keeps the notes")
        if name == "log-shots":
            q.add_argument("--analysis", required=True, help="Folder written by `analyze --asset all`")
            q.add_argument("--notes", help='Project-relative JSON: {"cam": {"7": "close: she laughs, looks left *", "0:41.2-0:44": "a long pause"}}; a star marks a best take')
        if name == "find-shots":
            q.add_argument("--query", action="append", required=True, help="What to look for, in the language of the notes; repeat it with other wordings")
            q.add_argument("--asset", help="Only this recording")
            q.add_argument("--unused", action="store_true", help="Only shots no sequence shows yet")
            q.add_argument("--limit", type=int, default=12)
            q.add_argument("--sheet", help="New project-relative .jpg with a picture of the first 24 shots found")
        if name == "check-legibility":
            q.add_argument("--deliverable", required=True)
            q.add_argument("--sheet", help="New project-relative .jpg: every weak place with the picture around it")
            q.add_argument("--python", help="Python with onnxruntime and numpy, for writing that covers a face (default: the one running FrameCut)")
        if name == "plan-reframe":
            q.add_argument("--deliverable", required=True, help="The deliverable whose shape the shots should fill")
            q.add_argument("--python", help="Python with onnxruntime and numpy, for finding faces (default: the one running FrameCut)")
            q.add_argument("--fix", action="append", default=[], help="CLIP=CENTRE or CLIP=START:END, 0 (left or top) to 1; repeat for each shot the sheet shows wrong")
            q.add_argument("--ops-out", required=True, help="New project-relative JSON with the operation, ready for `apply --ops`")
            q.add_argument("--sheet", required=True, help="New project-relative .jpg: every shot with its crop drawn on the picture")
        if name == "sync-recordings":
            q.add_argument("--to", required=True, help="Asset ID whose clock leads: the camera the edit is or will be cut on")
            q.add_argument("--assets", required=True, help="The other recordings of the same moment, separated by commas: cameras and sound recorders")
        if name == "plan-cameras":
            q.add_argument("--sequence", required=True)
            q.add_argument("--sync", required=True, help="Project-relative result of sync-recordings")
            q.add_argument("--show", action="append", default=[], help="CLIP=CAMERA; repeat for each clip another camera shows")
            q.add_argument("--by-speaker", action="store_true", help="Show each clip on the camera of the one whose lips move; --show wins, and unclear clips stay")
            q.add_argument("--python", help="Python with onnxruntime and numpy, for --by-speaker (default: the one running FrameCut)")
            q.add_argument("--sound", help="The recording that is heard throughout (default: the one the others were synced to)")
            q.add_argument("--ops-out", required=True, help="New project-relative JSON with the operations, ready for `apply --ops`")
        if name == "camera-colour":
            from fc_camera import PROFILES
            q.add_argument("--assets", required=True, help="Recordings of the same camera and setting, separated by commas")
            q.add_argument("--profile", choices=(*PROFILES, "none"), help="; ".join(f"{k}: {v[3]}" for k, v in PROFILES.items()) + "; none: leave the picture as recorded")
            q.add_argument("--exposure", type=float, default=0, help="Stops brighter or darker, -3 to 3, worked out on the recorded light")
            q.add_argument("--lut", help="Project-relative .cube file instead of a profile: a conversion to Rec.709 by the camera's maker or a colourist")
            q.add_argument("--range", choices=("video", "full"), default="video", help="What the .cube expects: black to white (video, the usual) or the code values as stored (full)")
            q.add_argument("--sheet", required=True, help="New project-relative .jpg: each recording as stored and as converted")
            q.add_argument("--ops-out", required=True, help="New project-relative JSON with the operations, ready for `apply --ops`")
        if name == "clean-voice":
            q.add_argument("--voice", required=True, help="New project-relative .wav: the cleaned voice, as long as the recording")
            q.add_argument("--sample", help="New project-relative .wav: ten seconds before and the same ten after, equally loud")
            q.add_argument("--strength", type=float, default=18, help="How many decibels lower the room gets, 0 (leave it) to 40")
            q.add_argument("--level", type=float, default=6, help="How far a quiet or loud line may be moved, 0 to 12 decibels")
            q.add_argument("--keep-tone", action="store_true", help="Leave boom, dullness and sharp s as recorded")
            q.add_argument("--channel", choices=("auto", "mix", "left", "right", "center"), default="auto",
                           help="Use center only for identical dialogue on both sides with music panned to one side")
            q.add_argument("--backing", help="Ingested ID of the same music recording without the interview, to subtract before cleaning")
            q.add_argument("--backing-at", type=float, default=0, help="When the backing starts relative to the first interview sound in seconds, within two seconds (negative if already playing)")
            q.add_argument("--python", help="Python with onnxruntime and numpy (default: the one running FrameCut)")
            q.add_argument("--ops-out", required=True, help="New project-relative JSON with the operation, ready for `apply --ops`")
        if name == "compare-takes":
            q.add_argument("--takes", help="Lines (s004 or s004-s006) or seconds (12.5-16), separated by commas, each optionally after ASSET: (default: every line read-speech found said twice)")
            q.add_argument("--python", help="Python with onnxruntime and numpy, for finding faces (default: the one running FrameCut)")
            q.add_argument("--sheet", required=True, help="New project-relative .jpg: a row of close-ups for each take")
        if name == "read-edit":
            q.add_argument("--sequence", required=True, help="The sequence that was sent out")
            q.add_argument("--file", required=True, help="Project-relative .xml (Final Cut Pro 7 XML) or .otio saved by the editor's program")
            q.add_argument("--as", dest="new_name", help="ID of the new sequence (default: the old one with -editor)")
            q.add_argument("--deliverable", help="The format the timeline was exported for (default: the first of this sequence)")
            q.add_argument("--only", choices=("cuts",), help="cuts: take the cut, dissolves, speed and order, and leave framing and levels as they were")
            q.add_argument("--ops-out", required=True, help="New project-relative JSON with the operations, ready for `apply --ops`")
        if name == "plan-mask":
            q.add_argument("--sequence", required=True)
            q.add_argument("--clip", required=True, help="Clip or overlay ID")
            q.add_argument("--on", required=True, help="faces (everybody), face (the largest one), or x,y,width,height in shares of the recording's picture (0 to 1), marked as seen at --at")
            q.add_argument("--at", type=float, default=0.0, help="Seconds into the clip where the place was marked; the thing is followed from there both ways")
            q.add_argument("--effect", required=True, help="Picture effect from `effects`: blur or pixelate to hide, grade to light, darken or colour")
            q.add_argument("--param", action="append", default=[], metavar="NAME=VALUE", help="Effect parameter; blur and pixelate choose their strength from the size of the thing")
            q.add_argument("--shape", choices=("ellipse", "box"), default="ellipse")
            q.add_argument("--feather", type=float, help="How far the edge fades, as a share of the shape's smaller side, 0 to 1 (default .08 to hide, .35 otherwise)")
            q.add_argument("--outside", action="store_true", help="The effect works everywhere but in the shape")
            intent = q.add_mutually_exclusive_group()
            intent.add_argument("--add", action="store_true", help="Add a separate target even for identical masks")
            intent.add_argument("--retry", metavar="ID", help="Retry one target, preserving its earlier hiding outline")
            intent.add_argument("--replace", metavar="ID", help="Replace only this target, releasing its old outline")
            q.add_argument("--target-revision", help="Current target_revision from timeline-read or the last applied mask plan")
            q.add_argument("--stay", action="store_true", help="Do not follow: the shape stays where it was marked")
            q.add_argument("--folder", default="media/masks", help="Project-relative folder for the followed paths")
            q.add_argument("--sheet", help="New project-relative .jpg: twelve frames with the effect on, including those where the thing was not seen")
            q.add_argument("--python", help="Python with numpy (to follow a marked thing) or onnxruntime (faces)")
            q.add_argument("--ops-out", required=True, help="New project-relative JSON with the operation, ready for `apply --ops`")
        if name == "plan-steady":
            q.add_argument("--sequence", required=True)
            q.add_argument("--clips", help="Clip IDs separated by commas (default: every filmed clip that shakes)")
            q.add_argument("--mode", choices=("calm", "still"), default="calm", help="calm: a smooth hand, pans stay; still: as on a tripod, for a shot that should not move")
            q.add_argument("--seconds", type=float, default=.6, help="calm: how slow a movement must be to stay, 0.1 to 3")
            q.add_argument("--most", type=float, default=1.15, help="How much closer the picture may come to hide its moving edges, 1.02 to 1.5")
            q.add_argument("--folder", default="media/steady", help="Project-relative folder for the measured paths")
            q.add_argument("--python", help="Python with numpy (default: the one running FrameCut)")
            q.add_argument("--ops-out", required=True, help="New project-relative JSON with the operations, ready for `apply --ops`")
        if name == "plan-punch-in":
            q.add_argument("--deliverable", required=True)
            q.add_argument("--tight", help="Clip IDs that come closer, separated by commas: the lines that matter (default: every second piece of a take)")
            q.add_argument("--size", type=float, default=1.22, help="How much closer, 1.15 to 2")
            q.add_argument("--python", help="Python with onnxruntime and numpy, for finding faces (default: the one running FrameCut)")
            q.add_argument("--ops-out", required=True, help="New project-relative JSON with the operation, ready for `apply --ops`")
            q.add_argument("--sheet", required=True, help="New project-relative .jpg: both sides of every jump, now and planned")
        if name == "check-colour":
            q.add_argument("--match", help="Clip ID the others should match; the result then carries ready set_effects operations")
            q.add_argument("--shots", help="Only these clip IDs are matched, separated by commas: the shots of the same scene")
            q.add_argument("--ops-out", help="New project-relative JSON with the operations, ready for `apply --ops`")
            q.add_argument("--sheet", help="New project-relative .jpg: every shot in order, matched versions below")
        if name == "compare-edits": q.add_argument("--sequences", required=True, help="Two or more sequence IDs, separated by commas")
        if name == "blind-pack": q.add_argument("--items", required=True, help="JSON: 2 to 6 items (id and one of text, sequence, file; intent), viewer and question")
        if name == "blind-result":
            q.add_argument("--pack", required=True, help="The folder blind-pack wrote")
            q.add_argument("--ballot", action="append", required=True, help="Answered ballot JSON; repeat for each")
        if name == "check-music": q.add_argument("--beats", required=True, help="The file beats wrote for the song in this sequence")
        if name == "export": q.add_argument("--sequence", required=True); q.add_argument("--otio", action="store_true", help="Also read timeline.otio back with the OpenTimelineIO library when it is installed"); q.add_argument("--deliverable", help="Lay the framing out for this format; the sequence's first one by default"); q.add_argument("--media-root", help="The project folder as the editor's computer names it, for a job made elsewhere")
        if name == "motion-request": q.add_argument("--event", required=True, help="JSON event with local duration and global start/anchor")
        if name == "attach-motion":
            q.add_argument("--contract", required=True); q.add_argument("--fps", required=True, help="Rational num/den")
            q.add_argument("--request", required=True, help="Original motion-request JSON")
        if name == "timeline-read": q.add_argument("--sequence")
        if name == "preview-frame": q.add_argument("--frame", type=int, required=True)
        if name == "storyboard":
            q.add_argument("--panels", help="Optional authored moments JSON; structural coverage is always retained")
            q.add_argument("--reuse", help="Previous board folder in the project. Verify and copy matching pictures into the new board.")
        if name == "job-start": q.add_argument("--request", required=True)
        if name in ("job-status", "job-cancel", "job-resume", "job-worker"): q.add_argument("--job", required=True)
        if name == "plan-cuts":
            q.add_argument("--sequence", required=True); q.add_argument("--silences", required=True, help="analysis.json from analyze, or a JSON list of {start,end} source seconds")
            q.add_argument("--asset", help="The asset the silences belong to, when the sequence uses several")
            q.add_argument("--pre-pad", type=int, help="Frames kept before the next word (default 0.1 s: 3, or 6 at 60 fps)")
            q.add_argument("--post-pad", type=int, help="Frames kept after the last sound (default 0.2 s: 6, or 12 at 60 fps)")
            q.add_argument("--min-cut", type=int, help="Shorter silences stay (default 0.2 s: 6, or 12 at 60 fps)")
            q.add_argument("--ops-out", required=True, help="New project-relative path for the operations to review and apply")
        if name == "plan-assembly":
            q.add_argument("--spec", required=True, help="Assembly list JSON: shots by asset and source seconds, in order, with audio")
            q.add_argument("--ops-out", required=True, help="New project-relative path for the operations to review and apply")
        if name == "beats":
            q.add_argument("--fps", help="Rational num/den for beat frame numbers")
            q.add_argument("--bpm", type=float, help="Known tempo (from the artist or the project file); only the phase is detected")
            q.add_argument("--accents", action="store_true", help="Add the low-band (kick) strength of every beat")
            q.add_argument("--click", help="New project-relative WAV: the song with a click on every steady-grid beat, to check by ear")
            q.add_argument("--accent-every", type=int, help="Louder click every N beats (default: on the detected bar lines)")
            q.add_argument("--downbeat", type=int, help="Index of the beat the louder clicks count from (default: the first bar line)")
            q.add_argument("--beats-per-bar", type=int, choices=range(2, 13), metavar="2-12", help="Known bar length; detected as 3 or 4 otherwise")
            q.add_argument("--downbeat-at", type=float, help="Seconds of any beat one you can hear; replaces the detected bar lines")
        if name == "backtime-music":
            q.add_argument("--sequence", required=True)
            q.add_argument("--ops-out", required=True, help="New project-relative path for the operation to review and apply")
            q.add_argument("--end-frame", type=int, help="Timeline frame the track's ending lands on (default: the sequence end)")
            q.add_argument("--start-frame", type=int, default=0, help="Earliest frame the music may start")
            q.add_argument("--land-at", type=float, help="Moment of the track (seconds) to land on --end-frame, such as the final hit; default its audible end")
            q.add_argument("--beats", help="Beat grid JSON from `beats` for this asset: the entry moves to a beat")
            q.add_argument("--fade-in-frames", type=int, help="Gain ramp on the cut entry (default: 3 frames on a beat, 0.5 s otherwise)")
            q.add_argument("--id", default="music", help="Replace the audio event with this ID and its fitted music joins")
            q.add_argument("--gain-db", type=float, default=0.0)
            q.add_argument("--threshold-db", type=float, default=-50.0, help="Level that counts as sound when finding the ending")
        if name == "fit-music":
            q.add_argument("--sequence", required=True)
            q.add_argument("--ops-out", required=True, help="New project-relative path for the operation to review and apply")
            q.add_argument("--beats", required=True, help="Music map JSON from `beats` for this asset")
            q.add_argument("--start-frame", type=int, default=0, help="Frame the music starts on")
            q.add_argument("--end-frame", type=int, help="Frame the song's own ending lands on (default: the sequence end)")
            q.add_argument("--stretch", type=float, default=2.0, metavar="PERCENT", help="Most the speed may change, 0 to 4 percent; the pitch moves with it (default 2)")
            q.add_argument("--max-joins", type=int, default=6)
            q.add_argument("--id", default="music", help="Replace the audio event with this ID and its fitted music joins. The pieces are ID, ID-2, ID-3...")
            q.add_argument("--gain-db", type=float, default=0.0)
            q.add_argument("--threshold-db", type=float, default=-50.0, help="Level that counts as sound when finding the ending")
            q.add_argument("--joins-out", help="New project-relative WAV: every join with four seconds around it, to check by ear")
        if name == "qa-frames":
            q.add_argument("--bundle", required=True)
            q.add_argument("--every", type=float, default=0.5, help="Grid spacing over the whole film, seconds")
            q.add_argument("--window", type=float, default=0.5, help="Seconds before and after each cut and transition with every frame")
            q.add_argument("--step", type=int, default=1, help="Frame step inside a window (1 = every frame)")
            q.add_argument("--max-memory-mb", type=int, help="Memory the extraction may use (default: half the available memory, at most 1024 MB)")
        if name == "task-result":
            q.add_argument("--bundle", required=True); q.add_argument("--out", required=True, help="New project-relative path for the framecore-task-result/1 JSON")
            q.add_argument("--request", help="The framecore-task-request/1 the caller sent; the result answers it"); q.add_argument("--host")
        if name == "review": q.add_argument("--evidence", required=True, help="Authored review JSON, with reviewer, scope, observations and outcome")
    args = p.parse_args(argv)
    try:
        if args.command == "capabilities":
            result = capabilities()
        elif args.command == "effects":
            from fc_effects import catalogue_info, check_fixtures
            result = check_fixtures() if args.check else catalogue_info()
        elif args.command == "init":
            result = project_init(args.project, args.id, read_json(args.brief) if args.brief else {})
        else:
            path = project_file(args.project)
            require(not path.is_symlink() and path.parent.resolve() == path.parent, "Project path contains a symlink")
            root, project = path.parent, read_json(path)
            cmd = args.command
            # Compilation and export check every source before using media. Keep the independent
            # post-render / pre-publication check, even if file sizes and timestamps have not changed.
            job = cmd.startswith("job-")
            checks_sources = cmd in ("compile", "preview-frame", "storyboard", "check-legibility", "export") or (cmd == "render" and not args.estimate)
            validate(project, None if job else root, not job and not checks_sources)
            if cmd != "ingest" and getattr(args, "asset", None) not in (None, "all", *project["assets"]):
                raise FrameCutError("invalid_input", f"No asset {args.asset!r} in this project; it has: {', '.join(project['assets']) or 'none yet, add one with ingest'}")
            if cmd == "validate": result = {"status": "PASS", "revision": project["revision"], "project_hash": fingerprint(project)}
            elif cmd == "ingest":
                result = ingest_sources(path, project, args)
            elif cmd == "analyze":
                require(1 <= args.max_seconds <= 21600 and 1 <= args.thumbnails <= 64, "Analysis bounds invalid")
                if args.asset == "all" and "all" not in project["assets"]:
                    result = analyze_all(root, project, args.out, args.max_seconds, args.thumbnails)
                else:
                    require(args.asset in project["assets"], f"Unknown asset: {args.asset}")
                    result = analysis_summary(inspect_media(root, project["assets"][args.asset], confined_output(root, args.out), args.max_seconds, args.thumbnails,
                                                            cache_project=project["id"]), args.out)
            elif cmd in ("import-transcript", "transcribe"):
                asset = project["assets"][args.asset]
                if cmd == "import-transcript":
                    from fc_media import fit_recogniser_words
                    data = read_json(args.transcript)
                    require(isinstance(data, dict), "Transcript must be an object")
                    if data.get("timing") == "asr_word":
                        data = fit_recogniser_words(confined(root, asset["path"], True), asset, data)
                analysis = (transcript_import(asset, data) if cmd == "import-transcript" else
                            transcribe(root, asset, args.python, args.model, args.language, word_times=args.word_times,
                                       cache_project=None if args.no_cache else project["id"]))
                project["analyses"][args.asset] = analysis
                result = commit_revision(path, project, args.base_revision, cmd)
            elif cmd == "align-words":
                from fc_media import align_words
                analysis = project["analyses"].get(args.asset)
                aligned = align_words(root, project["assets"][args.asset], analysis, args.python, args.align_model, args.min_score, args.timeout)
                updated = {k: v for k, v in analysis.items() if k != "fingerprint"}
                updated.update(words=aligned["words"], timing="aligned", word_alignment=aligned["report"],
                               limitations=[*[x for x in analysis.get("limitations", []) if "Token word timestamps are estimates" not in x],
                                            "Word boundaries from CTC forced alignment; words in word_alignment.kept_recogniser_times keep their recogniser times."])
                updated["fingerprint"] = fingerprint(updated)
                project["analyses"][args.asset] = updated
                saved = commit_revision(path, project, args.base_revision, "align word boundaries to speech")
                result = {**aligned["report"], "revision": saved["revision"]}
            elif cmd == "align-script":
                from fc_align import align_script
                analysis = project["analyses"].get(args.asset)
                require(analysis and any(w.get("start") is not None for w in analysis.get("words", [])),
                        "align-script needs word timing: import a transcript with word times or transcribe with --word-times first")
                require(0 < args.min_match <= 1, "--min-match must be between 0 and 1")
                script_path = Path(args.script)
                require(script_path.is_file() and script_path.stat().st_size <= 1024 * 1024, "The script must be a UTF-8 text file of at most 1 MiB")
                aligned = align_script(analysis["words"], script_path.read_text(encoding="utf-8"), args.min_match)
                updated = {k: v for k, v in analysis.items() if k != "fingerprint"}
                updated.update(words=aligned["words"], segments=[], timing="aligned", alignment=aligned["report"],
                               limitations=[*analysis.get("limitations", []), "Spelling comes from the supplied script and timing from the heard words; interpolated words are estimates."])
                updated["fingerprint"] = fingerprint(updated)
                project["analyses"][args.asset] = updated
                saved = commit_revision(path, project, args.base_revision, "align script to speech")
                result = {**aligned["report"], "revision": saved["revision"]}
            elif cmd == "propose": result = propose(project, args.asset)
            elif cmd == "read-speech":
                from fc_speech import read_speech, sheet
                require(args.asset in project["assets"], f"Unknown asset: {args.asset}")
                reading = read_speech(project["analyses"].get(args.asset, {}))
                text_out = str(Path(args.out).with_suffix(".txt"))
                require(text_out != args.out, "--out is the JSON path; the readable .txt is written next to it")
                target = confined_output(root, text_out)
                atomic_json(confined_output(root, args.out), {**{k: v for k, v in reading.items() if k != "texts"}, "source_hash": project["assets"][args.asset]["sha256"]})
                target.write_text(sheet(reading), encoding="utf-8")
                if not reading["word_times"]:
                    next_step = "Read the phrases for context. For cuts by line, first transcribe --word-times or import checked word times."
                else:
                    choice = ("Where wording differs, check the surrounding speech for corrections before picking a take."
                              if any(t["wording_differs"] for t in reading["takes"]) else
                              "Example clip " + json.dumps({"asset": args.asset, "lines": reading["sentences"][0]["id"]}) + ".")
                    next_step = (f"Read the whole sheet. {choice} Use plan-assembly --spec with the chosen line IDs. "
                                 "Keep meaningful pauses. Use tighten only on a passage that drags, then run check-speech.")
                result = {"status": "read_the_sheet", "sheet": text_out, "path": args.out, "language": reading["language"], "lines": len(reading["sentences"]),
                          "unfinished": sum(s["unfinished"] for s in reading["sentences"]),
                          "takes": [{k: t[k] for k in ("id", "sentences", "wording_differs", "meaning_differs")} for t in reading["takes"]],
                          "fillers": len(reading["fillers"]), "fillers_with_clean_cut": sum(f["clean_cut"] for f in reading["fillers"]),
                          "habits": reading["habits"], "warnings": reading["warnings"], "next": next_step}
            elif cmd == "check-music":
                from fc_music import check_music
                result = check_music(project, args.sequence, read_json(confined(root, args.beats, True)))
                atomic_json(confined_output(root, args.out), result)
                result = {**{k: v for k, v in result.items() if k not in ("cuts", "shot_beats")}, "path": args.out}
            elif cmd == "sound-cues":
                from fc_sound import sound_cues
                result = sound_cues(project, args.sequence)
                atomic_json(confined_output(root, args.out), result)
                result = {**{k: v for k, v in result.items() if k not in ("moments", "speech")}, "moments": len(result["moments"]), "path": args.out}
            elif cmd == "check-edit":
                from fc_craft import check_edit
                target = confined_output(root, args.sheet) if args.sheet else None
                require(target is None or (target.suffix.lower() in (".jpg", ".jpeg", ".png") and not target.exists()), "--sheet needs a new .jpg or .png path")
                result = check_edit(project, args.sequence, args.format, root, target, args.python, args.analysis, args.intent)
                atomic_json(confined_output(root, args.out), result)
                result = {**{k: v for k, v in result.items() if k not in ("joins", "shot_seconds")}, "path": args.out}
            elif cmd == "plan-reframe":
                from fc_reframe import plan_reframe
                target = confined_output(root, args.sheet)
                require(target.suffix.lower() in (".jpg", ".jpeg", ".png") and not target.exists(), "--sheet needs a new .jpg or .png path")
                fixed = {}
                for item in args.fix:
                    name, _, value = item.partition("=")
                    try:
                        fixed[name] = [float(v) for v in value.split(":")]
                    except ValueError:
                        fixed[name] = []
                    require(1 <= len(fixed[name]) <= 2, "--fix needs CLIP=CENTRE or CLIP=START:END")
                result = plan_reframe(project, args.deliverable, root, fixed, target, python=args.python)
                atomic_json(confined_output(root, args.out), result)
                atomic_json(confined_output(root, args.ops_out), result["operations"])
                result = {**{k: v for k, v in result.items() if k != "operations"}, "path": args.out, "operations_path": args.ops_out, "sheet": args.sheet}
            elif cmd == "read-edit":
                from fc_readback import read_edit
                target, operations = confined_output(root, args.out), confined_output(root, args.ops_out)
                result = read_edit(project, root, args.sequence, args.file, args.new_name, args.deliverable, args.only)
                atomic_json(target, result)
                atomic_json(operations, result["operations"])
                result = {**{k: v for k, v in result.items() if k != "operations"}, "path": args.out, "operations_path": args.ops_out}
            elif cmd == "plan-mask":
                from fc_mask import plan_mask
                on = args.on
                if on not in ("face", "faces"):
                    try:
                        on = [float(v) for v in args.on.split(",")]
                    except ValueError:
                        on = []
                    require(len(on) == 4, "--on is faces, face or x,y,width,height")
                params = {}
                for pair in args.param:
                    key, _, value = pair.partition("=")
                    try:
                        params[key] = float(value)
                    except ValueError:
                        raise FrameCutError("invalid_input", f"--param {pair}: write NAME=NUMBER") from None
                target, operations = confined_output(root, args.out), confined_output(root, args.ops_out)
                sheet = confined_output(root, args.sheet) if args.sheet else None
                require(sheet is None or sheet.suffix.lower() in (".jpg", ".jpeg", ".png") and not sheet.exists(), "--sheet needs a new .jpg or .png path")
                action = "add" if args.add else "retry" if args.retry is not None else "replace" if args.replace is not None else "auto"
                result = plan_mask(project, args.sequence, args.clip, root, confined_output(root, args.folder), on, args.effect, params, args.at, args.shape, args.feather, args.outside,
                                   not args.stay, args.python, sheet, action=action, target_id=args.retry or args.replace, target_revision=args.target_revision)
                atomic_json(target, result)
                atomic_json(operations, result["operations"])
                result = {**{k: v for k, v in result.items() if k != "operations"}, "path": args.out, "operations_path": args.ops_out, "sheet": args.sheet}
            elif cmd == "plan-steady":
                from fc_steady import plan_steady
                result = plan_steady(project, args.sequence, root, confined_output(root, args.folder), [c.strip() for c in args.clips.split(",") if c.strip()] if args.clips else None,
                                     args.mode, args.seconds, args.most, args.python)
                atomic_json(confined_output(root, args.out), result)
                atomic_json(confined_output(root, args.ops_out), result["operations"])
                result = {**{k: v for k, v in result.items() if k != "operations"}, "path": args.out, "operations_path": args.ops_out}
            elif cmd == "plan-punch-in":
                from fc_punch import plan_punch_in
                target = confined_output(root, args.sheet)
                require(target.suffix.lower() in (".jpg", ".jpeg", ".png") and not target.exists(), "--sheet needs a new .jpg or .png path")
                result = plan_punch_in(project, args.deliverable, root, args.size, [s.strip() for s in args.tight.split(",") if s.strip()] if args.tight else None, target, python=args.python)
                atomic_json(confined_output(root, args.out), result)
                atomic_json(confined_output(root, args.ops_out), result["operations"])
                result = {**{k: v for k, v in result.items() if k != "operations"}, "path": args.out, "operations_path": args.ops_out, "sheet": args.sheet if target.is_file() else None}
            elif cmd == "sync-recordings":
                from fc_sync import sync
                result = sync(project, args.to, [s.strip() for s in args.assets.split(",") if s.strip()], root)
                atomic_json(confined_output(root, args.out), result)
                result["path"] = args.out
            elif cmd == "plan-cameras":
                from fc_sync import by_speaker, plan_cameras
                require(all(s.count("=") == 1 for s in args.show) and (args.show or args.sound or args.by_speaker), "Use --show CLIP=CAMERA, --by-speaker, --sound RECORDING, or several of them")
                synced = read_json(confined(root, args.sync, True))
                found, report = by_speaker(project, args.sequence, synced, root, args.python) if args.by_speaker else ({}, None)
                result = plan_cameras(project, args.sequence, synced, {**found, **dict(s.split("=") for s in args.show)}, args.sound)
                if report is not None:
                    result["speakers"] = report
                require(result["operations"], "Nothing would change")
                atomic_json(confined_output(root, args.out), {k: v for k, v in result.items() if k != "operations"})
                atomic_json(confined_output(root, args.ops_out), result["operations"])
                result = {**{k: v for k, v in result.items() if k != "operations"}, "path": args.out, "operations_path": args.ops_out}
            elif cmd == "camera-colour":
                from fc_camera import plan_colour
                target = confined_output(root, args.sheet)
                require(target.suffix.lower() in (".jpg", ".jpeg", ".png") and not target.exists(), "--sheet needs a new .jpg or .png path")
                result = plan_colour(project, [s.strip() for s in args.assets.split(",") if s.strip()], root, target, args.profile, args.exposure, args.lut, args.range)
                atomic_json(confined_output(root, args.out), {k: v for k, v in result.items() if k != "operations"})
                atomic_json(confined_output(root, args.ops_out), result["operations"])
                result = {**{k: v for k, v in result.items() if k != "operations"}, "path": args.out, "operations_path": args.ops_out, "sheet": args.sheet}
            elif cmd == "clean-voice":
                from fc_voice import clean_voice
                result = clean_voice(project, args.asset, root, confined_output(root, args.voice), confined_output(root, args.sample) if args.sample else None,
                                     args.strength, args.level, not args.keep_tone, args.channel, args.python,
                                     backing=args.backing, backing_at=args.backing_at)
                atomic_json(confined_output(root, args.out), {k: v for k, v in result.items() if k != "operations"})
                if result["operations"]:
                    atomic_json(confined_output(root, args.ops_out), result["operations"])
                result = {**{k: v for k, v in result.items() if k != "operations"}, "path": args.out, "operations_path": args.ops_out if result["operations"] else None}
            elif cmd == "compare-takes":
                from fc_takes import compare_takes
                target = confined_output(root, args.sheet)
                require(target.suffix.lower() in (".jpg", ".jpeg", ".png") and not target.exists(), "--sheet needs a new .jpg or .png path")
                result = compare_takes(project, args.asset, root, [s.strip() for s in args.takes.split(",") if s.strip()] if args.takes else None, target, python=args.python)
                atomic_json(confined_output(root, args.out), result)
                result = {**result, "path": args.out, "sheet": args.sheet}
            elif cmd == "log-shots":
                from fc_shotlog import to_describe, write_notes
                analyses = {}
                for name, asset in project["assets"].items():
                    saved = confined(root, f"{args.analysis}/{name}/analysis.json")
                    if asset["kind"] == "video" and saved.is_file():
                        data = read_json(saved)
                        if data["source_hash"] == asset["sha256"]:
                            analyses[name] = {**data, "out": f"{args.analysis}/{name}"}
                require(analyses, f"No analysis of these recordings in {args.analysis}; run `analyze --asset all --out {args.analysis}` first")
                target = confined(root, args.log)
                log = read_json(target) if target.is_file() else None
                if args.notes:
                    log = write_notes(project, analyses, read_json(confined(root, args.notes, True)), log)
                    atomic_json(target, log, overwrite=True)
                todo = to_describe(project, analyses, log)
                result = {"log": args.log, "written": bool(args.notes), "notes": sum(len(a["notes"]) for a in (log or {}).get("assets", {}).values()),
                          "to_describe": todo[:200], "left": len(todo)}
            elif cmd == "find-shots":
                from fc_shotlog import find_shots
                require(1 <= args.limit <= 200, "--limit is 1 to 200")
                require(args.asset is None or args.asset in project["assets"], f"Unknown asset: {args.asset}")
                target = confined(root, args.log)
                require(target.is_file(), f"No shot log at {args.log}; write one with log-shots")
                sheet = confined_output(root, args.sheet) if args.sheet else None
                require(sheet is None or sheet.suffix.lower() in (".jpg", ".jpeg") and not sheet.exists(), "--sheet needs a new .jpg path")
                result = find_shots(project, read_json(target), args.query, args.limit, args.asset, args.unused)
                if sheet and result["shots"]:
                    from fc_shots import found_sheet
                    found_sheet(project, root, result["shots"], sheet)
                    result["sheet"] = args.sheet
            elif cmd == "check-legibility":
                from fc_legibility import check_legibility
                target = confined_output(root, args.sheet) if args.sheet else None
                require(target is None or (target.suffix.lower() in (".jpg", ".jpeg", ".png") and not target.exists()), "--sheet needs a new .jpg or .png path")
                result = check_legibility(project, root, args.deliverable, target, python=args.python)
                atomic_json(confined_output(root, args.out), result)
                result = {**result, "path": args.out}
            elif cmd == "check-colour":
                from fc_colour import check_colour
                target = confined_output(root, args.sheet) if args.sheet else None
                require(target is None or (target.suffix.lower() in (".jpg", ".jpeg", ".png") and not target.exists()), "--sheet needs a new .jpg or .png path")
                require(args.match or not (args.ops_out or args.shots), "--ops-out and --shots need --match")
                result = check_colour(project, args.sequence, root, args.match, [s.strip() for s in args.shots.split(",") if s.strip()] if args.shots else None, target)
                atomic_json(confined_output(root, args.out), result)
                if args.ops_out:
                    atomic_json(confined_output(root, args.ops_out), result["operations"])
                result = {**{k: v for k, v in result.items() if k not in ("shots", "operations")}, "path": args.out, **({"operations_path": args.ops_out} if args.ops_out else {})}
            elif cmd == "compare-edits":
                from fc_alternatives import compare_edits
                result = compare_edits(project, [s.strip() for s in args.sequences.split(",") if s.strip()])
                atomic_json(confined_output(root, args.out), result)
                result = {**result, "path": args.out}
            elif cmd == "blind-pack":
                from fc_alternatives import blind_pack
                result = blind_pack(project, root, read_json(confined(root, args.items, True)), args.out)
            elif cmd == "blind-result":
                from fc_alternatives import blind_result
                result = blind_result(read_json(confined(root, args.pack + "/key.json", True)), [read_json(confined(root, b, True)) for b in args.ballot])
                atomic_json(confined_output(root, args.out), result)
                result = {**result, "path": args.out}
            elif cmd == "check-speech":
                from fc_speech import check_speech
                result = check_speech(project, args.sequence)
                from fc_heard import voice_at_cuts
                voice, unjudged = voice_at_cuts(project, root, args.sequence, cache_project=None if args.no_cache else project["id"])
                result["findings"] = sorted([*result["findings"], *voice], key=lambda f: f["at_seconds"])
                result["voice_not_judged"] = unjudged       # music or noise under the voice: the level says nothing there
                if voice:
                    result["status"] = "read_the_findings"
                atomic_json(confined_output(root, args.out), result)
                result = {**result, "path": args.out}
            elif cmd == "check-heard":
                from fc_heard import check_heard
                result = check_heard(project, root, args.bundle, args.python, args.model, args.language, cache=not args.no_cache)
                atomic_json(confined_output(root, args.out), result)
                result = {**result, "path": args.out}
            elif cmd == "plan-cuts":
                from fc_editor import plan_silence_cuts
                data = read_json(confined(root, args.silences, True))
                plan = plan_silence_cuts(project, args.sequence, data, args.asset, args.pre_pad, args.post_pad, args.min_cut)
                atomic_json(confined_output(root, args.ops_out), plan["operations"])
                atomic_json(confined_output(root, args.out), plan)
                result = {k: plan[k] for k in ("status", "removed_frames", "removed_seconds", "skipped") if k in plan}
                result.update(cuts=len(plan["cuts"]), plan=args.out, ops=args.ops_out,
                              next=dry_run_command(path, project["revision"], args.ops_out, "trim selected pauses")
                              if plan["operations"] else "Nothing to apply. Check the skipped pauses and keep the current cut.")
            elif cmd == "plan-assembly":
                from fc_assembly import plan_assembly
                spec = read_json(args.spec)
                music = spec.get("music") if isinstance(spec, dict) else None
                grid = read_json(confined(root, music["beats"], True)) if isinstance(music, dict) and isinstance(music.get("beats"), str) else None
                plan = plan_assembly(project, spec, grid)
                atomic_json(confined_output(root, args.ops_out), plan["operations"])
                atomic_json(confined_output(root, args.out), plan)
                result = {k: plan[k] for k in ("status", "sequence", "fps", "base_revision", "duration_frames", "duration_seconds", "warnings")}
                if "fps_choice" in plan:
                    result["fps_choice"] = {k: plan["fps_choice"][k] for k in ("sentence", "alternatives")}
                if "cutaways" in plan:
                    result["cutaways"] = len(plan["cutaways"])
                result.update(shots=len(plan["shots"]), audio=len(plan["audio"]), dry_run=plan["dry_run"]["status"], plan=args.out, ops=args.ops_out,
                              next=dry_run_command(path, project["revision"], args.ops_out, "assembly"))
            elif cmd == "beats":
                from fc_editor import beat_grid
                from fc_music import music_source, music_track
                asset = project["assets"][args.asset]
                require(asset["probe"].get("has_audio"), "This asset has no audio stream")
                with music_source(root, asset) as source:
                    grid = beat_grid(source, Fraction(args.fps) if args.fps else None, bpm=args.bpm, accents=args.accents,
                                     beats_per_bar=args.beats_per_bar, downbeat=args.downbeat_at)
                    grid.update(source_hash=asset["sha256"], **music_track(asset))
                    if grid["analyzed_seconds"] + .1 < asset["probe"]["duration"]:
                        grid["warnings"].append(f"partial_map: beats cover only the first {grid['analyzed_seconds']:g} s of this recording. Check the rest by ear.")
                    if args.click:
                        from fc_editor import write_click
                        require(grid["beats"], "No beats to click: the song has no steady pulse; supply --bpm")
                        bars, meter = grid["bars"], grid["meter"] or {}
                        known = bars and meter.get("confidence") != "uncertain"
                        every = args.accent_every or (meter["beats_per_bar"] if known else None)
                        grid["click"] = write_click(source, confined_output(root, args.click), grid["beats"], grid["analyzed_seconds"],
                                                    every, args.downbeat if args.downbeat is not None else bars[0]["beat"] if known else 0)
                        grid["click"]["path"] = args.click
                atomic_json(confined_output(root, args.out), grid)
                result = {k: grid[k] for k in ("status", "bpm", "confidence", "analyzed_seconds")}
                result.update({k: grid[k] for k in ("bpm_precise", "warnings") if k in grid})
                result.update(tempo=grid["tempo"]["kind"], pulse=grid["pulse"], bars=len(grid["bars"]), meter=grid["meter"],
                              sections=[{k: s[k] for k in ("letter", "start", "end", "bars", "energy", "enters", "builds")} for s in grid["sections"]])
                if "drift" in grid:
                    result["drift_max_ms"] = grid["drift"]["max_ms"]
                if "accents" in grid:
                    result["strong_beats"] = len(grid["accents"]["strong"])
                result.update(beats=len(grid["beats"]), path=args.out, click=args.click)
            elif cmd == "fit-music":
                from fc_editor import music_end
                from fc_music import music_source, same_track
                from fc_fit import plan_fit, write_joins
                asset = project["assets"][args.asset]
                require(asset["probe"].get("has_audio"), "This asset has no audio stream")
                require(-90 <= args.threshold_db <= -20, "--threshold-db must be -90..-20")
                grid = read_json(confined(root, args.beats, True))
                require(same_track(asset, grid), "The beat grid belongs to another audio file or track. Run beats on the selected sound.", "stale_source")
                ending = music_end(root, asset, args.threshold_db)
                source = music_source(root, asset, grid.get("analyzed_seconds", 900) + 1)
                plan = plan_fit(project, args.sequence, args.asset, source, ending, grid, args.start_frame, args.end_frame,
                                args.stretch, args.max_joins, args.id, args.gain_db)
                if args.joins_out and plan["joins"]:
                    from fc_render import Cache
                    places = write_joins(root, project, plan, Cache(root, project["id"], {}, 600), confined_output(root, args.joins_out))
                    plan["joins_file"] = {"path": args.joins_out, "joins_at_seconds": places}
                atomic_json(confined_output(root, args.ops_out), plan["operations"])
                atomic_json(confined_output(root, args.out), plan)
                result = {k: plan[k] for k in ("status", "song_seconds", "wanted_seconds", "joins", "speed_percent", "ends_early_seconds", "clean_lengths_seconds", "warnings", "joins_file", "replaced") if k in plan}
                if "joins_file" in plan:
                    review = f"Play {args.joins_out} and check each join for a doubled beat or a broken word."
                elif plan["joins"]:
                    review = "Listen at each join time. To hear the joins together, repeat with --joins-out and fresh output paths."
                else:
                    review = "No joins to audition. Check the pitch and listen to the last note against the picture."
                result.update(plan=args.out, ops=args.ops_out, next=dry_run_command(path, project["revision"], args.ops_out, "fit music"),
                              review=review)
            elif cmd == "backtime-music":
                from fc_editor import music_end, plan_music_backtime
                from fc_music import same_track
                asset = project["assets"][args.asset]
                require(asset["probe"].get("has_audio"), "This asset has no audio stream")
                require(-90 <= args.threshold_db <= -20, "--threshold-db must be -90..-20")
                grid = None
                if args.beats:
                    grid = read_json(confined(root, args.beats, True))
                    require(same_track(asset, grid), "The beat grid belongs to another audio file or track. Run beats on the selected sound.", "stale_source")
                ending = music_end(root, asset, args.threshold_db)
                plan = plan_music_backtime(project, args.sequence, args.asset, ending, args.end_frame, args.start_frame, args.land_at, grid,
                                           args.fade_in_frames, args.id, args.gain_db)
                atomic_json(confined_output(root, args.ops_out), plan["operations"])
                atomic_json(confined_output(root, args.out), plan)
                result = {k: plan[k] for k in ("status", "entry_frame", "landing_frame", "head_cut_seconds", "entry_beat_seconds", "fade_in_frames", "warnings")}
                if "replaced" in plan:
                    result["replaced"] = plan["replaced"]
                result.update(plan=args.out, ops=args.ops_out, next=dry_run_command(path, project["revision"], args.ops_out, "backtime music"),
                              review="Listen to the entry and the ending.")
            elif cmd == "qa-frames":
                from fc_qa import qa_frames
                require(args.max_memory_mb is None or 64 <= args.max_memory_mb <= 65536, "--max-memory-mb must be 64..65536")
                result = qa_frames(project, root, args.bundle, args.out, args.every, args.window, args.step, max_memory_mb=args.max_memory_mb)
            elif cmd == "apply":
                require(project["revision"] == args.base_revision, "Project revision changed", "stale_revision")
                candidate, invalidated = apply_operations(project, read_json(args.ops))
                from fc_edit import change_impact
                impact = change_impact(project, candidate)
                saved = candidate if args.dry_run else commit_revision(path, candidate, args.base_revision, args.reason)
                result = {"status": "dry_run" if args.dry_run else "revised", "revision": saved["revision"], "invalidated": invalidated, "analysis_preserved": True, "impact": impact}
            elif cmd == "undo":
                previous = read_json(confined(root, f".framecut/{project['id']}/history/r{args.revision}.json", True))
                previous["locks"] = copy.deepcopy(project.get("locks", []))
                result = commit_revision(path, previous, args.base_revision, f"restore content of revision {args.revision}; current locks still apply")
            elif cmd == "compile":
                plan = compile_project(project, root, args.deliverable)
                atomic_json(confined_output(root, args.out), plan)
                result = {"status": "compiled", "path": args.out, "warnings": plan["warnings"]}
            elif cmd == "render":
                require((args.timeout is None or 1 <= args.timeout <= 43200) and (args.max_disk_mb is None or 64 <= args.max_disk_mb <= 1048576), "Render resource limits invalid")
                from fc_render import estimate_render_time, render_preflight
                deliverable = next((d for d in project["deliverables"] if d["id"] == args.deliverable), None)
                require(deliverable is not None, "Unknown deliverable")
                sequence = next(s for s in project["sequences"] if s["id"] == deliverable["sequence"])
                estimate = estimate_render_time(sequence, deliverable, args.mode, project["assets"])
                if args.estimate:
                    result = {"status": "estimate", "mode": args.mode, **estimate}
                elif estimate["background_job_recommended"] and not args.foreground:
                    # A long render runs as a durable job, so a host's command time limit cannot kill it half-way.
                    render_preflight(project, root, args.deliverable, args.out, args.mode, args.max_disk_mb)
                    request = {"kind": "render", "deliverable": args.deliverable, "out": args.out, "mode": args.mode, **({"max_disk_mb": args.max_disk_mb} if args.max_disk_mb is not None else {})}
                    if args.timeout:
                        request["timeout"] = args.timeout
                    from fc_jobs import start as start_job
                    state = start_job(path, request)
                    result = {"status": "job_started", "job": state["id"], "estimate": estimate,
                              "reason": f"About {estimate['typical_seconds']} s of typical render time, so it runs as a background job.",
                              "next": f"job-status {path} --job {state['id']} every minute or two until completed; job-cancel stops it, job-resume continues a stopped one"}
                else:
                    result = render(project, root, args.deliverable, args.out, args.mode, args.timeout, args.max_disk_mb)
            elif cmd == "timeline-read":
                from fc_edit import timeline_read
                result = timeline_read(project, args.sequence)
            elif cmd == "preview-frame":
                from fc_board import preview_frame
                result = preview_frame(project, root, args.deliverable, args.frame, args.out)
            elif cmd == "storyboard":
                from fc_board import storyboard
                result = storyboard(project, root, args.deliverable, args.out, read_json(args.panels) if args.panels else None, reuse=args.reuse)
            elif cmd.startswith("job-"):
                from fc_jobs import start, status, cancel, resume, worker
                if cmd == "job-start": result = start(path, read_json(args.request))
                elif cmd == "job-status": result = status(root, project["id"], args.job)
                elif cmd == "job-cancel": result = cancel(root, project["id"], args.job)
                elif cmd == "job-resume": result = resume(path, args.job)
                else: result = worker(path, args.job)
            elif cmd == "verify": result = verify_delivery(project, root, args.bundle)
            elif cmd == "task-result":
                from fc_result import task_result
                result = task_result(project, root, args.bundle, read_json(args.request) if args.request else None, args.host)
                atomic_json(confined_output(root, args.out), result)
                result = {"status": result["status"], "path": args.out, "outputs": len(result["outputs"]), "unexecuted_checks": result["unexecuted_checks"]}
            elif cmd == "export": result = export_edit(project, root, args.sequence, args.out, args.otio, args.deliverable, args.media_root)
            elif cmd == "motion-request":
                d = next(x for x in project["deliverables"] if x["id"] == args.deliverable)
                seq = next(x for x in project["sequences"] if x["id"] == d["sequence"])
                result = motion_request(project, seq, read_json(args.event), d)
                atomic_json(confined_output(root, args.out), result)
            elif cmd == "attach-motion":
                project["assets"][args.asset]["motion_contract"] = bind_motion(project, root, args.asset, args.contract, Fraction(args.fps), read_json(args.request))
                result = commit_revision(path, project, args.base_revision, "bind local motion contract")
            elif cmd == "review":
                verified = verify_delivery(project, root, args.bundle)
                evidence = validate_review(read_json(args.evidence))
                result = {"project_hash": fingerprint(project), "project_revision": project["revision"], "technical": verified["status"], "evidence": evidence,
                          "video_hash": file_hash(confined(root, args.bundle + "/video.mp4", True))}
                latest = confined(root, args.bundle + "/review-evidence.json")
                if latest.exists():
                    previous = read_json(latest)
                    archived = confined(root, args.bundle + "/review/history/" + fingerprint(previous) + ".json")
                    if not archived.exists(): atomic_json(archived, previous)
                atomic_json(latest, result, overwrite=True)
            else: raise FrameCutError("unsupported_operation", cmd)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    except KeyboardInterrupt:
        print(json.dumps({"status": "error", "error": {"code": "cancelled", "message": "Interrupted; no final was published. A render lock left by a killed process is reclaimed by the next render."}}), file=sys.stderr)
        return 130
    except (FrameCutError, OSError, ValueError, KeyError, TypeError, StopIteration, ZeroDivisionError, AttributeError, RecursionError, IndexError) as error:
        # Internal failures keep the typed shape; the exception name says where to look when the message is empty.
        known = isinstance(error, FrameCutError)
        message = str(error) or type(error).__name__
        print(json.dumps({"status": "error", "error": {"code": getattr(error, "code", "invalid_input" if known or isinstance(error, (OSError, ValueError, KeyError, TypeError)) else "internal_error"),
                                                       "message": message if known else f"{type(error).__name__}: {message}"}}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
