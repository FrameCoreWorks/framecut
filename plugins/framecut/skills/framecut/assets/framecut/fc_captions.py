"""Project source speech once onto the edit, then delegate subtitle QA to Caption Studio."""
from __future__ import annotations

import functools
import importlib.util
import math
import re
import shutil
import subprocess
import textwrap
import unicodedata
from bisect import bisect_left, bisect_right
from fractions import Fraction
from itertools import accumulate
from pathlib import Path

from fc_time import timeline_offset, parameters, visible_spans
from fc_core import event_start, fingerprint, ratio, require, round_boundary, span_seconds


TITLES = {"mr.", "mrs.", "ms.", "dr.", "prof.", "st.", "jr.", "sr.", "vs.", "ul.", "św.", "mgr.", "inż.", "np.", "tzw."}
MAX_CUE_CHARS = 70


def ends_sentence(text):
    """A full stop after a title or an abbreviation ("Mr.") belongs to the next word."""
    return text[-1:] in ".!?…" and text.lower().lstrip("„\"'(") not in TITLES if text else False


def primary_language(tag):
    code = tag.strip().lower().replace("_", "-").split("-")[0] if isinstance(tag, str) else ""
    return code if code not in ("", "auto", "und") else "unknown"


def caption_language(project, words=()):
    """An agreed target takes precedence over the language of the projected speech."""
    brief = project.get("brief") or {}
    for key in ("caption_language", "language"):
        target = primary_language(brief.get(key))
        if target != "unknown":
            return target
    languages = {primary_language(project["analyses"][a].get("language")) for a in {w["asset"] for w in words}}
    return languages.pop() if len(languages) == 1 else "unknown"


class WordTimes:
    """The timed units of one transcript, each time read once, and the ones near a stretch found without walking the whole talk."""

    def __init__(self, units):
        self.units = units
        self.spans = [None if u["start"] is None else (Fraction(str(u["start"])), Fraction(str(u["end"]))) for u in units]
        self.untimed = [i for i, span in enumerate(self.spans) if span is None]
        self.order = sorted((i for i, span in enumerate(self.spans) if span), key=lambda i: self.spans[i][0])
        self.starts = [float(self.spans[i][0]) for i in self.order]
        self.reach = list(accumulate((float(self.spans[i][1]) for i in self.order), max))    # the latest end so far

    def near(self, start, end):
        """(unit, its span or None) in the transcript's own order; a little too many, never too few."""
        low = bisect_left(self.reach, float(start) - .01)
        high = bisect_right(self.starts, float(end) + .01)
        return [(self.units[i], self.spans[i]) for i in sorted([*self.untimed, *self.order[low:high]])]


def one_frame(words, index, begin, end):
    """Reserve one overlapping display frame. Move a touching edge by at most one frame and never erase a neighbour."""
    word = words[index]
    before = words[index - 1] if index else None
    after = words[index + 1] if index + 1 < len(words) else None
    boundary = word["start"]
    for overlap, frame in sorted(((boundary - begin, boundary - 1), (end - boundary, boundary)), reverse=True):
        if overlap <= 0:
            continue
        if before and (before["source_end"] > word["source_start"] or before["start"] >= frame or before["end"] > frame + 1):
            continue
        if after and (after["source_start"] < word["source_end"] or after["end"] <= frame + 1 or after["start"] < frame):
            continue
        if before:
            before["end"] = min(before["end"], frame)
        if after:
            after["start"] = max(after["start"], frame + 1)
        word.update(start=frame, end=frame + 1)
        return True
    return False


