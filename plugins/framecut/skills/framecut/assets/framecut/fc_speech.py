"""Reading speech for an edit: what was said, which lines are takes of each other, and what a cut did to the meaning.

`read_speech` turns a timed transcript into sentences with pauses, take groups, fillers and the words that carry meaning.
`check_speech` reads a sequence back as the viewer will hear it and names joins that change what a person said.
Both compare text and times only. They choose nothing: which take is better is a matter of listening."""
import re
from collections import Counter
from difflib import SequenceMatcher
from fractions import Fraction

from fc_core import event_start, ratio, require, span_seconds
from fc_time import timeline_offset

LONG_PAUSE = 0.8            # shown in the sheet; ends a line when the transcript has no punctuation
LINE_BREAK = 2.5            # ends a line in a punctuated transcript too
CLEAN_GAP = 0.08            # room on both sides of a filler that a cut can use
TAKE_WINDOW = 180.0         # takes of a line are said close together
TAKE_ALIKE = 0.7
SHORT_WORD = 0.12           # a word moved out of a pause keeps at least this much sound
LEAD, TAIL, END_TAIL = 0.1, 0.15, 0.2   # kept before the first word, after the last one at a join, and where a passage ends
EDGE = 0.06                 # a cut this close to a word's edge is not inside the word

ABBREVIATIONS = {"dr", "mr", "mrs", "ms", "prof", "st", "vs", "etc", "e.g", "i.e", "np", "itd", "itp", "tzw", "m.in", "inż", "mgr", "ul", "nr", "tzn", "tj", "św"}

FILLERS = {"en": r"u+m+|u+h+|e+r+m*|h+m+|m+h*m+|e+h+m*", "pl": r"y+m*|e+|e+m+|h+m+|m+h*m+|u+m+|ekhm"}
HABITS = {"en": ("you know", "i mean", "sort of", "kind of", "like", "basically", "actually"),
          "pl": ("znaczy", "jakby", "w sensie", "wiesz", "prawda", "generalnie", "po prostu", "tak naprawdę")}
MEANING = {
    "en": r"not|no|never|nobody|nothing|none|nowhere|without|neither|nor|cannot|\w+n['’]t|only|almost|nearly|some|sometimes|maybe|perhaps|probably|"
          r"possibly|might|could|about|around|roughly|if|unless|except|until|more|less|fewer|most|least|few|hardly|barely|rarely|allegedly|"
          r"two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|hundreds?|thousands?|millions?|billions?|half|percent",
    "pl": r"nie|nigdy|nikt|nikogo|nic|niczego|żad\w+|bez|ani|tylko|prawie|może|chyba|raczej|czasem|czasami|niektór\w+|około|jeśli|jeżeli|gdyby|"
          r"oprócz|dopóki|więcej|mniej|najwyżej|najmniej|ledwo|rzadko|podobno|rzekomo|pół|połow\w+|dwa|dwie|dwóch|trzy|trzech|cztery|czterech|pięć|"
          r"sześć|siedem|osiem|dziewięć|dziesięć|dwadzieścia|sto|stu|tysiąc\w*|tysięcy|milion\w*|miliard\w*|procent"}
# Openers that carry nothing back by themselves; the word after them decides.
OPENERS = {"en": "and so well now then".split(), "pl": "i a no więc to wtedy".split()}
LEANS = {"en": "but because or he she they him her them this these those which that's that’s he's he’s she's she’s they're they’re they've they’ve they'd he'd she'd also instead however".split(),
         "pl": "ale bo ponieważ albo lub dlatego natomiast jednak on ona oni one ich jego jej potem też zresztą".split()}


def _bare(token):
    if token.isalnum():
        return token
    if any(c.isdigit() for c in token):
        # A leading sign, decimal point or currency symbol is part of a value, even inside quotation marks.
        return token.lstrip(" \t\n\"'“‘„«([{:").rstrip(" \t\n\"'”’»)]}.,:;!?…")
    return re.sub(r"^[^\w]+|[^\w%]+$", "", token)


def _is(patterns, language, token):
    pattern = patterns.get(language)
    return bool(pattern and re.fullmatch(pattern, _bare(token).casefold()))


def _keeps(language, token):
    return bool(re.search(r"\d", token)) or _is(MEANING, language, token)


def _ends(token, following):
    """True when this token closes a sentence. `following` is the next token or None."""
    core = token.rstrip("\"'”’»)")
    if core.endswith(("?", "!", "…", "...")):
        return True
    if not core.endswith("."):
        return False
    if core[:-1].casefold().lstrip("(\"'„“«") in ABBREVIATIONS or re.fullmatch(r"[^\W\dI]", core[:-1]):
        return following is None
    return following is None or not following.lstrip("\"'„“«(")[:1].islower()


