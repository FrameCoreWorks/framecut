"""The moments of an edit that sound can answer, and the time that belongs to words: what a composer gets at picture lock."""
from fc_core import event_start, ratio, require, span_seconds
from fc_time import covers_picture, visible_clips

MOVED = 0.06      # a change of scale or place smaller than this is a drift, not a moment
JOIN = 0.35       # seconds between words that still count as one stretch of speech
BREATH = 1.0      # a pause in speech this long can carry a melody or an effect


def _spoken(project, seq, fps):
    """Reserve heard words or timed phrases. An unknown position could fall anywhere in the event."""
    from fc_captions import WordTimes
    spans, guessed, sources = [], [], {}
    for event in [*seq["clips"], *seq.get("audio", [])]:
        asset = project["assets"].get(event.get("asset"))
        if not asset or event.get("mute") or event.get("bus", "dialogue") != "dialogue" or not asset["probe"].get("has_audio") or event.get("freeze"):
            continue
        at = float(event_start(event, seq) / fps)
        length = float(event["duration"] / fps)
        name = event["asset"]
        if name not in sources:
            analysis = project["analyses"].get(name, {})
            units = analysis.get("words") or analysis.get("segments")
            sources[name] = WordTimes(units) if units and all(u.get("start") is not None and u.get("end") is not None for u in units) else None
        if event.get("speed_curve") or sources[name] is None:
            guessed.append(event["id"])
            spans.append((at, at + length))
            continue
        start, taken = map(float, span_seconds(asset, event, fps))
        slower = length / taken if taken else 1
        spans += [(at + (max(w["start"], start) - start) * slower, at + (min(w["end"], start + taken) - start) * slower)
                  for w, _ in sources[name].near(start, start + taken) if w["end"] > start and w["start"] < start + taken]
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
            local = a["frame"] - event.get("keyframe_offset", 0)
            if 0 <= local < event["duration"] and size >= MOVED and 0 < (b["frame"] - a["frame"]) / float(fps) <= 0.5:
                out.append((at + local / float(fps), f"{event['id']}: {name} moves"))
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
    overlays = {e["id"] for e in seq.get("overlays", [])}
    previous_picture = False
    for clip in visible_clips(project, seq, include_insets=True):
        at = clip["start"] / float(fps)
        if clip["id"] in overlays:
            add(at, "overlay", clip["id"], 1.2)
        elif previous_picture:
            soft = clip.get("transition", 0)
            add(at + soft / 2 / float(fps), "transition" if soft else "cut", f"{clip['id']} {clip.get('transition_style', 'dissolve') if soft else 'begins'}", 1.0)
        if clip["id"] not in overlays or covers_picture(clip):
            previous_picture = True
        if clip.get("freeze"):
            add(at, "freeze", f"{clip['id']} stands still", 1.5)
        for t, label in _pushes(clip, at, fps):
            add(t, "move", label, 0.8)
    for event in seq.get("texts", []):
        at = event_start(event, seq) / float(fps)
        add(at, "title", (event.get("text") or event["id"]).split("\n")[0][:60], 1.5)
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
        warnings.append("Speech timing uncertain for " + ", ".join(guessed[:8]) + ". The whole clip counts as speech. Check the transcript and any speed changes.")
    sounds = {bus: sum(e.get("bus", "dialogue") == bus and not e.get("mute") for e in seq.get("audio", [])) for bus in ("music", "sfx")}
    return {"status": "ready", "sequence": sequence_id, "seconds": round(total, 3), "fps": {"num": fps.numerator, "den": fps.denominator}, "moments": moments, "speech": speech,
            "free_of_speech": free, "strongest": [[m["t"], m["label"]] for m in strong], "placed": sounds, "warnings": warnings,
            "next": "Not every moment wants a sound: pick those the eye follows. With FrameMotion installed write music and effects to these times (score.py fit, expect, words) and attach the two files on the music and sfx buses."}
