"""Bounded local media inspection and optional, explicitly supplied ASR runtime."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from array import array
from base64 import b64decode, b64encode
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from fc_core import (FrameCutError, VERSION, plugin_version, atomic_json, confined, file_hash, fingerprint,
                     identifier, number, read_json, require, source_clock)

import fc_shots


# A step that reports no progress for this long is hung, however much of its time budget is left (2026-12-14, P0-2):
# long renders get a generous budget, and a hang is still caught within minutes instead of at the end of it.
STALL_SECONDS = 300


def progress_mark(path):
    """The last frame, output time and size FFmpeg wrote to its -progress file, or None before the first report."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 4096))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    marks = {}
    for key in ("frame", "out_time_us", "total_size"):
        found = re.findall(rf"^{key}=(\S+)$", tail, re.M)
        if found:
            marks[key] = found[-1]
    return tuple(sorted(marks.items())) or None


def run(argv, timeout=300, cwd=None, progress=None, stall=None, *, binary=False):
    """No shell or remote protocol inputs; kill the whole owned process group on timeout/cancel.

    With `progress` (an FFmpeg -progress file) and `stall` seconds, a child whose progress stops moving is stopped as
    `stalled` before its time budget runs out."""
    require(argv and all(isinstance(x, str) and "\x00" not in x for x in argv), "Invalid process arguments")
    executable = shutil.which(argv[0]) if not Path(argv[0]).is_absolute() else argv[0]
    require(executable is not None and Path(executable).is_file(), f"Missing executable: {Path(argv[0]).name}", "missing_capability")
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        proc = subprocess.Popen([str(executable), *argv[1:]], stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                cwd=cwd, start_new_session=(os.name == "posix"))
        try:
            from fc_jobs import checkpoint
            deadline = time.monotonic() + timeout
            mark, moved, looked = None, time.monotonic(), 0.0
            while proc.poll() is None:
                checkpoint()
                now = time.monotonic()
                if now >= deadline:
                    raise subprocess.TimeoutExpired(argv, timeout)
                if progress is not None and stall and now - looked >= 1:
                    looked, current = now, progress_mark(progress)
                    if current != mark:
                        mark, moved = current, now
                    elif now - moved >= stall:
                        where = dict(mark).get("frame", "none") if mark else "none"
                        raise FrameCutError("stalled", f"{Path(argv[0]).name} made no progress for {stall} s (last frame: {where}) "
                                            "and was stopped; no final was published. Check that the sources are readable and "
                                            "memory is free, then render again.")
                if stdout.tell() > 64 * 1024 * 1024 or stderr.tell() > 64 * 1024 * 1024:
                    raise FrameCutError("resource_limit", f"{Path(argv[0]).name} wrote more than 64 MiB of output and was stopped")
                try:
                    proc.wait(timeout=.2)
                except subprocess.TimeoutExpired:
                    pass
        except (subprocess.TimeoutExpired, KeyboardInterrupt, FrameCutError) as stopped:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            proc.wait()
            if isinstance(stopped, FrameCutError):
                raise
            if isinstance(stopped, KeyboardInterrupt):
                raise FrameCutError("cancelled", "Child cancelled; no final was published") from None
            reached = dict(progress_mark(progress) or ()).get("frame") if progress is not None else None
            raise FrameCutError("resource_limit", f"{Path(argv[0]).name} reached its {timeout} s step budget"
                                + (f" while still working (frame {reached})" if reached else "") + "; no final was published. "
                                "Render long films in the background (`render` starts a job by itself when its estimate is long; "
                                "`job-start` otherwise), or pass a larger --timeout.") from None
        require(stdout.tell() <= 64 * 1024 * 1024 and stderr.tell() <= 64 * 1024 * 1024,
                "Process evidence exceeds 64 MiB", "resource_limit")
        stdout.seek(0); stderr.seek(0)
        out, err = stdout.read(), stderr.read().decode("utf-8", "replace")
    if proc.returncode:
        raise FrameCutError("render_failed", f"{Path(argv[0]).name} exited {proc.returncode}: {err[-2000:]}")
    return (out if binary else out.decode("utf-8", "replace")), err


