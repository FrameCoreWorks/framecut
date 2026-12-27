"""What is really heard in an edit: the voice at every cut, and the words of the finished file against the words that were planned.

`voice_at_cuts` needs only the recordings: word times are estimates, the sound itself is not, so it names cuts that fall while
the voice is still loud on both sides. `check_heard` transcribes the delivered film and compares it with the project's words
around each join. A recogniser guesses and corrects: a finding is a place to listen to, and silence is not proof."""
import unicodedata
from difflib import SequenceMatcher
from fractions import Fraction

import fc_shots
from fc_core import FrameCutError, confined, event_start, file_hash, fingerprint, ratio, read_json, require, span_seconds
from fc_media import probe, recording_levels, transcribe
from fc_speech import FILLERS, _bare, _is, _keeps
from fc_time import timeline_offset

STEP = fc_shots.STEP
NEAR_LOUD = 10.0        # decibels under this recording's loud voice; a cut inside a held sound stays above it on both sides
FLAT = 15.0             # a recording whose loud and quiet parts are closer than this (music, noise) cannot be judged by level
BESIDE = 2              # words on each side of a join that are compared closely
LOST_RUN = 4            # this many planned words in a row that nobody heard
SAME = .6               # close enough to compare by ear rather than report a loss


def _events(project, seq):
    """Every heard stretch of transcribed sound as (event, source start, source end, start in the film, seconds in the film)."""
    fps, found = ratio(seq["fps"]), []
    for lane in ("clips", "audio"):
        for event in seq.get(lane, []):
            if event.get("mute") or event.get("freeze") or event["asset"] not in project.get("analyses", {}):
                continue
            start, length = span_seconds(project["assets"][event["asset"]], event, fps)
            found.append((event, float(start), float(start + length), float(Fraction(event_start(event, seq)) / fps), float(Fraction(event["duration"]) / fps)))
    return sorted(found, key=lambda e: e[3])


def _joined(first, second):
    """The second stretch goes on where the first one stops: nothing was cut."""
    return first is not None and second is not None and first[0]["asset"] == second[0]["asset"] and abs(first[2] - second[1]) <= .045 \
        and abs(first[3] + first[4] - second[3]) < 1e-7  # Only float roundoff on the timeline. One missing frame is audible.


def voice_at_cuts(project, root, sequence_id, *, cache_project=None):
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    events, levels, findings, not_judged = _events(project, seq), {}, [], []
    for asset_id in dict.fromkeys(e[0]["asset"] for e in events):
        asset = project["assets"][asset_id]
        if not asset["probe"].get("has_audio"):
            continue
        measured = recording_levels(root, asset, asset["probe"]["duration"], cache_project, voice=True)
        gate = fc_shots.pauses(measured, asset["probe"]["duration"])[1]
        if not gate or gate["loud_db"] - gate["quiet_db"] < FLAT:
            not_judged.append(asset_id)
        else:
            levels[asset_id] = (measured, gate["loud_db"] - NEAR_LOUD)
    for n, event in enumerate(events):
        if event[0]["asset"] not in levels:
            continue
        measured, near = levels[event[0]["asset"]]
        before, after = events[n - 1] if n else None, events[n + 1] if n + 1 < len(events) else None
        for side, edge, at, goes_on in (("in", event[1], event[3], _joined(before, event)), ("out", event[2], event[3] + event[4], _joined(event, after))):
            step = round(edge / STEP)
            around = measured[max(0, step - 2):step + 2]
            if goes_on or step < 2 or step > len(measured) - 2 or not around or min(around) < near:
                continue
            findings.append({"code": "voice_cut_in_mid_sound", "at_seconds": round(at, 3), "events": [event[0]["id"]], "words": [],
                             "message": f"The voice is still loud where {event[0]['id']} {'begins' if side == 'in' else 'ends'}: move that edge to a quieter moment, or listen that no sound is chopped"})
    return findings, not_judged


