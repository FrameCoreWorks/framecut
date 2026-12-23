"""The moments of an edit that sound can answer, and the time that belongs to words: what a composer gets at picture lock."""
from fc_core import event_start, ratio, require, span_seconds

MOVED = 0.06      # a change of scale or place smaller than this is a drift, not a moment
JOIN = 0.35       # seconds between words that still count as one stretch of speech
BREATH = 1.0      # a pause in speech this long can carry a melody or an effect


def _spoken(project, seq, fps):
    """Seconds in which someone speaks: from the words where a transcript exists, else the whole dialogue event."""
    spans, guessed = [], []
    for event in [*seq["clips"], *seq.get("audio", [])]:
        asset = project["assets"].get(event.get("asset"))
        if not asset or event.get("mute") or event.get("bus", "dialogue") != "dialogue" or not asset["probe"].get("has_audio") or event.get("freeze"):
            continue
        at = float(event_start(event, seq) / fps)
        length = float(event["duration"] / fps)
        words = project["analyses"].get(event["asset"], {}).get("words")
        if words is None:
            guessed.append(event["id"])
            spans.append((at, at + length))
            continue
        if event.get("speed_curve"):
            guessed.append(event["id"])
            spans.append((at, at + length))
            continue
        start, taken = map(float, span_seconds(asset, event, fps))
        slower = length / taken if taken else 1
        spans += [(at + (max(w["start"], start) - start) * slower, at + (min(w["end"], start + taken) - start) * slower)
                  for w in words if w.get("start") is not None and w["end"] > start and w["start"] < start + taken]
    joined = []
    for a, b in sorted(spans):
        if joined and a <= joined[-1][1] + JOIN:
            joined[-1][1] = max(joined[-1][1], b)
        else:
            joined.append([a, b])
    return [[round(a, 3), round(b, 3)] for a, b in joined], guessed


def _pushes(event, at, fps):
    """The first frame of each fast move inside a clip: a punch-in, a shake, a jump of an overlay."""
    out = []
    for name in ("scale", "zoom", "x", "y", "pan_x", "pan_y", "rotation"):
        points = event.get("keyframes", {}).get(name, [])
        for a, b in zip(points, points[1:]):
            size = abs(b["value"] - a["value"]) / (45 if name == "rotation" else 1)
            if size >= MOVED and 0 < (b["frame"] - a["frame"]) / float(fps) <= 0.5:
                out.append((at + (a["frame"] - event.get("keyframe_offset", 0)) / float(fps), f"{event['id']}: {name} moves"))
    return out[:4]


def sound_cues(project, sequence_id):
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    fps = ratio(seq["fps"])
    total = float(seq["duration"] / fps)
    moments = []

    def add(t, what, label, weight):
        if 0 <= t < total:
            moments.append({"t": round(float(t), 3), "frame": round(float(t) * float(fps)), "what": what, "label": label, "weight": weight})
    clips = sorted(seq["clips"], key=lambda c: c["start"])
    for i, clip in enumerate(clips):
        at = clip["start"] / float(fps)
        if i:
            soft = clip.get("transition", 0)
            add(at + soft / 2 / float(fps), "transition" if soft else "cut", f"{clip['id']} {clip.get('transition_style', 'dissolve') if soft else 'begins'}", 1.0)
        if clip.get("freeze"):
            add(at, "freeze", f"{clip['id']} stands still", 1.5)
        for t, label in _pushes(clip, at, fps):
            add(t, "move", label, 0.8)
    for kind, what, weight in (("texts", "title", 1.5), ("overlays", "overlay", 1.2)):
        for event in seq.get(kind, []):
            at = event_start(event, seq) / float(fps)
            add(at, what, (event.get("text") or event["id"]).split("\n")[0][:60], weight)
            for t, label in _pushes(event, at, fps):
                add(t, "move", label, 0.8)
    moments.sort(key=lambda m: (m["t"], -m["weight"]))
    speech, guessed = _spoken(project, seq, fps)
    edges = [0.0, *(e for span in speech for e in span), total]
    free = [[round(a, 3), round(b, 3)] for a, b in zip(edges[::2], edges[1::2]) if b - a >= BREATH]
    # A tempo can serve a handful of moments, not forty cuts: titles, overlays and stops first, then the cuts of the longest shots.
    rank = sorted(moments, key=lambda m: -m["weight"])[:6]
    strong, seen = [], []
    for m in rank:
        if all(abs(m["t"] - t) > 0.25 for t in seen):
            seen.append(m["t"])
            strong.append(m)
    strong.sort(key=lambda m: m["t"])
    warnings = []
    if guessed:
        warnings.append("No word times for " + ", ".join(guessed[:8]) + ": the whole clip counts as speech. Transcribe it, or mute a clip nobody speaks in.")
    sounds = {bus: sum(e.get("bus", "dialogue") == bus and not e.get("mute") for e in seq.get("audio", [])) for bus in ("music", "sfx")}
    return {"status": "ready", "sequence": sequence_id, "seconds": round(total, 3), "fps": {"num": fps.numerator, "den": fps.denominator}, "moments": moments, "speech": speech,
            "free_of_speech": free, "strongest": [[m["t"], m["label"]] for m in strong], "placed": sounds, "warnings": warnings,
            "next": "Not every moment wants a sound: pick those the eye follows. With FrameMotion installed write music and effects to these times (score.py fit, expect, words) and attach the two files on the music and sfx buses."}