def ffmpeg(args, timeout=300, cwd=None, stall=STALL_SECONDS, *, loglevel="warning"):
    fd, progress = tempfile.mkstemp(prefix="framecut-progress-", suffix=".txt")
    os.close(fd)
    try:
        return run(["ffmpeg", "-hide_banner", "-nostdin", "-v", loglevel, "-progress", progress, "-threads", "2",
                    "-filter_threads", "1", "-filter_complex_threads", "1", *args], timeout, cwd, progress, stall)
    finally:
        Path(progress).unlink(missing_ok=True)


def probe(path, audio_index=None):
    path = Path(path).resolve()
    require(path.is_file() and path.stat().st_size <= 50 * 1024**3, "Missing file or source exceeds 50 GiB", "resource_limit")
    raw = json.loads(run(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-show_streams", "-show_format", "-of", "json", str(path)], 60)[0])
    streams = raw.get("streams", [])
    visual = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    tracks = [s for s in streams if s.get("codec_type") == "audio"]
    audio = next((s for s in tracks if audio_index is None or s["index"] == audio_index), None)
    require(audio_index is None or (type(audio_index) is int and audio), f"No audio stream at index {audio_index}")
    require(visual or audio, "No playable video or audio stream")
    main = visual or audio
    tb = Fraction(main.get("time_base", "1/1000"))
    duration = float(main.get("duration") or raw.get("format", {}).get("duration") or 0)
    image = bool(visual and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"))
    if image:
        duration = 86400
    require(duration > 0 and duration <= 864000, "Missing duration or source exceeds ten days", "resource_limit")
    start_pts = int(main.get("start_pts", round(float(main.get("start_time", 0)) / float(tb))))
    result = {"kind": "image" if image else "video" if visual else "audio", "duration": duration,
              "time_base": str(tb), "clock": {"num": tb.numerator, "den": tb.denominator}, "start_pts": start_pts,
              "has_audio": bool(audio), "audio_index": audio["index"] if audio else None,
              "video_index": visual["index"] if visual else None, "streams": streams,
              "format_start": raw.get("format", {}).get("start_time", "0"),
              "timestamp_policy": "decode relative to selected stream start; preserve source PTS, never use nominal source frame index"}
    if len(tracks) > 1 or audio_index is not None:
        result["audio_selection"] = "explicit" if audio_index is not None else "first_audio"
    if visual:
        require(0 < visual.get("width", 0) <= 16384 and 0 < visual.get("height", 0) <= 16384,
                "Source picture has no decodable size or exceeds 16K", "resource_limit")
        pix = visual.get("pix_fmt", "")
        result.update(width=visual["width"], height=visual["height"], fps=visual.get("avg_frame_rate", "0/0"),
                      nominal_fps=visual.get("r_frame_rate", "0/0"), sar=visual.get("sample_aspect_ratio", "1:1"),
                      rotation=next((s.get("rotation", 0) for s in visual.get("side_data_list", []) if "rotation" in s), int(visual.get("tags", {}).get("rotate", 0))),
                      has_alpha=("a" in pix and pix not in ("gray", "gray16le", "gray16be")) or pix in ("rgba", "bgra", "argb", "abgr", "pal8"),
                      color_transfer=visual.get("color_transfer", "unknown"), color_space=visual.get("color_space", "unknown"),
                      color_primaries=visual.get("color_primaries", "unknown"), pix_fmt=pix)
    return result


def ingest(root, relative, asset_id, rights="unknown", provenance="user-supplied", audio_index=None):
    identifier(asset_id)
    path = confined(root, relative, True)
    before = path.stat()
    p = probe(path, audio_index)
    digest = file_hash(path)
    after = path.stat()
    # The stored probe and hash must describe the same bytes.
    require((before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns), f"Source changed while it was ingested: {relative}", "stale_source")
    return {"path": relative, "sha256": digest, "kind": p["kind"], "probe": p,
            "rights": rights, "provenance": provenance}


LIBASS_MISSING = ("FFmpeg filter unavailable: ass (libass). This edit burns captions or titles into the picture; "
                  "install an FFmpeg build that lists the 'ass' filter (ffmpeg -hide_banner -filters), or turn burned "
                  "captions and titles off (SRT/VTT sidecars are still written). Edits without burned text render without libass.")
_FILTERS = {}


def ass_events(ass):
    """True when the ASS document draws anything; an empty document needs no libass pass."""
    return "\nDialogue:" in ass


def has_filter(name):
    """Cached FFmpeg filter probe for per-frame callers (storyboards)."""
    if name not in _FILTERS:
        try:
            listing = run(["ffmpeg", "-hide_banner", "-filters"], 10)[0]
        except FrameCutError:
            listing = ""
        _FILTERS[name] = bool(re.search(r"\s" + re.escape(name) + r"\s", listing))
    return _FILTERS[name]


def capabilities():
    result = {"engine": "FrameCut", "version": VERSION, "plugin_version": plugin_version(), "installs_performed": False, "tools": {}}
    for name in ("ffmpeg", "ffprobe"):
        try:
            out, _ = run([name, "-version"], 10)
            result["tools"][name] = {"status": "installed", "version": out.splitlines()[0]}
        except FrameCutError as e:
            result["tools"][name] = {"status": e.code}
    if result["tools"]["ffmpeg"]["status"] == "installed":
        filters = run(["ffmpeg", "-hide_banner", "-filters"], 10)[0]
        encoders = run(["ffmpeg", "-hide_banner", "-encoders"], 10)[0]
        result["filters"] = {k: bool(re.search(r"\s" + k + r"\s", filters)) for k in
                             ("ass", "overlay", "xfade", "loudnorm", "silencedetect", "select", "amix", "atempo")}
        result["h264_aac"] = all(re.search(r"\s" + k + r"\s", encoders) for k in ("libx264", "aac"))
        result["h264_aac"] = bool(result["h264_aac"])
    try:
        import PIL
        result["pillow"] = {"status": "installed", "version": PIL.__version__}
    except ImportError:
        result["pillow"] = {"status": "missing", "plan": "Install Pillow in the selected local Python environment before native transforms/storyboards."}
    import importlib.util
    result["faces"] = {"status": "installed"} if importlib.util.find_spec("onnxruntime") else {"status": "missing", "plan": "Optional: onnxruntime and numpy in this Python or a venv named with --python, for crops and captions that respect faces."}
    result["features"] = ["timeline-read", "transactional-edits", "preview-frame", "storyboard", "durable-jobs", "keyframes", "variant-framing", "freeze-frame", "speed-curve", "effect-catalogue", "transition-styles", "audio-micro-fades", "silence-cut-plan", "beat-grid", "shot-list", "contact-sheets", "speech-reading", "speech-check"]
    result["installation_policy"] = "Use the existing complete inventory and disclose its missing-tool plan; this probe installs nothing."
    return result


@lru_cache(maxsize=1)
def _level_tools():
    import fc_audio
    return fingerprint([sys.version, sys.byteorder, run(["ffmpeg", "-version"], 10)[0],
                        file_hash(fc_shots.__file__), file_hash(fc_audio.__file__), file_hash(__file__)])


def recording_levels(root, asset, seconds, cache_project=None, *, voice=False):
    """20 ms measurements of a verified recording. Only complete long takes can prime a later cut check."""
    from fc_voice import sound_of
    source, stream, onto_clock = sound_of(root, asset) if voice else (confined(root, asset["path"], True), asset["probe"]["audio_index"], [])
    origin = source_clock(asset)[1]
    if not cache_project or seconds != asset["probe"]["duration"] or not 120 <= seconds <= 21600:
        return fc_shots.sound_levels(source, stream, seconds, run, origin, onto_clock)
    digest = (asset.get("voice") if voice else None) or asset
    key = fingerprint([_level_tools(), digest["sha256"], stream, str(origin), onto_clock, seconds])
    path = confined(root, f".framecut/{identifier(cache_project)}/cache/levels/{key}.json")
    if path.is_file():
        try:
            saved = read_json(path)
            data = saved.get("levels") if isinstance(saved, dict) else None
            if isinstance(data, str) and saved.get("proof") == fingerprint([key, data]):
                return array("d", b64decode(data, validate=True))
        except (OSError, FrameCutError, ValueError):
            pass  # Rebuild an incomplete local measurement.
    before = source.stat()
    levels = fc_shots.sound_levels(source, stream, seconds, run, origin, onto_clock)
    after = source.stat()
    require((before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns), "Audio changed during measurement", "stale_source")
    # Six hours at 50 doubles per second fit below the JSON limit without rounding.
    data = b64encode(array("d", levels)).decode("ascii")
    try:
        atomic_json(path, {"proof": fingerprint([key, data]), "levels": data}, overwrite=True)
    except (OSError, FrameCutError):
        pass  # Read-only project cache. Use the measurement once.
    return levels


def analysis_tools():
    """One tool identity per batch, including FFmpeg build options and the local measurement code."""
    import fc_audio
    import fc_camera
    import fc_core
    pillow = None
    if fc_shots.available():
        import PIL
        pillow = PIL.__version__
    return fingerprint([sys.version, pillow, *(run([tool, "-version"], 10)[0] for tool in ("ffmpeg", "ffprobe")),
                        *(file_hash(path) for path in (__file__, fc_shots.__file__, fc_audio.__file__, fc_camera.__file__, fc_core.__file__))])


def inspection_key(asset, max_seconds, thumbnails, tools):
    from fc_camera import camera_of
    probe = asset["probe"]
    return fingerprint([tools, asset["sha256"], asset["kind"], probe, camera_of(asset),
                        min(probe["duration"], max_seconds), thumbnails if asset["kind"] == "video" else None])


def inspection_proof(folder, key, data):
    files = {row["file"]: row["sha256"] for row in data.get("sheets", []) + data["thumbnails"]}
    files["analysis.json"] = file_hash(folder / "analysis.json")
    if data.get("decoded_pts_file"):
        files[data["decoded_pts_file"]] = file_hash(folder / data["decoded_pts_file"])
    return {"files": files, "proof": fingerprint([key, files])}


def inspect_media(root, asset, out_dir, max_seconds=1800, thumbnails=8, reuse_key=None, *, cache_project=None):
    """Shot list with measured cards, labelled contact sheets, pauses and thumbnails; never a semantic judgment."""
    source = confined(root, asset["path"], True)
    require(file_hash(source) == asset["sha256"], "Source changed", "stale_source")
    final = Path(out_dir)
    if reuse_key and final.is_dir():
        message = f"Analysis of {final.name} is incomplete or has different inputs. Use a new --out folder."
        path = confined(final, ".reuse.json")
        require(path.is_file(), message)
        receipt = read_json(path)
        files = receipt.get("files") if isinstance(receipt, dict) else None
        require(isinstance(files, dict) and "analysis.json" in files and receipt.get("proof") == fingerprint([reuse_key, files]), message)
        for name, digest in files.items():
            saved = confined(final, name)
            require(saved.is_file() and file_hash(saved) == digest, f"{name} is missing or changed. Use a new --out folder.")
        return read_json(final / "analysis.json")
    require(not final.exists(), f"Analysis directory already exists: {final.name}")
    final.parent.mkdir(parents=True, exist_ok=True)
    # Built beside the target and renamed at the end, so a failure leaves nothing that blocks a retry.
    folder = Path(tempfile.mkdtemp(prefix=".framecut-analysis-", dir=final.parent))
    try:
        result = _inspect(root, source, asset, folder, max_seconds, thumbnails, cache_project)
        key = reuse_key or inspection_key(asset, max_seconds, thumbnails, analysis_tools())
        atomic_json(folder / ".reuse.json", inspection_proof(folder, key, result))
        os.rename(folder, final)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return result


def _inspect(root, source, asset, folder, max_seconds, thumbnails, cache_project):
    from fc_camera import camera_filters, camera_of
    onto = lambda size: camera_filters(root, asset, size)
    length = min(asset["probe"]["duration"], max_seconds)
    result = {"source_hash": asset["sha256"], "engine": f"FrameCut {VERSION} / FFmpeg", "analyzed_seconds": length,
              "partial": length < asset["probe"]["duration"], "scenes": [], "silences": [], "thumbnails": [],
              "limitations": ["Shots, pauses and card values are measurements, not edit decisions; what a shot shows is read from the sheets.", "Sheets and thumbnails prove sampled frames only."]}
    if result["partial"]:
        whole = math.ceil(asset["probe"]["duration"])
        result["limitations"].insert(0, f"Only the first {round(length / 60, 1)} of {round(whole / 60, 1)} minutes were looked at. For the whole recording analyze again "
                                        f"into a new folder with --max-seconds {min(whole, 21600)}.")
    if camera_of(asset):
        result["camera"] = camera_of(asset)
    if asset["kind"] == "image":
        length = 1
    if asset["kind"] != "audio":
        if asset["kind"] == "video" and fc_shots.available():
            listed, times = fc_shots.shot_list(source, asset["probe"], length, folder, run)
            result.update(listed, scenes=[c["end"] for c in listed["changes"]])
            result["sheets"], omitted = fc_shots.contact_sheets(source, asset["probe"], result["shots"], times, folder, ffmpeg, onto,
                                                               batch=not result["picture_errors"] and not camera_of(asset))
            if omitted:
                result["limitations"].append(f"The contact sheets leave out the last {omitted} shots; analyze a shorter stretch to see them.")
        elif asset["kind"] == "video":
            _, log = run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "level+info", "-threads", "2", *fc_shots.picture_input(source, asset["probe"]),
                          "-t", str(length), "-an", "-vf", "setpts=PTS-STARTPTS,select='gt(scene,0.3)',showinfo", "-f", "null", "-"], max(60, int(length * 3)))
            result["scenes"] = [float(x) for x in re.findall(r"pts_time:([\d.]+)", log)]
            result["picture_errors"] = fc_shots.picture_errors(source, asset["probe"], length, run) if "[error]" in log else []
            result["limitations"].append("Pillow is missing, so there is no shot list or contact sheet and only strong hard cuts are listed in scenes; install Pillow and analyze again.")
        if result.get("picture_errors"):
            result["limitations"].insert(0, "Picture decode errors. Inspect before and after each estimated interval, including the next keyframe. "
                                         "A detected cut or effect there may be damage. A concealed error can also repeat the wrong expression. "
                                         "Cover bad pictures with a cutaway and check the sound separately.")
        samples = []
        filters = ",".join([*onto((640, -2)), "format=rgb24"])
        for i in range(1 if asset["kind"] == "image" else thumbnails):
            # The last picture of a short clip can end before the nominal grid point, so stay inside the clip.
            t = 0 if asset["kind"] == "image" else min(max(0, (i + 0.5) * length / thumbnails), max(0, length - 0.15))
            samples.append((t, filters, folder / f"frame-{i:03d}.jpg"))
        ready = not result.get("picture_errors") and not camera_of(asset) and fc_shots.batch_stills(source, asset["probe"], samples, ffmpeg)
        for t, filters, path in samples:
            if not ready:
                ffmpeg(["-ss", str(t), *fc_shots.picture_input(source, asset["probe"]), "-frames:v", "1", "-vf", filters, str(path)], 45)
            result["thumbnails"].append({"file": path.name, "source_seconds": t, "sha256": file_hash(path)})
        # The picture times the file itself carries, up to the analyzed end: read from its packets, so nothing is decoded again.
        listed = run(["ffprobe", "-v", "error", "-read_intervals", f"%+{length}", "-select_streams", "v:0",
                      "-show_entries", "packet=pts,flags", "-of", "csv=p=0", str(source)], max(60, int(length * 2)))[0]
        rows = [line.split(",") for line in listed.splitlines()]
        atomic_json(folder / "source-pts.json", {"time_base": asset["probe"].get("time_base"),
                                                 "pts": sorted(int(r[0]) for r in rows if r[0].lstrip("-").isdigit() and "D" not in r[1])})
        result["decoded_pts_file"] = "source-pts.json"
    result["silence_gate"] = None
    if asset["probe"].get("has_audio"):
        if sum(s.get("codec_type") == "audio" for s in asset["probe"].get("streams", [])) > 1:
            result["audio_index"] = asset["probe"]["audio_index"]
        levels = recording_levels(root, asset, length, cache_project)
        result["silences"], result["silence_gate"] = fc_shots.pauses(levels, length)
        for shot in result.get("shots", []):
            shot["level_db"] = fc_shots.level_between(levels, shot["start"], shot["end"])
    atomic_json(folder / "analysis.json", result)
    return result


def transcript_import(asset, data):
    require(isinstance(data, dict), "Transcript must be an object")
    require(data.get("source_hash", asset["sha256"]) == asset["sha256"], "Transcript source mismatch", "stale_source")
    timing = data.get("timing", "segment")
    require(timing in ("manual", "aligned", "asr_word", "segment", "unknown"), "Unknown timing method")
    result = {"source_hash": asset["sha256"], "engine": data.get("engine", "user import"), "timing": timing,
              "language": data.get("language", "unknown"), "model_hash": data.get("model_hash"),
              "words": [], "segments": [], "limitations": data.get("limitations", [])}
    for field in ("words", "segments"):
        for i, item in enumerate(data.get(field, [])):
            require(isinstance(item, dict) and isinstance(item.get("text", item.get("word")), str), "Invalid transcript item")
            result[field].append({"id": item.get("id", f"{field[0]}{i:06d}"), "text": item.get("text", item.get("word")),
                                  "start": item.get("start"), "end": item.get("end"), "speaker": item.get("speaker"),
                                  "confidence": item.get("confidence"), "verbatim": item.get("text", item.get("word"))})
    require(not result["words"] or timing in ("manual", "aligned", "asr_word"), "Word times require an explicit timing method")
    result["warnings"] = transcript_warnings(result)
    result["fingerprint"] = fingerprint(result)
    return result


GARBAGE = set("\ufffd♪♫♬♩♭♮♯")


def transcript_warnings(result):
    """Signs of a recognition failure, reported as checks to read, never as verdicts."""
    warnings = []
    tokens = [token for item in (result["words"] or result["segments"]) for token in (item["text"] or "").split()]
    if tokens and sum(1 for token in tokens if GARBAGE & set(token)) > 0.2 * len(tokens):
        warnings.append("More than 20 % of the transcript is music notes or unreadable characters: "
                        "the recogniser may have heard music or noise; listen before using it")
    timed = [w for w in result["words"] if isinstance(w["start"], (int, float)) and isinstance(w["end"], (int, float))]
    micro = sum(1 for w in timed if w["end"] - w["start"] < 0.05)
    if micro >= 5 and micro > 0.2 * len(timed):
        warnings.append(f"{micro} of {len(timed)} words last under 0.05 s: word timing is unreliable; check boundaries before kinetic captions")
    lines = [re.sub(r"[\W_]+", "", (s["text"] or "").casefold()) for s in result["segments"]]
    if any(lines[i] and lines[i] == lines[i + 1] == lines[i + 2] for i in range(len(lines) - 2)):
        warnings.append("Three identical segments in a row: a common recognition loop on silence or music; check that stretch")
    return warnings


def model_language_check(model, language):
    """An English-only model (*.en) cannot transcribe another language; refuse before any decoding."""
    if not re.search(r"\.en([.\-_]|$)", Path(model).name):   # also quantized names such as ggml-base.en-q5_1.bin
        return None
    require(language in ("en", "auto"), f"The model {Path(model).name} is English-only and cannot transcribe '{language}'; "
            "choose a multilingual model", "model_language_mismatch")
    return (f"The model {Path(model).name} is English-only and the language is auto: "
            "speech in another language will come out as English guesses") if language == "auto" else None


def fit_recogniser_words(source, asset, data, *, decoded=False):
    """Recogniser word times (`asr_word`) moved onto the measured sound and inside the file; other timing is left alone."""
    length, words = asset["probe"]["duration"], data.get("words") or []
    data = dict(data, segments=[dict(s, end=min(s["end"], length)) if isinstance(s.get("end"), (int, float)) else s
                                for s in data.get("segments", []) if not isinstance(s.get("start"), (int, float)) or s["start"] < length - 0.02])
    if data.get("timing") != "asr_word" or not words or not asset["probe"].get("has_audio") \
            or not all(isinstance(w.get(k), (int, float)) for w in words for k in ("start", "end")):
        return data
    from fc_speech import fit_to_sound
    levels = (fc_shots.sound_levels(source, 0, length, run) if decoded else
              fc_shots.sound_levels(source, asset["probe"]["audio_index"], length, run, source_clock(asset)[1]))
    data["words"], lost = fit_to_sound(words, fc_shots.pauses(levels, length, .2)[0], length)
    data["limitations"] = [*data.get("limitations", []), "Word edges beside a pause were moved onto the measured sound; edges inside running speech stay estimates."]
    if lost:
        data["limitations"].append(f"{lost} word(s) the recogniser placed after the end of the file were left out")
    return data


def speech_wav(root, asset, wav, timeout):
    """Give recognition and alignment the sound selected for the edit, with zero at the first picture."""
    from fc_audio import audio_window
    from fc_voice import sound_of
    source = confined(root, asset["path"], True)
    require(file_hash(source) == asset["sha256"], "Source changed", "stale_source")
    sound, index, filters = sound_of(root, asset)
    if asset.get("voice"):
        require(file_hash(sound) == asset["voice"]["sha256"], "The cleaned voice changed", "stale_source")
    p = asset["probe"]
    if "duration" in p:
        filters += audio_window(source_clock(asset)[1], Fraction(str(p["duration"])), 16000)
    clock = ["-af", ",".join(filters)] if filters else []
    ffmpeg(["-copyts", "-i", str(sound), "-map", f"0:{index}", "-vn", *clock,
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)], timeout)