def planned_words(project, seq):
    """The project's words where the film plays them, with the join each one stands beside."""
    from fc_captions import WordTimes
    words, events, fps = [], _events(project, seq), ratio(seq["fps"])
    sources = {}
    for n, event in enumerate(events):
        asset = event[0]["asset"]
        if asset not in sources:
            sources[asset] = WordTimes([w for w in project["analyses"][asset].get("words", [])
                                        if isinstance(w.get("start"), (int, float)) and isinstance(w.get("end"), (int, float))])
        inside = [w for w, _ in sources[asset].near(event[1], event[2]) if event[1] <= (w["start"] + w["end"]) / 2 < event[2]]
        opens = _joined(events[n - 1] if n else None, event)
        closes = _joined(event, events[n + 1] if n + 1 < len(events) else None)
        for i, w in enumerate(inside):
            beside = None
            if i < BESIDE and not opens:
                beside = "after"
            if i >= len(inside) - BESIDE and not closes and (beside is None or len(inside) - 1 - i < i):
                beside = "before"
            offset = timeline_offset(event[0], max(0, w["start"] - event[1]), fps)
            words.append({"text": w["text"], "at": event[3] + float(offset / fps), "event": event[0]["id"], "beside": beside,
                          "cut": event[3] if beside == "after" else event[3] + event[4]})
    return sorted(words, key=lambda w: w["at"])


def _sound(word):
    """Spelling brought closer to sound, so that a recogniser's "bórzy" is the planned "burzy"."""
    word = _bare(word).casefold()
    for written, said in (("rz", "ż"), ("ch", "h"), ("ó", "u"), ("ph", "f"), ("ck", "k")):
        word = word.replace(written, said)
    return "".join(c for c in unicodedata.normalize("NFKD", word.replace("ł", "l")) if not unicodedata.combining(c))


def _same(first, second):
    return first == second or SequenceMatcher(None, first, second, autojunk=False).ratio() >= SAME


def _key(text, language):
    # Preserve the spelling of a number, negation or qualification even if it sounds close to another word.
    if _keeps(language, text) or language in ("auto", "unknown") and (_keeps("en", text) or _keeps("pl", text)):
        return _bare(text).casefold().replace("’", "'").replace("−", "-"), True
    return _sound(text), False


