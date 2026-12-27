"""Cutting to a song: shot ends named in bars and beats of the music map, and a check of where finished cuts fall.

Every cut is computed from the song's own time and rounded once, so rounding never adds up over a film. The map comes from
`beats` (`music_map.py`); this module trusts its bar lines and repeats its doubts."""
from __future__ import annotations

import bisect
import copy
import tempfile
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
from statistics import median

from fc_core import confined, event_start, integer, keys, number, pace, ratio, require, round_boundary, source_clock, span_seconds
from fc_time import source_offset, timeline_offset, visible_clips

SOUND_MAP = "framecore-sound-map/1"
MUSIC_FIELDS = ("asset", "beats", "from", "from_bar", "lead_frames", "gain_db", "fade", "id")
END_FIELDS = ("bars", "beats", "until")
# The limits below are frames at 30 a second and slower; a faster film gets as many more, so the time stays the same.
EARLY, LATE = 3.55, 1.05        # frames around a beat that still read as on it: a slightly early picture is punch, a late one is sloppy
HALF = 1.55                     # frames around the middle between two beats
EVEN_RUN = 8                    # shots of one length in a row
DRIFT = 1.5                     # frames of steady slip between the first and the last third


def _exact(seconds):
    return Fraction(str(seconds))


class Song:
    """A music map laid against a timeline: song second `start` plays on frame `at`."""

    def __init__(self, grid, fps, start=Fraction(0), at=0, lead=0):
        require(grid.get("beats") and grid.get("bars"), "This song has no steady beats to count; cut with in and out seconds, or give beats a known --bpm", "no_beats")
        self.pace = pace(fps)
        self.grid, self.fps, self.start, self.at, self.lead = grid, fps, start, at, lead
        self.speed, self.ramp = 1, None
        self.beats = [_exact(b) for b in grid["beats"]]
        self.sections = [(_exact(s["start"]), _exact(s["end"]), s) for s in grid.get("sections", [])]
        self.lines = [_exact(b["start"]) for b in grid["bars"]] + [_exact(grid["bars"][-1]["end"])]
        self.numbers = [b["bar"] for b in grid["bars"]] + [grid["bars"][-1]["bar"] + 1]
        # The last bar line ends the last beat even when the map has a partial bar.
        last = bisect.bisect_left(self.beats, self.lines[-1] - Fraction(1, 100))
        self.ends = self.beats[:last] + self.lines[-1:]

    def excerpt(self, event, at, start, length):
        """Each played piece has its own clock but reads the same beat and bar tables."""
        part = copy.copy(self)
        part.at, part.start, part.end = at, start, start + length
        # fit-music represents a constant pitch change by two equal speed keys.
        curve = event.get("speed_curve", [])
        speed = curve[0]["speed"] if curve else event.get("speed")
        part.speed = ratio(speed) if speed else 1
        part.ramp = event if any(ratio(k["speed"]) != part.speed for k in curve) else None
        return part

    def second(self, ref, name):
        """Song seconds of a reference: a number, {"bar": 9} or {"bar": 9, "beat": 3}."""
        if type(ref) in (int, float):
            number(ref, name, 0, 86400)
            return _exact(ref)
        keys(ref, ("bar", "beat"), ("bar",))
        bar = integer(ref["bar"], f"{name} bar", 1)
        require(bar in self.numbers, f"{name}: the song has bars {self.numbers[0]} to {self.numbers[-2]}; bar {self.numbers[-1]} names its last bar line")
        place = self.numbers.index(bar)
        beat = integer(ref.get("beat", 1), f"{name} beat", 1)
        if beat == 1:
            return self.lines[place]
        require(place < len(self.lines) - 1, f"{name}: bar {bar} is the last bar line and has no beats")
        first = bisect.bisect_left(self.beats, self.lines[place] - Fraction(1, 100))
        stop = bisect.bisect_left(self.beats, self.lines[place + 1] - Fraction(1, 100))
        require(beat <= stop - first, f"{name}: bar {bar} has {stop - first} beats")
        return self.beats[first + beat - 1]

    def source(self, frame):
        if self.ramp:
            return self.start + source_offset(self.ramp, frame - self.at, self.fps)
        return self.start + Fraction(frame - self.at) * self.speed / self.fps

    def offset(self, second):
        """Frame distance to a beat, without clamping neighbours just outside the played excerpt."""
        if self.ramp and second > self.start:
            if second > self.end:
                speed = ratio(self.ramp["speed_curve"][-1]["speed"])
                return self.ramp["duration"] + (second - self.end) * self.fps / speed
            return timeline_offset(self.ramp, second - self.start, self.fps)
        return (second - self.start) * self.fps / self.speed

    def frame(self, second):
        return self.at + round_boundary(self.offset(second)) - self.lead

    def beat_position(self, frame):
        """Fractional beat on the played map. Allow rounding to the first and last mapped frames."""
        second = self.source(frame)
        i = bisect.bisect_right(self.ends, second) - 1
        if i < 0:
            return 0 if frame == self.frame(self.ends[0]) else None
        if i == len(self.ends) - 1:
            return i if frame == self.frame(self.ends[-1]) else None
        return i + (second - self.ends[i]) / (self.ends[i + 1] - self.ends[i])

    def end_of(self, item, position, name):
        """The frame on which the shot that begins at `position` ends."""
        given = [f for f in END_FIELDS if f in item]
        require(len(given) == 1 and not any(f in item for f in ("out", "seconds", "lines")),
                f"{name}: give one of bars, beats, until, or out (seconds or lines without the music)")
        if given[0] == "until":
            second = self.second(item["until"], f"{name} until")
            require(self.frame(second) > position, f"{name}: the film is already past {item['until']} of the song when this shot begins")
            return self.frame(second)
        count = integer(item[given[0]], f"{name} {given[0]}", 1)
        marks = self.lines if given[0] == "bars" else self.ends
        # Compare after rounding. More than one pulse can land on the current frame.
        first = bisect.bisect_right(marks, position, key=self.frame)
        require(first + count <= len(marks), f"{name}: only {len(marks) - first} {given[0]} are left in the song's map after this point")
        return self.frame(marks[first + count - 1])

    def place(self, frame):
        """Where in the song a cut falls; `off_frames` is negative when the picture is early."""
        second = self.source(frame)
        i = bisect.bisect_left(self.beats, second)
        neighbours = [(b, frame - self.at - self.offset(b)) for b in self.beats[max(0, i - 1):i + 1]]
        near, delta = min(neighbours, key=lambda item: abs(item[1]))
        off = float(delta)
        row = {"song_seconds": round(float(second), 3), "bar": None, "beat": None, "section": None, "off_frames": round(off, 1)}
        on_beat = -EARLY * self.pace <= off <= LATE * self.pace
        inside = near if on_beat else second
        line = bisect.bisect_right(self.lines, inside + Fraction(1, 100)) - 1
        if 0 <= line < len(self.lines):
            first = bisect.bisect_left(self.beats, self.lines[line] - Fraction(1, 100))
            stop = bisect.bisect_right(self.beats, inside + Fraction(1, 100))
            row.update(bar=self.numbers[line], beat=stop - first or 1)
        within = inside + Fraction(1, 100)
        for start, end, s in self.sections:
            if start <= within < end:
                row["section"] = s["letter"]
        if on_beat:
            row["place"] = "bar" if row["beat"] == 1 else "beat"
        else:
            j = bisect.bisect_right(self.beats, second)
            middle = (self.beats[j - 1] + self.beats[j]) / 2 if 0 < j < len(self.beats) else None
            if middle is not None and abs(float(frame - self.at - self.offset(middle))) <= HALF * self.pace:
                row["place"] = "half_beat"
            else:
                row["place"] = "outside_the_map" if not self.beats[0] <= second <= self.lines[-1] else "late" if off > 0 else "early"
        return row