def transcribe(root, asset, python, model, language="auto", timeout=600, word_times=False, *, words_only=False, cache_project=None):
    require(asset["probe"].get("has_audio"), "Source has no speech/audio stream")
    require(re.fullmatch(r"[a-z]{2,3}|auto", language), "Invalid language code")
    model = Path(model).resolve()
    require(model.is_file(), "ASR model unavailable; no model is downloaded automatically", "model_unavailable")
    language_warning = model_language_check(model, language)
    with tempfile.TemporaryDirectory(prefix="framecut-asr-") as tmp:
        wav = Path(tmp) / "audio.wav"
        speech_wav(root, asset, wav, timeout)
        # Fixed worker, not a user-authored Python expression. Explicit runtime can be an isolated environment.
        mode = "words-only" if words_only else "words" if word_times else "segments"
        cache = [str(confined(root, f".framecut/{identifier(cache_project)}/cache/asr"))] if cache_project else []
        out, _ = run([str(Path(python).absolute()), str(Path(__file__).resolve()), "asr-worker", str(wav), str(model), language, mode, *cache], timeout)
        data = json.loads(out.strip().splitlines()[-1])
        data = fit_recogniser_words(wav, asset, data, decoded=True)
    data.update(model_hash=file_hash(model), source_hash=asset["sha256"])
    result = transcript_import(asset, data)
    if asset.get("voice"):
        result["voice_hash"] = asset["voice"]["sha256"]
    if language_warning:
        result["warnings"].append(language_warning)
    if language_warning or asset.get("voice"):
        result["fingerprint"] = fingerprint({k: v for k, v in result.items() if k != "fingerprint"})
    return result