def project_captions(project, seq):
    fps = ratio(seq["fps"])
    style = seq.get("captions", {})
    result, warnings = [], []
    events = [e for e in [*seq["clips"], *seq.get("audio", [])] if not e.get("freeze")]
    if "sources" in style:
        events = [e for e in events if e["id"] in style["sources"]]
    else:
        # Resolve again after every edit. Pinning recorder IDs here would lose later dialogue.
        events = [e for e in events if not e.get("mute") and e.get("bus", "dialogue") == "dialogue"]
        # Keep authored transcripts on silent pictures when the edit has no dialogue track.
        events = [e for e in events if project["assets"][e["asset"]]["probe"].get("has_audio", True)] or events
    times = {}
    for clip in events:
        analysis = project["analyses"].get(clip["asset"], {})
        units = analysis.get("words", []) or analysis.get("segments", [])
        kind = "word" if analysis.get("words") else "segment"
        source_in, length = span_seconds(project["assets"][clip["asset"]], clip, fps)
        epsilon = Fraction(project["assets"][clip["asset"]]["probe"]["time_base"]) / 2
        timeline_start = event_start(clip, seq)
        end = source_in + length
        placed, short = [], {}
        if clip["asset"] not in times:
            times[clip["asset"]] = WordTimes(units)
        for word, span in times[clip["asset"]].near(source_in, end):
            if span is None:
                warnings.append({"code": "unknown_timing", "word": word["id"], "clip": clip["id"]})
                continue
            a, b = span
            if b <= source_in or a >= end or (a < source_in and b <= source_in + epsilon) or (b > end and a >= end - epsilon):
                continue
            clipped = a < source_in - epsilon or b > end + epsilon
            if clipped:
                warnings.append({"code": "clipped_word" if kind == "word" else "partial_segment", "word": word["id"], "clip": clip["id"], "source": clip["asset"]})
                # A sentence cannot be attributed to a smaller source interval; request an aligned correction.
                if kind == "segment":
                    continue
            begin = timeline_offset(clip, max(a, source_in) - source_in, fps)
            stop = timeline_offset(clip, min(b, end) - source_in, fps)
            start = timeline_start + round_boundary(begin)
            finish = timeline_start + round_boundary(stop)
            if finish <= start:
                if kind != "word" or a < source_in or b > end or stop <= begin or style.get("mode") == "kinetic":
                    warnings.append({"code": "subframe_word", "word": word["id"], "clip": clip["id"]})
                    continue
                short[len(placed)] = (timeline_start + begin, timeline_start + stop)
            correction_key = f"{clip['asset']}:{word['id']}"
            placed.append({"id": f"{clip['id']}:{word['id']}", "source_id": word["id"], "asset": clip["asset"], "clip": clip["id"],
                           "start": start, "end": finish, "source_start": word["start"], "source_end": word["end"],
                           "text": style.get("corrections", {}).get(correction_key, word["text"]), "kind": kind,
                           "verbatim": word["verbatim"] if "verbatim" in word else word["text"], "timing": analysis.get("timing", "unknown"),
                           **({"speaker": word["speaker"]} if word.get("speaker") else {})})
        for i, (begin, stop) in short.items():
            code = "word_one_frame" if one_frame(placed, i, begin, stop) else "subframe_word"
            warnings.append({"code": code, "word": placed[i]["source_id"], "clip": clip["id"]})
        result.extend(w for w in placed if w["end"] > w["start"])
    result.sort(key=lambda w: (w["start"], w["end"], w["id"]))
    if style.get("mode") == "kinetic" and any(w["kind"] != "word" for w in result):
        warnings.append({"code": "kinetic_requires_word_timing", "message": "Keep sentence mode or supply checked word timing; no fabricated word alignment."})
    groups, current, length_breaks = [], [], set()
    owner = caption_owner()
    language = caption_language(project, result)
    seconds = float(fps)
    heard = lambda x: {"word": x["text"], "start": x["start"] / seconds, "end": x["end"] / seconds}
    too_long = lambda group, incoming: (len(group) >= style.get("max_words", 6) or len(" ".join(x["text"] for x in group) + " " + incoming["text"]) > MAX_CUE_CHARS)
    # A pause or a filler cut out of one speaker's sentence leaves two clips but one sentence for the viewer.
    def new_cue(a, b):
        if a["kind"] == "segment" or b["kind"] == "segment" or a.get("speaker") != b.get("speaker") or ends_sentence(a["text"]):
            return True
        if a["clip"] != b["clip"] and (a["asset"] != b["asset"] or not 0 <= b["source_start"] - a["source_end"] <= 20):
            return True
        # Keep a trailing word with its sentence when even the hesitation
        # plus that word would be too short to read as a separate subtitle.
        if style.get("mode") != "kinetic" and ends_sentence(b["text"]) and b["end"] - a["end"] < fps * owner.SUBTITLE_MIN_S:
            return False
        return b["start"] - a["end"] > fps / 2

    for w in result:
        if current and new_cue(current[-1], w):
            groups.append(current); current = []
        # Too long: end the cue at a natural break (punctuation, clause start, pause), never after a one-letter word.
        while current and too_long(current, w):
            keep = max(1, min(owner.cut_point([heard(x) for x in current], language, heard(w)), len(current)))
            length_breaks.add(len(groups))
            groups.append(current[:keep]); current = current[keep:]
        current.append(w)
    if current:
        groups.append(current)
    if groups and style.get("mode") != "kinetic":
        groups = _reading_time(groups, seq, fps, language, length_breaks, project.get("deliverables", []))
    return {"project_revision": project["revision"], "sequence": seq["id"], "fps": seq["fps"], "words": result,
            "groups": groups, "language": language, "warnings": warnings, "source_mapping_hash": fingerprint(result)}