def music_track(asset):
    """Additional evidence needed when the file alone does not identify the sound on the picture clock."""
    probe = asset["probe"]
    audio = [s for s in probe.get("streams", []) if s.get("codec_type") == "audio"]
    track = {}
    if len(audio) > 1 or (audio and abs(float(audio[0].get("start_time") or 0) - float(source_clock(asset)[1])) > .00001):
        track["audio_index"] = probe["audio_index"]
    if asset.get("voice"):
        track["voice_hash"] = asset["voice"]["sha256"]
    return track


def same_track(asset, grid):
    if asset["sha256"] != grid.get("source_hash"):
        return False
    track = music_track(asset)
    return all(grid.get(k) == track.get(k) for k in ("audio_index", "voice_hash"))


@contextmanager
def music_source(root, asset, seconds=900):
    """The shared beat mapper expects a single track starting at zero. Prepare just its window when needed."""
    from fc_audio import audio_input
    from fc_media import ffmpeg
    if not music_track(asset):
        yield confined(root, asset["path"], True)
        return
    probe = asset["probe"]
    length = min(probe["duration"], seconds)
    recording = next(s for s in probe["streams"] if s["index"] == probe["audio_index"])
    codec = "pcm_s16le" if not asset.get("voice") and recording.get("sample_fmt") == "s16" else "pcm_f32le"
    with tempfile.TemporaryDirectory(prefix="framecut-song-") as folder:
        target = Path(folder) / "song.wav"
        opened, stream, filters = audio_input(root, asset, 0, Fraction(str(length)), 48000)
        ffmpeg([*opened, "-map", f"0:{stream}", "-vn", "-af", ",".join(filters),
                "-ac", "1", "-c:a", codec, "-t", str(length), str(target)])
        yield target