def compare_words(planned, heard, language, *, changes=None):
    """Missing words beside a join and elsewhere. Optionally flag close substitutions and changes of meaning."""
    planned = [w for w in planned if _bare(w["text"]) and not _is(FILLERS, language, w["text"])]
    heard = [w for w in heard if _bare(w["text"])]
    want = [_key(w["text"], language) for w in planned]
    got = [_key(w["text"], language) for w in heard]
    missing = []

    def wording(context, instead):
        at = context[0]["at"]
        words = [w["text"] for w in context]
        changes.append({"code": "check_wording", "at_seconds": round(at, 2),
                        "events": list(dict.fromkeys(w["event"] for w in context)), "words": words, "heard": instead,
                        "message": f'Listen at {at:.2f} s. The plan says “{" ".join(words)}”. The recogniser heard “{instead}”. Check the wording against the original.'})

    for tag, a, b, c, d in SequenceMatcher(None, want, got, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        instead = " ".join(w["text"] for w in heard[c:d])
        critical = any(flag for _, flag in want[a:b] + got[c:d])
        if critical and changes is not None:
            context = planned[a:b] or planned[a:a + 1] or planned[-1:]
            at = heard[c].get("start") if c < d else None
            if at is None:
                at = context[0]["at"] if context else 0
            words = [w["text"] for w in planned[a:b]]
            changes.append({"code": "meaning_mismatch", "at_seconds": round(at, 2),
                            "events": list(dict.fromkeys(w["event"] for w in context)), "words": words, "heard": instead,
                            "message": f'Check the number, negation or qualification at {at:.2f} s. Planned “{" ".join(words) or "—"}”, heard “{instead or "—"}”. Listen for a change of meaning.'})
            if b - a < LOST_RUN:
                continue
        if a == b:
            continue
        # One word heard as two, or two as one, is still the same speech.
        first = "".join(key for key, _ in want[a:b])
        second = "".join(key for key, _ in got[c:d])
        if not critical and second and abs(len(first) - len(second)) <= 2 and _same(first, second):
            if changes is not None and first != second:
                wording(planned[a:b], instead)
            continue
        place = c
        for i in range(a, b):
            match = next((k for k in range(place, d) if not want[i][1] and not got[k][1] and _same(want[i][0], got[k][0])), None)
            if match is None:
                missing.append((planned[i], instead, i))
            else:
                if changes is not None and want[i] != got[match]:
                    wording([planned[i]], heard[match]["text"])
                place = match + 1
    return [m for m in missing if m[0]["beside"]], [m for m in missing if not m[0]["beside"]], len(planned)


def check_heard(project, root, bundle, python, model, language=None, timeout=1800, *, cache=True):
    folder = confined(root, bundle)
    receipt = read_json(folder / "receipt.json")
    require(receipt["project_hash"] == fingerprint(project), "Delivery belongs to a different project revision", "stale_revision")
    seq = next(s for s in project["sequences"] if s["id"] == receipt["sequence"])
    planned = planned_words(project, seq)
    require(planned, "No planned words with times are heard in this film: use transcribe --word-times or align-words first", "needs_word_times")
    if language is None:
        spoken = {project["analyses"][e[0]["asset"]].get("language") for e in _events(project, seq)} - {None, "auto"}
        language = spoken.pop() if len(spoken) == 1 else "auto"
    video = f"{bundle}/video.mp4"
    path = confined(root, video, True)
    # speech_wav checks the expected digest before decoding, including on a recognition cache hit.
    digest = receipt["files"].get("video.mp4") if "files" in receipt else file_hash(path)
    require(digest, "No video.mp4 in the delivery receipt", "qa_failed")
    asset = {"path": video, "probe": probe(path), "sha256": digest}
    try:
        heard = transcribe(root, asset, python, model, language, timeout, words_only=True,
                           cache_project=project.get("id") if cache else None)["words"]
    except FrameCutError as error:
        if error.code != "stale_source":
            raise
        raise FrameCutError("qa_failed", "Bundle video changed since render") from error
    changes = []
    beside, elsewhere, total = compare_words(planned, heard, language, changes=changes)
    joins = {}
    for word, instead, _ in beside:
        joins.setdefault((round(word["cut"], 2), word["beside"], word["event"]), []).append((word["text"], instead))
    findings = [{"code": "word_lost_at_cut", "at_seconds": cut, "events": [event], "words": [w for w, _ in words],
                 "message": f"{'Before' if side == 'before' else 'After'} the cut at {cut:.2f} s the plan says \"{' '.join(w for w, _ in words)}\"; the film was heard as \"{words[0][1] or 'nothing'}\". Listen there"}
                for (cut, side, event), words in sorted(joins.items())]
    findings.extend(changes)
    run_of = []
    for word, instead, i in [*elsewhere, (None, "", None)]:
        if run_of and i != run_of[-1][2] + 1:
            if len(run_of) >= LOST_RUN:
                findings.append({"code": "words_not_heard", "at_seconds": round(run_of[0][0]["at"], 2), "events": list(dict.fromkeys(w["event"] for w, _, _ in run_of)), "words": [w["text"] for w, _, _ in run_of],
                                 "message": f"Around {run_of[0][0]['at']:.1f} s the plan says \"{' '.join(w['text'] for w, _, _ in run_of)}\"; the film was heard as \"{run_of[0][1] or 'nothing'}\". Is something louder than the voice?"})
            run_of = []
        run_of.append((word, instead, i))
    findings.sort(key=lambda f: f["at_seconds"])
    return {"status": "read_the_findings" if findings else "no_findings", "sequence": seq["id"], "bundle": bundle, "video_hash": asset["sha256"], "language": language,
            "planned_words": total, "findings": findings, "differs_away_from_cuts": [{"at_seconds": round(w["at"], 2), "planned": w["text"], "heard": h} for w, h, _ in elsewhere][:40],
            "heard": " ".join(w["text"] for w in heard),
            "review": "A recogniser guesses clipped words from the sentence and can miss them under music. Findings are places to listen to; no findings is not proof that every word is whole."}