def _language(analysis):
    return str(analysis.get("language") or "unknown").casefold()[:2]


def _units(analysis):
    """Timed pieces of text: words when they have times, otherwise the transcript's segments."""
    def timed(items):
        return sorted((x for x in items if isinstance(x.get("start"), (int, float)) and isinstance(x.get("end"), (int, float)) and (x.get("text") or "").strip()),
                      key=lambda x: (x["start"], x["end"]))
    words = timed(analysis.get("words", []))
    return (words, True) if words else (timed(analysis.get("segments", [])), False)


def _points_back(tokens, language):
    words = [_bare(t).casefold() for t in tokens if not _is(FILLERS, language, t)]
    while words and words[0] in OPENERS.get(language, ()):
        words.pop(0)
    return bool(words) and words[0] in LEANS.get(language, ())


def _punctuated(units):
    tokens = [t for u in units for t in u["text"].split()]
    return sum(_ends(t, None) for t in tokens) * 40 >= len(tokens)


def _sentences(units, language, unplaced=()):
    groups, current = [], []
    line_break = LINE_BREAK if _punctuated(units) else LONG_PAUSE
    for i, unit in enumerate(units):
        after = units[i + 1] if i + 1 < len(units) else None
        current.append(unit)
        closed = _ends(unit["text"].split()[-1], after["text"].split()[0] if after else None)
        # The speaker stopped and began the same line again.
        restart = len(current) >= 3 and [_bare(u["text"]).casefold() for u in units[i + 1:i + 4]] == [_bare(u["text"]).casefold() for u in current[:3]]
        if closed or restart or after is None or after["start"] - unit["end"] >= line_break or after.get("speaker") != unit.get("speaker"):
            groups.append((current, closed))
            current = []
    result, before = [], None
    for number, (group, closed) in enumerate(groups, 1):
        text = " ".join(u["text"].strip() for u in group)
        tokens = text.split()
        inside = [{"after": _bare(a["text"].split()[-1]), "after_word": a["id"], "seconds": round(b["start"] - a["end"], 3)}
                  for a, b in zip(group, group[1:]) if b["start"] - a["end"] >= LONG_PAUSE and a["id"] not in unplaced]
        result.append({"id": f"s{number:03d}", "start": group[0]["start"], "end": group[-1]["end"], "speaker": group[0].get("speaker"), "text": text,
                       "pause_before": round(max(0.0, group[0]["start"] - before), 3) if before is not None else None,
                       "unfinished": not closed or tokens[-1].rstrip("\"'”’»)").endswith(("…", "...")),
                       **({"has_untimed": True} if any(u.get("has_untimed") for u in group) else {}),
                       "leans_on_previous": _points_back(tokens, language),
                       "keep": [_bare(t) for t in tokens if _keeps(language, t)], "pauses_inside": inside, "words": [u["id"] for u in group]})
        before = None if group[-1]["id"] in unplaced else group[-1]["end"]
    return result


def _plain(sentence, language):
    return [_bare(t).casefold() for t in sentence["text"].split() if _bare(t) and not _is(FILLERS, language, t)]


def _alike(first, second, first_unfinished, counts, other):
    # Even in the best order, the matcher can never pair more than the shared word occurrences.
    common = sum(min(n, other.get(w, 0)) for w, n in counts.items())
    if min(len(first), len(second)) >= 4 and 2 * common / (len(first) + len(second)) >= TAKE_ALIKE \
            and SequenceMatcher(None, first, second, autojunk=False).ratio() >= TAKE_ALIKE:
        return True
    # A broken start: the speaker stopped and began the same line again.
    return first_unfinished and 3 <= len(first) <= len(second) and common / len(first) >= .8 \
        and SequenceMatcher(None, first, second[:len(first)], autojunk=False).ratio() >= .8