def song_map(grid):
    """The song's map, also out of an Earshot sound map (`framecore-sound-map/1`), which carries the same map in `music`."""
    if not isinstance(grid, dict) or grid.get("schema") != SOUND_MAP:
        return grid
    song = grid.get("music")
    require(isinstance(song, dict), "music: this sound map holds no music; run beats on the song, or map it again with --music always", "no_beats")
    doubts = [] if song.get("pulse") == "clear" else ["low_confidence: the pulse is faint or missing; listen to beats --click before cutting to it."]
    return {**song, "source_hash": grid["file"]["sha256"], "warnings": [*doubts, *song.get("warnings", []), *(w for w in grid.get("warnings", []) if w.startswith("music_under_voice"))]}


def open_music(project, music, grid, fps):
    """(song, audio item, warnings) for the `music` part of an assembly list."""
    keys(music, MUSIC_FIELDS, ("asset", "beats"))
    require(music["asset"] in project["assets"], f"music: unknown asset {music['asset']}; ingest it first")
    grid = song_map(grid)
    require(isinstance(grid, dict) and grid.get("beats") is not None, "music: give the file that beats wrote for this song, or an Earshot sound map of it")
    require(same_track(project["assets"][music["asset"]], grid),
            "music: this beats file belongs to another audio file or track. Run beats on the selected sound.", "stale_source")
    require(not ("from" in music and "from_bar" in music), "music: start the song with from (seconds) or from_bar, not both")
    song = Song(grid, fps, lead=integer(music.get("lead_frames", 0), "music lead_frames", 0, 6))
    if "from_bar" in music:
        song.start = song.second({"bar": music["from_bar"]}, "music from_bar")
    elif "from" in music:
        song.start = song.second(music["from"], "music from")
    item = {"id": music.get("id", "music"), "asset": music["asset"], "bus": "music", "at": 0, "in": float(song.start), "until_end": True,
            **{k: music[k] for k in ("gain_db", "fade") if k in music}}
    warnings = [f"music: {w}" for w in grid.get("warnings", [])]
    if (grid.get("meter") or {}).get("confidence") == "uncertain":
        warnings.append("music: the downbeat is uncertain, so bars may start on the wrong beat; listen to beats --click, then fix it with --downbeat-at")
    return song, item, warnings


def fit_fade(duration, lap):
    """Lower only the end of the first piece, leaving the opening attack intact."""
    return {"gain_db": [{"frame": duration - lap, "value": 0}, {"frame": duration, "value": -40}]}


def previous_music(seq, event_id):
    """Replace the named event and its chain of fitted blends. Numbered IDs alone can be unrelated sounds."""
    remaining = {e["id"]: e for e in seq.get("audio", [])}
    head = remaining.pop(event_id, None)
    if not head:
        return list(remaining.values()), []
    replaced = [event_id]
    fps = ratio(seq["fps"])
    lap = max(1, round(fps / 30))
    if head.get("bus") == "music" and head.get("keyframes") == fit_fade(head["duration"], lap):
        previous = head
        while "start" in previous:
            part = remaining.get(f"{event_id}-{len(replaced) + 1}")
            if (not part or part["asset"] != head["asset"] or part.get("bus") != "music"
                    or part.get("start") != previous["start"] + previous["duration"] - lap
                    or part.get("fade") != float(lap / fps)):
                break
            replaced.append(part["id"])
            previous = remaining.pop(part["id"])
    return list(remaining.values()), replaced


def _sounds(project, seq, remaining):
    for event in [*seq["clips"], *remaining]:
        if not event.get("mute") and not event.get("freeze") and project["assets"][event["asset"]]["probe"].get("has_audio"):
            yield event


def music_overlaps(project, seq, remaining, start, end):
    """Check the proposed cue against existing music on the picture and the independent audio lane."""
    for event in _sounds(project, seq, remaining):
        if event.get("bus") != "music":
            continue
        at = event_start(event, seq)
        if at < end and at + event["duration"] > start:
            yield f"music_overlap: {event['id']} also plays music at frame {max(at, start)}. Listen there and check whether the blend is intended."


def _drifts(offsets, period, pace=1):
    """Frames of steady slip over the film, or None. Offsets are unwrapped, because a cut that slips far lands near the next beat."""
    if len(offsets) < 6:
        return None
    run = [offsets[0][1]]
    for _, off in offsets[1:]:
        run.append(off + period * round((run[-1] - off) / period))
    third = len(run) // 3
    slip = median(run[-third:]) - median(run[:third])
    if abs(slip) <= DRIFT * pace:
        return None
    xs = [x for x, _ in offsets]
    mx, my = sum(xs) / len(xs), sum(run) / len(run)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, run)) / (sum((x - mx) ** 2 for x in xs) or 1)
    return slip if max(abs(y - my - slope * (x - mx)) for x, y in zip(xs, run)) <= 1.2 * pace else None