def cue_end(group):
    """The caption can outlast the spoken word. Its source and film word times stay intact."""
    return group[-1].get("display_end", group[-1]["end"])


def _caption_size(delivery, cap):
    w, h = delivery["width"], delivery["height"]
    floor = .045 if h > w else .04
    size = round(h * max(cap.get("size", .055), floor))
    return floor, size, max(8, int(w * .84 / max(1, size * .59)))


def _reading_time(groups, seq, fps, language, length_breaks, deliveries):
    """Use spare picture first. Undo a default length break only if the phrase then reads and fits."""
    owner = caption_owner()
    rules = owner.limits("social", language, "adult")
    cap = seq.get("captions", {})
    width = rules["max_chars"]
    if cap.get("enabled"):
        for d in deliveries:
            if d["sequence"] == seq["id"] and d.get("captions", True):
                width = min(width, _caption_size(d, cap)[2])
    edges = sorted({edge for start, end, _ in visible_spans(seq) for edge in (start, end)}
                   | {event_start(t, seq) for t in seq.get("texts", []) if t.get("position") == "bottom"})

    def hold(group, text, i):
        start, end = group[0]["start"], group[-1]["end"]
        wanted = owner.wanted_seconds(text, rules) if rules["max_cps"] else rules["min_seconds"]
        target = start + math.ceil(float(fps) * min(wanted, rules["max_seconds"]))
        until = min(target, end + round_boundary(fps / 2), seq["duration"])
        if i + 1 < len(groups):
            until = min(until, groups[i + 1][0]["start"] - owner.MIN_GAP_FRAMES)
        edge = bisect_left(edges, end)
        if edge < len(edges) and edges[edge] < seq["duration"]:
            until = min(until, edges[edge] - owner.MIN_GAP_FRAMES)
        return max(end, until), target

    result, i = [], 0
    while i < len(groups):
        group = groups[i]
        last = group[-1]
        if last["kind"] == "word" and last["timing"] in ("asr_word", "aligned"):
            until, target = hold(group, " ".join(w["text"] for w in group), i)
            if until < target and i in length_breaks and "max_words" not in cap and rules["max_cps"]:
                following = groups[i + 1]
                pair = group + following
                if last["end"] == following[0]["start"] and all(w["clip"] == last["clip"] for w in pair):
                    text = " ".join(w["text"] for w in pair)
                    stop, need = hold(pair, text, i + 1)
                    # At a touching boundary there was no hold. Respect the same millisecond
                    # rounding and speed tolerance as QA before changing a readable phrase.
                    if (need <= stop <= pair[0]["start"] + fps * rules["max_seconds"]
                            and len(text) <= MAX_CUE_CHARS and owner.break_lines(text, language, width)
                            and owner.check(subtitle_cues({"fps": seq["fps"], "groups": [group]}), language=language)["warnings"]):
                        group, until = pair, stop
                        i += 1
            if until > group[-1]["end"]:
                group[-1] = {**group[-1], "display_end": until}
        result.append(group)
        i += 1
    return result


