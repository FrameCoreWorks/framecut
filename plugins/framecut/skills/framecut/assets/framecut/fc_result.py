"""framecore-task-result/1 for a verified render bundle, so Creative Studio (or any caller) can take the edit back.

The result is built only from a bundle that `verify` accepts: every declared output is re-hashed, the status follows
the recorded review (FrameCut never promotes an unreviewed film to "succeeded"), and checks that did not run are listed.
"""
from __future__ import annotations

import json
import platform
from pathlib import Path

from fc_core import confined, file_hash, read_json, require
from fc_render import verify_delivery

def plugin_version():
    """The plugin's release (plugin.json), not the engine version: callers compare it with their reviewed pin."""
    try:
        return json.loads((Path(__file__).resolve().parents[4] / "plugin.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return None


OPERATIONS = ("brief", "analyze", "transcribe", "edit", "captions", "storyboard", "render", "review", "export")
KINDS = {".mp4": "video", ".srt": "subtitles", ".vtt": "subtitles", ".ass": "subtitles", ".jpg": "image", ".png": "image", ".json": "data"}


def _role(relative):
    if relative == "video.mp4":
        return "deliverable"
    if relative.startswith("captions."):
        return "captions"
    if relative.startswith("review/"):
        return "review_frame"
    return "record"


def task_result(project, root, bundle, request=None, host=None):
    request = request or {}
    asked = request.get("provider") or {}
    if request:
        require(request.get("contract") == "framecore-task-request/1", "The request is not a framecore-task-request/1")
        require(asked.get("plugin") in (None, "framecut") and asked.get("capability") in (None, "framecut"),
                "The request names another provider; FrameCut answers only framecut/framecut")
    verified = verify_delivery(project, root, bundle)
    folder = confined(root, bundle)
    receipt = read_json(folder / "receipt.json")
    video_hash = file_hash(folder / "video.mp4")
    outputs = []
    for relative in sorted([*receipt["files"], "receipt.json"]):
        path = confined(folder, relative, True)
        outputs.append({"path": str(path), "sha256": file_hash(path), "bytes": path.stat().st_size,
                        "media_kind": KINDS.get(path.suffix.lower()), "role": _role(relative),
                        "derived_from": [] if relative == "video.mp4" else [video_hash], "hash_source": "local_only"})
    inputs, seen = [], set()
    for item in request.get("inputs") or []:
        path = Path(item["path"])
        path = path if path.is_absolute() else Path(root) / path
        if path.is_file() and file_hash(path) == item.get("sha256"):
            inputs.append({"path": str(path.resolve()), "sha256": item["sha256"], "bytes": path.stat().st_size, "role": item.get("role")})
            seen.add((str(path.resolve()), item["sha256"]))
    for asset_id, asset in sorted(project["assets"].items()):
        path = confined(root, asset["path"], True).resolve()
        if (str(path), asset["sha256"]) not in seen:
            inputs.append({"path": str(path), "sha256": asset["sha256"], "bytes": path.stat().st_size, "role": f"source:{asset_id}"})
    readiness = verified["delivery_readiness"]
    status = {"READY": "succeeded", "BLOCKED": "blocked"}.get(readiness["status"], "partial")
    review = verified["visual_audio_review"]
    reviewed = review.get("status") != "NOT_RUN"
    evidence = [{"check": "delivery_bytes_and_media", "result": "pass", "scope": "receipt hashes, frame count, size, streams",
                 "detail": verified["technical"]},
                {"check": "visual_audio_review", "result": ("pass" if review.get("outcome") == "pass" else "fail") if reviewed else "not_run",
                 "scope": review.get("scope") if reviewed else None, "detail": readiness}]
    unexecuted = [] if reviewed else [{"check": "visual_audio_review", "reason": "No picture/audio review is recorded for this bundle; run `review` after watching and listening."}]
    if readiness["status"] == "PREVIEW_ONLY":
        unexecuted.append({"check": "final_render", "reason": readiness["reason"]})
    operation = asked.get("operation") if asked.get("operation") in OPERATIONS else "render"
    return {"contract": "framecore-task-result/1", "task_id": request.get("task_id"),
            "origin": request.get("origin", "standalone"), "requester": request.get("requester"), "owner": request.get("owner"),
            "provider": {"plugin": "framecut", "version": plugin_version(), "capability": "framecut", "operation": operation,
                         "command": asked.get("command")},
            "status": status, "host": host or request.get("host") or platform.system().lower() or None,
            "model": request.get("model"), "inputs": inputs, "outputs": outputs,
            "readiness": {"state": "ready", "command": "framecut.py verify", "observed_at": None, "details": None},
            "commands_run": [{"argv": ["framecut.py", "verify", "--bundle", bundle], "exit_code": 0}],
            "verification_evidence": evidence,
            "warnings": [w.get("code", "warning") if isinstance(w, dict) else str(w) for w in receipt.get("warnings", [])],
            "errors": [], "unexecuted_checks": unexecuted}