def _weights(model_dir):
    for name in ("model.safetensors", "pytorch_model.bin"):
        if (model_dir / name).is_file():
            return model_dir / name
    return None


def align_words(root, asset, analysis, python, model, min_score=0.3, timeout=1800):
    """Precise word boundaries: CTC forced alignment (ctc_align.py) of the words already in the analysis.

    The words and their spelling stay; only their times move. Words the alignment model did not hear keep
    their earlier times and are listed in the report."""
    words = analysis.get("words", []) if analysis else []
    timed = [i for i, w in enumerate(words) if isinstance(w.get("start"), (int, float)) and isinstance(w.get("end"), (int, float))]
    require(timed, "align-words needs word times: transcribe with --word-times, import a transcript with word times or run align-script first")
    require(0 <= min_score < 1, "--min-score must be between 0 and 1")
    model = Path(model).resolve()
    weights = _weights(model) if model.is_dir() else None
    require(weights and (model / "config.json").is_file(), "Alignment model folder unavailable (config.json and model weights); "
            "no model is downloaded automatically", "model_unavailable")
    with tempfile.TemporaryDirectory(prefix="framecut-align-") as tmp:
        wav, rough, out = Path(tmp) / "audio.wav", Path(tmp) / "words.json", Path(tmp) / "aligned.json"
        speech_wav(root, asset, wav, timeout)
        rough.write_text(json.dumps([{"text": words[i]["text"], "start": words[i]["start"], "end": words[i]["end"]} for i in timed],
                                    ensure_ascii=False), encoding="utf-8")
        run([str(Path(python).absolute()), str(Path(__file__).resolve().parent / "ctc_align.py"), str(wav), str(rough),
             "--model", str(model), "--min-score", str(min_score), "--out", str(out)], timeout)
        report = json.loads(out.read_text(encoding="utf-8"))
    placed = [w for segment in report["segments"] for w in segment["words"]]
    require(len(placed) == len(timed), "The aligner returned a different number of words", "alignment_mismatch")
    updated = [dict(w) for w in words]
    kept = []
    for i, w in zip(timed, placed):
        if w.get("aligned"):
            updated[i].update(start=w["start"], end=w["end"], confidence=w["score"])
        else:
            # The aligner moves a kept word aside when an aligned neighbour now stands in its place.
            updated[i].update(start=w["start"], end=w["end"])
            kept.append(updated[i]["id"])
    return {"words": updated, "report": {"engine": "ctc-align", "model": model.name, "model_hash": file_hash(weights),
                                         **({"voice_hash": asset["voice"]["sha256"]} if asset.get("voice") else {}),
                                         "words": len(timed), "aligned": len(timed) - len(kept), "kept_recogniser_times": kept}}