def check_music(project, sequence_id, grid):
    """Where every picture cut of a sequence falls in the song that plays under it."""
    grid = song_map(grid)
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    fps = ratio(seq["fps"])
    sounds = list(_sounds(project, seq, seq.get("audio", [])))
    tracks = {e["asset"] for e in sounds}
    matches = {name for name in tracks if same_track(project["assets"][name], grid)}
    playing = [e for e in sounds if e["asset"] in matches]
    # An explicit score takes precedence over a sting or camera sound cut from the same recording.
    playing = [e for e in playing if e.get("bus") == "music"] or playing
    require(playing, "The song of this beats file does not play in the sequence. Run beats on the selected track.", "stale_source")
    songs = []
    score = Song(grid, fps)
    for event in sorted(playing, key=lambda e: event_start(e, seq)):
        start, length = span_seconds(project["assets"][event["asset"]], event, fps)
        at = event_start(event, seq)
        songs.append((at, at + event["duration"], score.excerpt(event, at, start, length)))
    clips = visible_clips(project, seq)
    moments = [(c["id"], c["start"] + c.get("transition", 0)) for c in clips]
    cuts = []
    for clip_id, frame in moments[1:]:
        song = next((s for a, b, s in songs if a <= frame < b), None)
        if song is not None:
            cuts.append({"clip": clip_id, "frame": frame, "seconds": round(float(frame / fps), 3), **song.place(frame)})
    findings = []

    def report(code, message, clips=()):
        findings.append({"code": code, "clips": list(clips), "message": message})

    off = [c for c in cuts if c["place"] in ("late", "early")]
    if off:
        report("off_the_beat", f"{len(off)} of {len(cuts)} cuts miss the beat: " + ", ".join(f"{c['clip']} {abs(c['off_frames'])} frames {c['place']}" for c in off[:12]), [c["clip"] for c in off])
    beats = score.beats
    beat = median(b - a for a, b in zip(beats, beats[1:]))
    period = float(beat * fps / songs[0][2].speed)
    slip = _drifts([(c["frame"], c["off_frames"]) for c in cuts if c["place"] != "outside_the_map"], period) if len(songs) == 1 else None
    if slip:
        report("drift", f"The cuts slip by about {abs(slip):.0f} frames against the song from beginning to end: lengths were added up instead of computed from the song. Name shot ends in bars or beats")
    for at, end, song in songs:
        for second, _, s in song.sections:
            if not song.start < second < song.end:
                continue
            frame = song.frame(second)
            period = float(song.offset(second + beat / 2) - song.offset(second - beat / 2))
            if at + period < frame < end - period and not any(abs(m - frame) <= period / 2 for _, m in moments):
                report("section_without_cut", f"Part {s['letter']} (bar {s['bars'][0]}, {float(Fraction(frame) / fps):.2f} s) begins inside a shot; a change of part usually wants a new picture, or a movement on that beat")

    def played(a, b):
        """Count local beats, counting a crossfade between fitted pieces only once."""
        count = Fraction(0)
        for at, end, song in songs:
            left, right = max(at, a), min(end, b)
            if left < right:
                first, last = song.beat_position(left), song.beat_position(right)
                if first is None or last is None:
                    return None
                count += last - first
                a = right
            if a >= b:
                break
        return round(2 * count) / 2 if count else None

    ends = [m for _, m in moments[1:]] + [seq["duration"]]
    lengths = [played(a, b) for (_, a), b in zip(moments, ends)]
    run = 0
    for i in range(1, len(lengths) + 1):
        if i == len(lengths) or lengths[i] != lengths[run]:
            if i - run >= EVEN_RUN and lengths[run] is not None:
                report("even_rhythm", f"{i - run} shots in a row last {lengths[run]:g} beats; vary the length unless the sameness is the idea", [moments[k][0] for k in range(run, i)])
            run = i
    count = lambda *places: sum(c["place"] in places for c in cuts)
    return {"status": "review_findings" if findings else "no_findings", "sequence": sequence_id, "cuts_on_bar": count("bar"), "cuts_on_beat": count("beat"),
            "cuts_on_half_beat": count("half_beat"), "cuts_off": len(off), "cuts_outside_the_map": count("outside_the_map"), "findings": findings, "cuts": cuts,
            "shot_beats": [{"clip": m[0], "beats": n} for m, n in zip(moments, lengths)],
            "review": "Measured against the map, which can be wrong about the downbeat, and not against your ear. A cut off the beat can be right: on an action, a word or an accent."}