def missing_glyphs(font, text):
    """Characters of `text` that `font` (a PIL font) draws as its missing-glyph box. Spaces and control characters are ignored."""
    def shape(char):
        mask = font.getmask(char)
        return mask.size, bytes(mask)
    reference = shape("\uffff")
    seen, missing = set(), []
    for char in text:
        if char in seen or char.isspace() or unicodedata.category(char).startswith("C"):
            continue
        seen.add(char)
        if shape(char) == reference:
            missing.append(char)
    return missing


CAPTION_FONT = "Inter"   # Bundled, with Polish letters; written into every new sequence. A project without a font keeps DejaVu Sans.
FONTS = Path(__file__).resolve().parents[1] / "fonts"


def ass_filter(work):
    """The libass filter for `work`/captions.ass, with the bundled fonts beside it: they need no installation."""
    here = Path(work) / "fonts"
    here.mkdir(exist_ok=True)
    for face in sorted(FONTS.glob("*/*.ttf")):
        shutil.copyfile(face, here / face.name)
    return "ass=filename=captions.ass:fontsdir=fonts"


def writing_filter(work, plan, frame=None):
    """Show a still and its controls, or the whole film, on the same libass clock."""
    seq = plan["sequence"]
    fps = ratio(seq["fps"])
    # ASS only has centiseconds. Above 100 fps stretch just the burn-in clock
    # so even a single-frame title has distinct start and end times.
    scale = 2 if fps > 100 else 1
    script = plan["ass"] if scale == 1 else ass_document({}, seq, plan["deliverable"], plan["captions"], scale=scale)[0]
    (Path(work) / "captions.ass").write_text(script, encoding="utf-8")
    # libass truncates to milliseconds. Sample just inside the intended
    # millisecond so a floating point error cannot show the previous cue.
    at = "N" if frame is None else str(frame)
    stamp = f"floor({at}*{1000 * scale * fps.denominator}/{fps.numerator})*10+1"
    return f"settb=1/10000,setpts={stamp},{ass_filter(work)},settb={fps.denominator}/{fps.numerator},setpts=N"


def bundled_font(name):
    """The bold (else the only) bundled face of a family, or None."""
    folder = FONTS / name.replace(" ", "").lower()
    faces = [*folder.glob("*-Bold.ttf"), *folder.glob("*.ttf")]
    return faces[0] if faces else None


def caption_font(name):
    """(path, face index) of the font fontconfig picks for `name`, or None when fontconfig or the file is unavailable. A bundled family comes first."""
    if bundled_font(name):
        return str(bundled_font(name)), 0
    if not shutil.which("fc-match"):
        return None
    found = subprocess.run(["fc-match", "-f", "%{file}\n%{index}", "--", name], capture_output=True, text=True, timeout=10).stdout.splitlines()
    if len(found) == 2 and Path(found[0]).is_file():
        return found[0], int(found[1] or 0)
    return None


def caption_font_warnings(project, seq, projection):
    """A caption font that cannot draw the text's letters would burn boxes into the film: report which characters."""
    style = seq.get("captions", {})
    if not style.get("enabled"):
        return []
    text = "".join(w["text"] for w in projection["words"]) + "".join(t.get("text", "") for t in seq.get("texts", []))
    if not text.strip():
        return []
    chosen = caption_font(style.get("font", "DejaVu Sans"))
    if chosen is None:
        return []
    try:
        from PIL import ImageFont
        gone = missing_glyphs(ImageFont.truetype(chosen[0], 40, index=chosen[1]), text)
    except (ImportError, OSError):
        return []
    return [{"code": "font_missing_glyphs", "font": style.get("font", "DejaVu Sans"), "chars": gone[:30]}] if gone else []