def recognise(model, wav, mode):
    """Delivery checks need only words. An editable transcript also needs the original sentence pass."""
    segments = [] if mode == "words-only" else model.transcribe(wav)
    words = []
    if mode in ("words", "words-only"):
        pieces = model.transcribe(wav, token_timestamps=True, max_len=1, split_on_word=True)
        # A token with no duration can still be a whole word. Keep it in order for fit_to_sound.
        words = [{"start": s.t0 / 100, "end": s.t1 / 100, "text": s.text.strip()}
                 for s in pieces if s.text.strip() and (s.t1 > s.t0 or any(c.isalnum() for c in s.text))]
    return segments, words


def recognition_key(wav, model, language, mode):
    """Identify the recogniser in the selected Python environment. Skip reuse for unidentifiable builds."""
    import platform
    from importlib.metadata import distribution
    try:
        import _pywhispercpp
        import numpy
        import pywhispercpp.model
        package = distribution("pywhispercpp")
        files = {str(p): Path(p.locate()).resolve() for p in package.files or ()
                 if not p.is_absolute() and ".." not in p.parts and (p.suffix in (".py", ".pyd", ".dll", ".dylib") or ".so" in p.suffixes)}
        if not {Path(m.__file__).resolve() for m in (pywhispercpp.model, _pywhispercpp)} <= set(files.values()):
            return None
        runtime = [sys.version, sys.platform, platform.machine(), numpy.__version__, package.version,
                   {name: file_hash(path) for name, path in files.items()}]
    except (ImportError, OSError):
        return None
    return fingerprint([runtime, file_hash(__file__), file_hash(wav), file_hash(model), language, mode])