def _takes(sentences, language):
    plain = [_plain(s, language) for s in sentences]
    counts = [Counter(words) for words in plain]
    group = list(range(len(sentences)))

    def leader(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    for i, first in enumerate(sentences):
        current = leader(i)
        for j in range(i + 1, len(sentences)):
            second = sentences[j]
            if second["start"] - first["end"] > TAKE_WINDOW:
                break
            if first["speaker"] != second["speaker"]:
                continue
            other = leader(j)
            if other != current and _alike(plain[i], plain[j], first["unfinished"], counts[i], counts[j]):
                group[other] = current  # Keep the first line's group, including when two groups meet.
    groups = {}
    for i in range(len(sentences)):
        groups.setdefault(leader(i), []).append(i)
    takes = []
    for root in sorted(groups):
        members = groups[root]
        if len(members) < 2:
            continue
        complete = [i for i in members if not sentences[i]["unfinished"]]
        base = complete[0] if complete else members[0]
        differences = []
        for i in members:
            if i == base or (i not in complete and complete):
                continue
            only_first, only_this = [], []
            for tag, a, b, c, d in SequenceMatcher(None, plain[base], plain[i], autojunk=False).get_opcodes():
                if tag != "equal":
                    only_first += plain[base][a:b]
                    only_this += plain[i][c:d]
            differences.append({"first": sentences[base]["id"], "this": sentences[i]["id"], "only_first": only_first, "only_this": only_this})
        takes.append({"id": f"t{len(takes) + 1}", "sentences": [sentences[i]["id"] for i in members], "complete": [sentences[i]["id"] for i in complete],
                      "differences": differences, "wording_differs": any(d["only_first"] or d["only_this"] for d in differences),
                      "meaning_differs": any(_keeps(language, w) for d in differences for w in d["only_first"] + d["only_this"])})
    return takes


def _compare_takes(takes, sentences, fillers, repeats):
    """Rank delivery only among takes of the same words. A cleaner line can be a retracted claim."""
    index = {s["id"]: i for i, s in enumerate(sentences)}
    for take in takes:
        rows = []
        for name in take["sentences"]:
            i = index[name]
            s, words = sentences[i], set(sentences[i]["words"])
            after = sentences[i + 1]["start"] - s["end"] if i + 1 < len(sentences) else None
            seconds = s["end"] - s["start"]
            rows.append({"sentence": name, "seconds": round(seconds, 2), "words_per_minute": round(len(s["text"].split()) / seconds * 60) if seconds > 0 and not s.get("has_untimed") else None,
                         "fillers": sum(f["word"] in words for f in fillers), "repeats": sum(words.issuperset(x["words"]) for x in repeats),
                         "long_pauses": len(s["pauses_inside"]), "whole": not s["unfinished"],
                         "room": not s.get("has_untimed") and all(gap is None or gap >= CLEAN_GAP for gap in (s["pause_before"], after))})
        best = max(range(len(rows)), key=lambda n: (rows[n]["whole"], -(rows[n]["fillers"] + rows[n]["repeats"] + rows[n]["long_pauses"]), rows[n]["room"], n))
        uncertain = any(sentences[index[name]].get("has_untimed") for name in take["sentences"])
        take["compare"], take["hear_first"] = rows, None if take["wording_differs"] or uncertain else rows[best]["sentence"]
    return takes


def _untimed(words):
    """Gaps in transcript order. The two surrounding sound edges are evidence, not assigned word times."""
    after, previous, missing = 0, None, []
    for word in words:
        if word.get("start") is None or word.get("end") is None:
            missing.append(word["text"])
            continue
        if missing:
            yield {"after": after, "before": word["start"], "words": missing, "after_word": previous}
            missing = []
        after, previous = word["end"], word["id"]
    if missing:
        yield {"after": after, "before": None, "words": missing, "after_word": previous}


def _touches(gap, start, end, kept=()):
    if any(w in kept for w in gap.get("shown_with", ())):
        return True  # Cutting exactly at a known word's edge still leaves its untimed neighbour in doubt.
    left, right = gap["after"], gap["before"]
    if right is None:
        return left < end
    return min(left, right) < end and max(left, right) >= start


def _gap_note(gap):
    return f'No word timing for “{" ".join(gap["words"])}” after {_clock(gap["after"])} in the source. Check the sound and alignment.'


def _wording(units, gaps):
    """Keep untimed words in sentence text and mark them on the sheet. Only timed IDs have positions."""
    shown = {u["id"]: u["text"].strip() for u in units}
    if not gaps:
        return units, shown
    positions = {u["id"]: i for i, u in enumerate(units)}
    said = [dict(u) for u in units]
    for gap in gaps:
        left = positions.get(gap["after_word"], -1)
        words = " ".join(gap["words"]).split()
        if not words:
            continue
        split = 0 if left < 0 else len(words)
        if 0 <= left < len(units) - 1:
            # “the [lake.] I” ends the first line. “Why? [Only] one” starts the next.
            context = [units[left]["text"].split()[-1], *words, units[left + 1]["text"].split()[0]]
            split = next((i for i, (a, b) in enumerate(zip(context, context[1:])) if _ends(a, b)), split)
        for i, part, prefix in ((left, words[:split], False), (left + 1, words[split:], True)):
            if not part:
                continue
            u, text = said[i], " ".join(part)
            gap.setdefault("shown_with", []).append(u["id"])
            u["has_untimed"] = True
            u["text"] = f"{text} {u['text']}" if prefix else f"{u['text']} {text}"
            word, mark = shown[u["id"]], f"[untimed: {text}]"
            shown[u["id"]] = f"{mark} {word}" if prefix else f"{word} {mark}"
    return said, shown


def read_speech(analysis):
    language = _language(analysis)
    units, has_words = _units(analysis)
    require(units, "No timed speech for this asset: transcribe it or import a transcript first", "needs_transcript")
    warnings = []
    untimed = list(_untimed(analysis.get("words", [])))
    gaps = {g["after_word"] for g in untimed} if has_words else set()
    said, texts = _wording(units, untimed if has_words else ())
    sentences = _sentences(said, language, gaps)
    warnings.extend(_gap_note(gap) for gap in untimed)
    if not has_words:
        warnings.append("No word times: lines follow the transcript's segments, and fillers and repeats cannot be placed. Use transcribe --word-times or align-words")
    if language not in MEANING:
        warnings.append(f"Language '{language}': no word lists, so negation, numbers in words, fillers and dependent openings are not marked; read for them")
    tokens = sum(len(s["text"].split()) for s in sentences)
    if tokens >= 40 and not _punctuated(said):
        warnings.append("Almost no punctuation in this transcript: lines follow pauses, not sentences, and 'unfinished' means little")
    fillers, repeats = [], []
    for i, unit in enumerate(units if has_words else ()):
        before = unit["start"] - units[i - 1]["end"] if i else CLEAN_GAP
        after = units[i + 1]["start"] - unit["end"] if i + 1 < len(units) else CLEAN_GAP
        missing_before = (units[i - 1]["id"] if i else None) in gaps
        if _is(FILLERS, language, unit["text"]):
            fillers.append({"word": unit["id"], "text": _bare(unit["text"]), "start": unit["start"], "end": unit["end"],
                            "clean_cut": not missing_before and unit["id"] not in gaps and before >= CLEAN_GAP - 1e-6 and after >= CLEAN_GAP - 1e-6})
        elif i and not missing_before and unit.get("speaker") == units[i - 1].get("speaker") and _bare(unit["text"]) and after is not None \
                and _bare(unit["text"]).casefold() == _bare(units[i - 1]["text"]).casefold() and not re.search(r"[.!?,;:]$", units[i - 1]["text"]):
            repeats.append({"words": [units[i - 1]["id"], unit["id"]], "text": f"{_bare(units[i - 1]['text'])} {_bare(unit['text'])}",
                            "start": units[i - 1]["start"], "end": unit["end"]})
    if has_words and not fillers and tokens >= 150 and language in FILLERS:
        warnings.append("Not one \"um\" in this transcript: recognisers usually leave fillers out of the text, so the speech can still have them; listen at the joins")
    whole = " " + " ".join(_bare(t).casefold() for s in sentences for t in s["text"].split()) + " "
    habits = {h: n for h in HABITS.get(language, ()) if (n := len(re.findall(rf"(?<= ){re.escape(h)}(?= )", whole))) >= 3}
    spoken = sum(s["end"] - s["start"] for s in sentences)
    return {"language": language, "word_times": has_words, **({"untimed": untimed} if untimed else {}),
            "texts": texts, "sentences": sentences, "takes": _compare_takes(_takes(sentences, language), sentences, fillers, repeats), "fillers": fillers,
            "repeats": repeats, "habits": habits, "words_per_minute": round(tokens / spoken * 60) if spoken > 0 and not gaps else None, "warnings": warnings,
            "review": "Text and times only. Listen before choosing a take: the last one is not always the best, and similar lines can be a deliberate list."}


def _clock(seconds):
    tenths = round(seconds * 10)
    return f"{tenths // 600}:{tenths // 10 % 60:02d}.{tenths % 10}"


def _with_pauses(sentence, texts):
    waits = {p["after_word"]: p["seconds"] for p in sentence["pauses_inside"]}
    if not waits and not sentence.get("has_untimed"):
        return sentence["text"]
    return " ".join(texts[w] + (f" ({waits[w]:.1f} s)" if w in waits else "") for w in sentence["words"])


def sheet(reading):
    """The reading as plain text: one line a sentence, for choosing lines by content."""
    take_of = {s: t for t in reading["takes"] for s in t["sentences"]}
    pace = f"{reading['words_per_minute']} words a minute" if reading["words_per_minute"] is not None else "timing incomplete"
    lines = [f"language {reading['language']}, {len(reading['sentences'])} lines, {pace}"]
    for s in reading["sentences"]:
        marks = []
        if s["unfinished"]: marks.append("unfinished")
        if s["leans_on_previous"]: marks.append("needs the line before")
        if s["id"] in take_of: marks.append("take " + take_of[s["id"]]["id"])
        if s["keep"]: marks.append("keep: " + ", ".join(s["keep"]))
        if s["pause_before"] and s["pause_before"] >= LONG_PAUSE:
            lines.append(f"      (pause {s['pause_before']:.1f} s)")
        who = f"{s['speaker']}: " if s["speaker"] else ""
        lines.append(f"{s['id']}  {_clock(s['start'])}-{_clock(s['end'])}  {who}{_with_pauses(s, reading['texts'])}" + (f"  [{'; '.join(marks)}]" if marks else ""))
    for t in reading["takes"]:
        lines.append(f"take {t['id']}: {', '.join(t['sentences'])}" + ("  MEANING DIFFERS" if t["meaning_differs"] else ""))
        if t["wording_differs"]:
            lines.append("  First check the wording against the recording, including what was said between takes. Was one a correction?")
        for row in t["compare"]:
            counted = [f"{row[k]} {k.replace('_', ' ')}" for k in ("fillers", "repeats", "long_pauses") if row[k]]
            pace = f"{row['words_per_minute']} words a minute" if row["words_per_minute"] is not None else "timing incomplete"
            facts = [f"{row['seconds']:.1f} s", pace, *counted] + ([] if row["whole"] else ["unfinished"]) + ([] if row["room"] else ["no room for a clean cut"])
            lines.append(f"  {row['sentence']}: {', '.join(facts)}" + ("  <- hear this one first" if row["sentence"] == t["hear_first"] else ""))
        for d in t["differences"]:
            if d["only_first"] or d["only_this"]:
                lines.append(f"  {d['first']} has [{' '.join(d['only_first'])}], {d['this']} has [{' '.join(d['only_this'])}]")
    if reading["fillers"]:
        clean = sum(f["clean_cut"] for f in reading["fillers"])
        lines.append(f"fillers: {len(reading['fillers'])}, of which {clean} have room for a clean cut")
    lines += [f"warning: {w}" for w in reading["warnings"]]
    return "\n".join(lines) + "\n"


def fit_to_sound(words, silences, duration):
    """(words, dropped): recogniser word times moved onto the sound.

    A recogniser hands out time without gaps, so a word before a pause seems to last through it and the pause disappears.
    Keep words on the side where most of their time lies. For words timed almost entirely in a pause,
    prefer a single sentence boundary there. Text and order stay."""
    ordered = [dict(w, end=min(w["end"], duration)) for w in words if w["start"] < duration - 0.02]
    kept, boundaries = [], set()
    for i, word in enumerate(ordered):
        if word["end"] > word["start"]:
            # A zero-duration token can still carry the full stop. Leave its time unknown.
            if kept and _ends(ordered[i - 1]["text"], word["text"]):
                boundaries.add(len(kept))
            kept.append(word)

    def margin(w):
        # Allow a little imprecision at the edge, at most a third of the estimated word.
        return min(CLEAN_GAP, (w["end"] - w["start"]) / 3)

    first = 0
    for silence in sorted(silences, key=lambda s: s["start"]):
        a, b = silence["start"], silence["end"]
        while first < len(kept) and kept[first]["end"] <= a:
            first += 1
        last = first
        while last < len(kept) and kept[last]["start"] < b:
            last += 1
        middle = (a + b) / 2
        split = first
        while split < last and a > 0.05 and (b >= duration - 0.05 or (kept[split]["start"] + kept[split]["end"]) / 2 < middle):
            split += 1
        if first < last and a > .05 and b < duration - .05:
            breaks = [i for i in range(max(1, first), min(len(kept), last + 1))
                      if i in boundaries and kept[i - 1]["end"] <= b + margin(kept[i - 1]) and kept[i]["start"] >= a - margin(kept[i])]
            if len(breaks) == 1:
                split = breaks[0]
        left, right = kept[first:split], kept[split:last]
        if left:
            _spread(left, max(0.0, min(left[0]["start"], a - sum(min(SHORT_WORD, w["end"] - w["start"]) for w in left))), a)
            _make_room(kept, first)
        if right:
            shortest = sum(min(SHORT_WORD, w["end"] - w["start"]) for w in right)
            _spread(right, b, min(duration, max(right[-1]["end"], b + shortest)))
            for following in range(last, len(kept)):
                if kept[following]["start"] >= kept[following - 1]["end"]:
                    break
                kept[following]["start"] = kept[following - 1]["end"]
                kept[following]["end"] = max(kept[following]["end"], kept[following]["start"] + 0.02)
    return [dict(w, start=round(w["start"], 3), end=round(w["end"], 3)) if w["end"] - w["start"] >= 0.002
            else dict(w, start=None, end=None) for w in ordered], len(words) - len(ordered)


def _spread(words, low, high):
    """Give the words the stretch low..high; one that already fits keeps its own inner edge."""
    if len(words) == 1:
        word, shortest = words[0], min(SHORT_WORD, words[0]["end"] - words[0]["start"], high - low)
        start = max(low, min(word["start"], high - shortest))
        word.update(start=start, end=max(start + shortest, min(word["end"], high)))
        return
    lengths = [max(0.02, w["end"] - w["start"]) for w in words]
    at, scale = low, (high - low) / sum(lengths)
    for word, length in zip(words, lengths):
        word["start"], word["end"] = at, at + length * scale
        at = word["end"]


def _make_room(words, index):
    """Shorten earlier words when a later one had to start sooner."""
    while index and words[index - 1]["end"] > words[index]["start"]:
        before = words[index - 1]
        before["end"] = words[index]["start"]
        if before["start"] < before["end"] - 0.02:
            break
        before["start"] = max(0.0, before["end"] - 0.02)
        index -= 1


def line_index(analysis):
    """One reading and its positions, local to a single assembly."""
    reading = read_speech(analysis)
    require(reading["word_times"], "Cutting by lines needs word times: use transcribe --word-times or align-words", "needs_word_times")
    units, _ = _units(analysis)
    return reading, {s["id"]: i for i, s in enumerate(reading["sentences"])}, units, {u["id"]: i for i, u in enumerate(units)}


def expand_lines(analysis, lines, drop=(), tighten=None, duration=None, *, index=None):
    """(cuts, warnings): numbered lines of the reading as source in and out seconds.

    One passage is one cut; a dropped word, or a pause longer than `tighten` seconds, opens a new one."""
    require(isinstance(lines, str) and (match := re.fullmatch(r"(s\d+)(?:-(s\d+))?", lines.replace(" ", ""))),
            "lines: expected one line or a range from read-speech, such as \"s013\" or \"s004-s006\"")
    require(tighten is None or (type(tighten) in (int, float) and LEAD + TAIL <= tighten <= 60),
            f"tighten: expected seconds from {LEAD + TAIL} to 60 (a shortened pause keeps {LEAD + TAIL} s)")
    require(isinstance(drop, (list, tuple)) and all(isinstance(w, str) for w in drop), "drop: expected a list of word ids from read-speech")
    reading, order, units, place = index or line_index(analysis)
    first, last = match[1], match[2] or match[1]
    for name in (first, last):
        require(name in order, f"lines: no line {name} in this transcript; it has {reading['sentences'][0]['id']}-{reading['sentences'][-1]['id']}")
    require(order[first] <= order[last], f"lines: {first}-{last} is out of order; give two items to swap lines")
    chosen = [w for s in reading["sentences"][order[first]:order[last] + 1] for w in s["words"]]
    selected, dropped = set(chosen), set(drop)
    for word in drop:
        require(word in selected, f"drop: {word} is not a word of {lines}")
    kept = [place[w] for w in chosen if w not in dropped]
    require(kept, f"{lines}: drop leaves nothing to hear")
    missing = {g["after_word"] for g in reading.get("untimed", [])}
    passages = [[kept[0]]]
    for a, b in zip(kept, kept[1:]):
        if b != a + 1 or (tighten is not None and units[a]["id"] not in missing and units[b]["start"] - units[a]["end"] > tighten):
            passages.append([])
        passages[-1].append(b)
    cuts, warnings = [], []
    for take in reading["takes"]:
        if take["wording_differs"] and any(order[first] <= order[s] <= order[last] for s in take["sentences"]):
            warnings.append(f"{lines}: the wording differs across {', '.join(take['sentences'])}. Check for a correction before using this take.")
    for number, passage in enumerate(passages):
        a, b = passage[0], passage[-1]
        before = units[a - 1]["end"] if a else 0.0
        after = units[b + 1]["start"] if b + 1 < len(units) else (duration if duration is not None else units[b]["end"] + END_TAIL)
        cuts.append({"in": round(max(0.0, min(units[a]["start"], max(before, units[a]["start"] - LEAD))), 3),
                     "out": round(max(units[b]["end"], min(after, units[b]["end"] + (END_TAIL if number == len(passages) - 1 else TAIL))), 3),
                     "text": " ".join(reading["texts"][units[i]["id"]] for i in passage)})
        for edge, room, word in (("before", units[a]["start"] - before if a else CLEAN_GAP, a), ("after", after - units[b]["end"] if b + 1 < len(units) else CLEAN_GAP, b)):
            if room < CLEAN_GAP - 1e-6:
                warnings.append(f"{lines}: no pause {edge} \"{units[word]['text'].strip()}\"; the cut sits right at the word, listen to it")
    kept_ids = selected - dropped
    warnings.extend(f"{lines}: {_gap_note(gap)}" for gap in reading.get("untimed", [])
                    if any(_touches(gap, cut["in"], cut["out"], kept_ids) for cut in cuts))
    return cuts, warnings


def _heard_spans(project, seq):
    """Every stretch of transcribed source sound the sequence plays, in timeline order; stretches that continue each other are one."""
    fps, spans = ratio(seq["fps"]), []
    for lane in ("clips", "audio"):
        for event in seq.get(lane, []):
            if event.get("mute") or event.get("freeze") or event["asset"] not in project.get("analyses", {}):
                continue
            start, length = span_seconds(project["assets"][event["asset"]], event, fps)
            at = event_start(event, seq)
            spans.append({"asset": event["asset"], "from": float(start), "to": float(start + length),
                          "at": at, "until": at + event["duration"], "events": [event["id"]], "parts": [(at, float(start), event)]})
    spans.sort(key=lambda s: s["at"])
    joined = []
    for span in spans:
        last = joined[-1] if joined else None
        if last and last["until"] == span["at"] and last["asset"] == span["asset"] and abs(last["to"] - span["from"]) <= float(1 / fps):
            last["to"], last["until"] = span["to"], span["until"]
            last["events"] += span["events"]
            last["parts"] += span["parts"]
        else:
            joined.append(span)
    return joined, fps


def check_speech(project, sequence_id):
    from fc_captions import WordTimes
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    spans, fps = _heard_spans(project, seq)
    require(spans, "No heard clip on this sequence has a transcript", "needs_transcript")
    readings, findings, heard, skipped = {}, [], [], []
    for asset in {s["asset"] for s in spans}:
        reading = read_speech(project["analyses"][asset])
        if reading["word_times"]:
            units, _ = _units(project["analyses"][asset])
            readings[asset] = {"language": reading["language"], "sentences": reading["sentences"], "untimed": reading.get("untimed", []),
                               "units": {u["id"]: u for u in units}, "texts": reading["texts"], "times": WordTimes(units),
                               "position": {u["id"]: i for i, u in enumerate(units)},
                               "of": {w: i for i, s in enumerate(reading["sentences"]) for w in s["words"]},
                               "spare": {f["word"] for f in reading["fillers"]} | {r["words"][0] for r in reading["repeats"]},
                               "takes": [set(t["sentences"]) for t in reading["takes"]]}
        else:
            skipped.append(asset)
    require(readings, "The check needs word times: use transcribe --word-times or align-words", "needs_word_times")

    def report(code, span, words, message, at=None):
        frame = span["at"] if at is None else at
        findings.append({"code": code, "at_seconds": round(float(Fraction(frame) / fps), 3), "events": span["events"], "words": words, "message": message})

    lines = []          # (span, reading, heard word ids)
    for span in spans:
        r = readings.get(span["asset"])
        if r is None:
            continue
        ids = []
        for u, _ in r["times"].near(span["from"], span["to"]):
            word_id = u["id"]
            middle = (u["start"] + u["end"]) / 2
            if span["from"] <= middle < span["to"]:
                ids.append(word_id)
            if word_id not in r["spare"]:
                for edge, at in ((span["from"], span["at"]), (span["to"], span["until"])):
                    if u["start"] + EDGE < edge < u["end"] - EDGE:
                        report("cut_inside_word", span, [u["text"]], f"The cut falls inside \"{u['text']}\"", at)
        if r["untimed"]:
            kept = set(ids)
            for gap in r["untimed"]:
                if _touches(gap, span["from"], span["to"], kept):
                    # Seek to a known neighbour, never assign the missing word a time.
                    target = gap["after"] if gap["after_word"] is not None else gap["before"]
                    at, start, event = next((part for part in reversed(span["parts"]) if part[1] <= target), span["parts"][0])
                    offset = timeline_offset(event, max(0, target - start), fps)
                    report("unknown_timing", span, gap["words"], _gap_note(gap), at + min(event["duration"], offset))
        if ids:
            lines.append((span, r, ids))
    # Only forward pieces of the same sentence can complete this use of a quote.
    occurrences = []
    last_position = None
    previous = None     # (asset, reading, last heard word id)
    for span, r, ids in lines:
        asset, sentences = span["asset"], r["sentences"]
        text = " ".join(r["texts"][word_id] for word_id in ids)
        opening = sentences[r["of"][ids[0]]]
        starts_whole = ids[0] in _lead(opening, r)
        if starts_whole and opening["leans_on_previous"]:
            before = r["of"][ids[0]] - 1
            if not (previous and previous[0] == asset and r["of"][previous[2]] == before):
                report("starts_without_context", span, [r["units"][ids[0]]["text"]], f"\"{opening['text']}\" leans on the line before it, which is not heard before it")
        if previous:
            p_asset, p_r, p_word = previous
            last = p_r["sentences"][p_r["of"][p_word]]
            tail_missing = p_word not in _tail(last, p_r)
            if tail_missing and (p_asset != asset or last is not opening):
                report("sentences_spliced", span, [], f"\"{last['text']}\" is cut before its end and runs into \"{opening['text']}\"")
        for word in ids:
            index = r["of"][word]
            position = r["position"][word]
            key = asset, index
            if not occurrences or occurrences[-1][0] != key or position <= last_position:
                occurrences.append((key, r, {}))
            occurrences[-1][2][word] = span
            last_position = position
        for index in dict.fromkeys(r["of"][w] for w in ids):
            s = sentences[index]
            if index and not s["text"].rstrip("\"'”’»)").endswith("?") and starts_whole and index == r["of"][ids[0]] and sentences[index - 1]["text"].rstrip("\"'”’»)").endswith("?") \
                    and (sentences[index - 1]["speaker"] != s["speaker"] or s["speaker"] is None) and previous:
                question = previous[1]["sentences"][previous[1]["of"][previous[2]]]
                if question["text"].rstrip("\"'”’»)").endswith("?") and question is not sentences[index - 1]:
                    report("answer_under_another_question", span, [], f"\"{s['text']}\" answered \"{sentences[index - 1]['text']}\", not \"{question['text']}\"")
        heard.append({"at_seconds": round(float(Fraction(span["at"]) / fps), 3), "asset": asset, "events": span["events"], "text": text})
        previous = (asset, r, ids[-1])
    for (_, index), r, kept in occurrences:
        s = r["sentences"][index]
        missing = [w for w in s["words"] if w not in kept and w not in r["spare"]]
        if missing:
            important = [w for w in missing if _keeps(r["language"], r["units"][w]["text"])]
            lost = [_bare(r["units"][w]["text"]) for w in important]
            gone = " ".join(r["units"][w]["text"] for w in missing)
            # A quote can cross several cuts. Point to the one that loses the first important word.
            position = r["position"][(important or missing)[0]]
            before = next((kept[w] for w in reversed(kept) if r["position"][w] < position), None)
            span = before or next(iter(kept.values()))
            report("meaning_word_removed" if lost else "sentence_shortened", span, lost, f"\"{s['text']}\" loses \"{gone}\"",
                   span["until"] if before else span["at"])
    for n, (span, r, ids) in enumerate(lines):
        last_index = r["of"][ids[-1]]
        s = r["sentences"][last_index]
        if not s["unfinished"] or ids[-1] not in _tail(s, r) or last_index + 1 >= len(r["sentences"]):
            continue
        after = r["sentences"][last_index + 1]
        follows = n + 1 < len(lines) and lines[n + 1][0]["asset"] == span["asset"] and r["of"][lines[n + 1][2][0]] == last_index + 1
        restarted = any({s["id"], after["id"]} <= take for take in r["takes"])
        if not follows and not restarted and after["speaker"] == s["speaker"]:
            report("thought_cut_off", span, after["keep"], f"\"{s['text']}\" goes on after a pause with \"{after['text']}\", which is not heard", span["until"])
    merged = []
    for h in heard:         # neighbouring pieces read as one line, with | at each join
        if merged and merged[-1]["asset"] == h["asset"]:
            merged[-1]["text"] += " | " + h["text"]
            merged[-1]["events"] += h["events"]
        else:
            merged.append(dict(h, events=list(h["events"])))
    findings.sort(key=lambda f: f["at_seconds"])
    return {"status": "read_the_findings" if findings else "no_findings", "sequence": sequence_id, "heard": merged, "findings": findings,
            "not_checked": sorted(skipped),
            "word_timing": {a: project["analyses"][a].get("timing", "unknown") for a in sorted(readings)},
            "review": "Findings are places to read and hear, not verdicts; a join can also change meaning in ways that no word list shows. Read `heard` as the viewer hears it."}


def _lead(sentence, r):
    """The word ids a sentence may start on without losing anything but fillers."""
    allowed = []
    for w in sentence["words"]:
        allowed.append(w)
        if w not in r["spare"]:
            break
    return allowed


def _tail(sentence, r):
    allowed = []
    for w in reversed(sentence["words"]):
        allowed.append(w)
        if w not in r["spare"]:
            break
    return allowed