@functools.lru_cache(maxsize=1)
def caption_owner():
    path = Path(__file__).resolve().parents[1] / "captions/captions.py"
    spec = importlib.util.spec_from_file_location("framecut_caption_owner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def subtitle_cues(projection):
    fps = ratio(projection["fps"])
    return [{"start_ms": round_boundary(Fraction(g[0]["start"]) / fps * 1000),
             "end_ms": round_boundary(Fraction(cue_end(g)) / fps * 1000),
             "text": " ".join(w["text"] for w in g)} for g in projection["groups"]]


def caption_change_warnings(groups, cues, language):
    """Compare each displayed cue with its own source words, including repeated uses after cuts."""
    def numbers(text):
        return re.findall(r"[+-]?\d+(?:\.\d+)?", text.replace("−", "-").replace(",", "."))

    for i, (group, cue) in enumerate(zip(groups, cues), 1):
        source = " ".join(str(w.get("verbatim") or w["text"]) for w in group)
        shown = " ".join(cue["text"].split())
        if source == shown:
            continue
        where = f'cue {i} ({caption_owner().stamp(cue["start_ms"], "srt")})'
        if numbers(source) != numbers(shown):
            yield f'{where}: check changed numbers. Transcript "{source}", caption "{shown}"'
        if language in ("pl", "unknown") and len(re.findall(r"\bnie\b", source, re.I)) > len(re.findall(r"\bnie\b", shown, re.I)):
            yield f'{where}: check for a dropped "nie". Transcript "{source}", caption "{shown}"'


def sidecars(projection, language=None):
    language = primary_language(language or projection.get("language"))
    owner = caption_owner()
    cues = subtitle_cues(projection)
    for cue in cues:
        cue["text"] = owner.break_lines(cue["text"], language) or cue["text"]
    qa = {"status": "no_captions", "cues": 0}
    if cues:
        qa = owner.check(cues, language=language, fps=float(ratio(projection["fps"])))
        qa["warnings"].extend(caption_change_warnings(projection["groups"], cues, language))
    return {"srt": owner.write(cues, "srt"), "vtt": owner.write(cues, "vtt"), "qa": qa}


def ass_color(c):
    return "&H00" + c[5:7] + c[3:5] + c[1:3]


def ass_time(frame, fps):
    # Rounding up even one millisecond would defer the event until the next frame.
    # Above 100 fps keep nearest time in the sidecar. Only the stretched burn-in
    # clock can distinguish every pair of successive frames at these rates.
    cs = frame * 100 // fps if fps <= 100 else round_boundary(Fraction(frame) / fps * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def ass_text(text):
    # Never interpret authored text as ASS tags or escapes.
    return text.replace("\\", "＼").replace("{", "｛").replace("}", "｝").replace("\r", "").replace("\n", "\\N")


def ass_document(project, seq, delivery, projection, *, scale=1):
    w, h = delivery["width"], delivery["height"]
    fps, cap = ratio(seq["fps"]) / scale, seq.get("captions", {})
    # Floor for phone-read video: below ~4.5% of the height (9:16) or 4% (landscape) captions are unreadable on a phone.
    floor, size, chars = _caption_size(delivery, cap)
    asked = cap.get("size", .055)
    font = cap.get("font", "DejaVu Sans")
    bottom = max(cap.get("bottom", .18), delivery.get("safe_bottom", .15))
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font},{size},{ass_color(cap.get('color','#FFFFFF'))},{ass_color(cap.get('highlight','#FFCF33'))},&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,{max(1,round(size*.07))},0,2,{round(w*.08)},{round(w*.08)},{round(h*bottom)},1
Style: Text,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,2,0,5,{round(w*.08)},{round(w*.08)},0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines, layout = [], []
    language = projection.get("language") or caption_language(project)
    if asked < floor and cap.get("enabled", False):
        layout.append({"code": "caption_size_raised", "asked": asked, "used": floor})
    def emit(start, end, style, content, layer=0):
        if end > start:
            lines.append(f"Dialogue: {layer},{ass_time(start,fps)},{ass_time(end,fps)},{style},,0,0,0,,{content}")
    starts, ends = [], []
    if cap.get("enabled", False) and delivery.get("captions", True):
        for group in projection["groups"]:
            if seq.get("texts"):
                starts.append(group[0]["start"])
                ends.append(cue_end(group))
            text = " ".join(x["text"] for x in group)
            # Conservative width estimate is a warning; actual frame review remains required.
            wrapped = textwrap.wrap(text, width=chars, break_long_words=False, break_on_hyphens=False)
            if len(wrapped) == 2:   # The same balanced break as in the SRT, not one word left alone below.
                wrapped = (caption_owner().break_lines(text, language, chars) or "\n".join(wrapped)).split("\n")
            if len(wrapped) > 2 or any(len(line) > chars for line in wrapped):
                layout.append({"code": "caption_layout_overflow", "start": group[0]["start"], "text": text})
            if cap.get("mode", "sentence") == "kinetic" and all(x["kind"] == "word" for x in group):
                # Render whole phrase continuously; only the word with measured timing changes color.
                boundaries = sorted({group[0]["start"], group[-1]["end"], *(v for x in group for v in (x["start"], x["end"]))})
                for a, b in zip(boundaries, boundaries[1:]):
                    words = []
                    for x in group:
                        color = cap.get("highlight", "#FFCF33") if x["start"] <= a < x["end"] else cap.get("color", "#FFFFFF")
                        words.append("{\\c" + ass_color(color) + "&}" + ass_text(x["text"]))
                    emit(a, b, "Caption", " ".join(words))
            else:
                emit(group[0]["start"], cue_end(group), "Caption", "\\N".join(ass_text(x) for x in wrapped))
    # Groups are in start order. Overlapping voices can finish out of order.
    ends.sort()
    for event in seq.get("texts", []):
        start = event_start(event, seq)
        position = event.get("position", "center")
        y = h * ({"top": max(.15, delivery.get("safe_top", .08) + .06), "center": .5,
                  "bottom": 1 - delivery.get("safe_bottom", .15) - .08}[position])
        px = round(h * event.get("size", .06))
        animation = {"none": "", "fade": f"\\fad({120*scale},{120*scale})",
                     "pop": f"\\fscx88\\fscy88\\t(0,{140*scale},\\fscx100\\fscy100)"}[event.get("animation", "fade")]
        tag = "{" + f"\\an5\\pos({w//2},{round(y)})\\fs{px}\\c{ass_color(event.get('color','#FFFFFF'))}&" + animation + "}"
        if event.get("keyframes"):
            for frame in range(event["duration"]):
                v = parameters(event, frame)
                animated = "{" + f"\\an5\\pos({round(w*(.5+v['x']))},{round(y+h*v['y'])})\\fs{px}\\fscx{100*v['scale']:.3f}\\fscy{100*v['scale']:.3f}\\frz{-v['rotation']:.3f}\\alpha&H{round(255*(1-v['opacity'])):02X}&\\c{ass_color(event.get('color','#FFFFFF'))}&" + "}"
                emit(start+frame, start+frame+1, "Text", animated+ass_text(event["text"]), 1)
        else:
            emit(start, start + event["duration"], "Text", tag + ass_text(event["text"]), 1)
        if position == "bottom" and h > w and event.get("size", .06) < .038:
            layout.append({"code": "text_small_for_phone", "event": event["id"], "used": event.get("size", .06), "advice": .045})
        if position == "bottom" and bisect_left(starts, start + event["duration"]) > bisect_right(ends, start):
            layout.append({"code": "caption_text_collision", "event": event["id"], "start": start})
    return header + "\n".join(lines) + "\n", layout