def draft(wav, weights, language, mode, cache=None):
    """Reuse raw recognition only. Fit to this source and compare with this edit on every call."""
    from pywhispercpp.model import Model
    key = recognition_key(wav, weights, language, mode) if cache else None
    if key:
        path = confined(cache, key + ".json")
        if path.is_file():
            try:
                saved = read_json(path)
                if isinstance(saved, dict) and isinstance(saved.get("draft"), dict) and saved.get("proof") == fingerprint([key, saved["draft"]]):
                    return saved["draft"]
            except (FrameCutError, OSError, ValueError):
                pass  # A partial cache is disposable.
    model = Model(weights, context_params={"use_gpu": False}, language=language, n_threads=2,
                  print_progress=False, print_realtime=False, print_timestamps=False)
    segments, words = recognise(model, wav, mode)
    data = {"engine": "pywhispercpp", "timing": "asr_word" if words else "segment", "language": language, "words": words,
            "segments": [{"start": s.t0 / 100, "end": s.t1 / 100, "text": s.text.strip()} for s in segments],
            "limitations": ["Draft ASR: review words/names/meaning. Token word timestamps are estimates, not forced alignment or diarization; inspect boundaries before kinetic delivery."]}
    if key:
        if key != recognition_key(wav, weights, language, mode):
            raise SystemExit("The recording, model or recogniser changed during transcription. Run it again.")
        try:
            atomic_json(path, {"proof": fingerprint([key, data]), "draft": data}, overwrite=True)
        except (FrameCutError, OSError):
            pass  # A read-only cache or a very long draft must not prevent transcription.
    return data


if __name__ == "__main__":
    if len(sys.argv) not in (6, 7) or sys.argv[1] != "asr-worker":
        raise SystemExit("Use framecut.py; this module only exposes a fixed ASR worker.")
    try:
        print(json.dumps(draft(*sys.argv[2:]), ensure_ascii=False))
    except ImportError:
        raise SystemExit("PyWhisperCpp is absent in the selected Python runtime; use the existing runtime inventory.")
