"""The whole edit for an editor's own program: `timeline.xml` (Final Cut Pro 7 XML, read by Premiere Pro and DaVinci Resolve) and
`timeline.otio` (OpenTimelineIO), written here without a library.

Both start from one list of placed pieces. The XML carries cuts, dissolves, speed and ramps, framing with its keyframes, picture in
picture, every sound with its level curve (fades and the music stepping back under speech included) and markers. OTIO has no field for
framing or levels, so it carries the cuts, dissolves, constant speed, tracks and markers. What neither can hold is returned as a list."""
from __future__ import annotations

import math
import re
import shutil
import xml.etree.ElementTree as ET
from fractions import Fraction
from urllib.parse import quote

from fc_core import confined, event_start, ratio, round_boundary, span_seconds
from fc_time import parameters, remainder, source_offset, speed_points, value_at

TICKS = 254016000000                 # Premiere's own clock, exact for every frame rate and sample rate in use
LOUDEST = 10 ** (12 / 20)            # both programs stop at +12 dB on a clip
ATTACH = "DEFAULT_MEDIA"


# --- levels and moves as keyframes ---

def simplify(points, tolerances):
    """The fewest of `points` [(frame, (values))] whose straight lines stay within `tolerances` of all of them."""
    if len(points) < 3:
        return points[:1] if len(points) == 2 and all(abs(a - b) <= t for a, b, t in zip(points[0][1], points[1][1], tolerances)) else points
    keep, stack = {0, len(points) - 1}, [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        (a, x), (b, y) = points[first], points[last]
        worst, at = 1.0, None
        for n in range(first + 1, last):
            frame, values = points[n]
            u = (frame - a) / (b - a)
            off = max(abs(p + (q - p) * u - v) / t for p, q, v, t in zip(x, y, values, tolerances))
            if off > worst:
                worst, at = off, n
        if at is not None:
            keep.add(at)
            stack += [(first, at), (at, last)]
    chosen = [points[n] for n in sorted(keep)]
    return chosen[:1] if len(chosen) == 2 and all(abs(a - b) <= t for a, b, t in zip(chosen[0][1], chosen[1][1], tolerances)) else chosen


def moments(event, names, extra=()):
    """The local frames where a curve can bend: every frame while a key moves, and the given ones."""
    length, offset, frames = event["duration"], event.get("keyframe_offset", 0), {0, event["duration"] - 1, *extra}
    for name in names:
        points = event.get("keyframes", {}).get(name, [])
        for a, b in zip(points, points[1:]):
            if a["value"] != b["value"]:
                frames.update(range(a["frame"] - offset, b["frame"] - offset + 1))
    return sorted(f for f in frames if 0 <= f <= length)


def shape(asset, event, delivery, window):
    """Where the source stands in the frame: [(frame, scale %, centre x, centre y, turn, opacity %, crop left, top, right, bottom %)].

    The centre is told the way Premiere writes it: the distance from the middle of the frame, in widths and heights of the source."""
    from fc_picture import effective_event, geometry
    event = effective_event(event, delivery)
    p = asset["probe"]
    gw, gh = geometry(asset)
    wide, high = (p["height"], p["width"]) if abs(p.get("rotation", 0)) % 180 == 90 else (p["width"], p["height"])
    sharper = max(gw, gh) / max(wide, high)                   # the engine works at 4096 at most; an editor shows the file's own pixels
    ox, oy, width, height = window
    x0, y0, w, h = event.get("crop", [0, 0, 1, 1])
    fit = max if event.get("fit", delivery.get("fit", "contain")) == "cover" else min
    rows = []
    for frame in moments(event, ("x", "y", "scale", "rotation", "opacity", "zoom", "pan_x", "pan_y")):
        v = parameters(event, frame)
        cw, ch = w / v["zoom"], h / v["zoom"]
        x, y = x0 + (w - cw) * v["pan_x"], y0 + (h - ch) * v["pan_y"]
        scale = fit(width / (cw * gw), height / (ch * gh)) * v["scale"]
        cx, cy = ox + width * (.5 + v["x"]), oy + height * (.5 + v["y"])
        turn = math.radians(v["rotation"])
        dx, dy = (.5 - x - cw / 2) * gw * scale, (.5 - y - ch / 2) * gh * scale
        mx, my = cx + dx * math.cos(turn) - dy * math.sin(turn), cy + dx * math.sin(turn) + dy * math.cos(turn)
        crop = [x, y, 1 - x - cw, 1 - y - ch]
        if not v["rotation"] % 360:
            full = (gw * scale, gh * scale)
            for side, (middle, size, low, high_edge, end) in enumerate([(mx, full[0], ox, None, delivery["width"]), (my, full[1], oy, None, delivery["height"]),
                                                                       (mx, full[0], None, ox + width, delivery["width"]), (my, full[1], None, oy + height, delivery["height"])]):
                if low is not None:
                    edge = max(middle - size / 2 + crop[side] * size, low)
                    crop[side] = (edge - middle + size / 2) / size if edge > .5 else 0
                else:
                    edge = min(middle + size / 2 - crop[side] * size, high_edge)
                    crop[side] = (middle + size / 2 - edge) / size if edge < end - .5 else 0
        rows.append((frame, (scale * sharper * 100, (mx - delivery["width"] / 2) / wide, (my - delivery["height"] / 2) / high, v["rotation"], v["opacity"] * 100,
                             *(max(0.0, c) * 100 if c > 1e-4 else 0.0 for c in crop))))
    return rows


def level(event, fps, start, fades, ducks):
    """The sound's own loudness curve as [(frame, (gain,))], everything the mix does to it before the final loudness."""
    from fc_render import DUCK_ATTACK, DUCK_RELEASE
    length, rate = event["duration"], float(fps)
    into, out = (f * rate for f in fades)
    depth, spans = ducks
    here = [((a * rate - start), (b * rate - start)) for a, b in spans]
    here = [(a, b) for a, b in here if b > 0 and a < length]
    corners = [into, length - out, *(x for a, b in here for x in (a, a + DUCK_ATTACK * rate, b - DUCK_RELEASE * rate, b))]
    bends = {n for x in corners for n in (math.floor(x), math.ceil(x)) if 0 <= n <= length}      # a corner between two frames keeps both
    base, points = event.get("gain_db", 0), event.get("keyframes", {}).get("gain_db")
    rows, n = [], 0
    for frame in [*moments(event, ("gain_db",), bends), *([length] if length not in bends else [])]:
        gain = 10 ** ((base + value_at(points, frame + event.get("keyframe_offset", 0), 0)) / 20)
        if into:
            gain *= min(1, frame / into)
        if out:
            gain *= max(0, min(1, (length - frame) / out))
        while n < len(here) and here[n][1] < frame:
            n += 1
        under = max((min((frame - a) / (DUCK_ATTACK * rate), (b - frame) / (DUCK_RELEASE * rate), 1) for a, b in here[max(0, n - 1):n + 2]), default=0)
        rows.append((frame, (gain * (1 - (1 - depth) * max(0, under)),)))
    return sorted(dict(rows).items())


# --- the placed pieces ---

class Edit:
    """Every picture and sound of a sequence, placed on tracks, with the files they come from."""

    def __init__(self, project, seq, root, folder, relative, delivery, media_root=None):
        self.project, self.seq, self.root, self.folder, self.relative, self.delivery = project, seq, root, folder, relative, delivery
        self.base = str(media_root if media_root is not None else root.resolve()).replace("\\", "/").rstrip("/")
        self.fps = ratio(seq["fps"])
        self.losses, self.markers, self.files = [], [], {}
        self.picture, self.sound = [[]], []
        self.pictures()
        self.sounds()
        self.words()

    def lose(self, text):
        if text not in self.losses:
            self.losses.append(text)

    def file(self, key, path, asset=None, rate=None, seconds=None, still=False, channels=0, sample_rate=48000):
        if key not in self.files:
            self.files[key] = {"id": f"file-{len(self.files) + 1}", "path": path, "name": path.rsplit("/", 1)[-1], "asset": asset, "rate": rate or self.fps,
                               "seconds": seconds, "still": still, "channels": channels, "sample_rate": sample_rate, "timecode": timecode(asset, rate) if asset else 0}
        return self.files[key]

    def source(self, name):
        asset = self.project["assets"][name]
        p = asset["probe"]
        if asset["kind"] == "image":
            return self.file(name, asset["path"], asset, seconds=Fraction(3600), still=True)
        stream = sound_stream(asset)
        return self.file(name, asset["path"], asset, usual_rate(p) if asset["kind"] == "video" else None, Fraction(str(p["duration"])),
                         channels=int(stream.get("channels", 2)) if stream else 0, sample_rate=int(stream.get("sample_rate", 48000)) if stream else 48000)

    def piece(self, event, file, start, seconds=None, **more):
        """One clip on a track. `into` is where its source begins, in seconds from the file's first frame."""
        asset = self.project["assets"][event["asset"]]
        begin, length = span_seconds(asset, event, self.fps)
        begin = begin if seconds is None else seconds
        ramp = bool(event.get("speed_curve"))
        speed = length * self.fps / event["duration"] if ramp else Fraction(1) if event.get("freeze") else ratio(event.get("speed", {"num": 1, "den": 1}))
        return {"id": event["id"], "event": event, "file": file, "start": start, "duration": event["duration"], "into": begin, "speed": speed, "ramp": ramp, "mix": 0, **more}

    def held(self, event):
        """A frozen frame as a picture of its own: the two programs hold frames differently, a still they both understand."""
        from fc_media import run
        from fc_picture import decode_command
        target = self.folder / "media" / f"{event['id']}.png"
        target.parent.mkdir(exist_ok=True)
        run(decode_command(self.root, self.project["assets"][event["asset"]], event, self.fps, 0, target), 300)
        return self.file("still:" + event["id"], f"{self.relative}/media/{target.name}", self.project["assets"][event["asset"]], seconds=Fraction(3600), still=True)

    def pictures(self):
        d, whole = self.delivery, (0, 0, self.delivery["width"], self.delivery["height"])
        steadied, effects, styles = [], [], []
        for lane, event, window in [(0, c, whole) for c in self.seq["clips"]] + [(None, o, None) for o in self.seq.get("overlays", [])]:
            start = event_start(event, self.seq)
            if window is None:
                x, y, w, h = event["rect"]
                window = (round(x * d["width"]), round(y * d["height"]), max(2, round(d["width"] * w / 2) * 2), max(2, round(d["height"] * h / 2) * 2))
                # Above everything it covers, on the lowest track that is free there.
                lane = 1 + max((n for n, track in enumerate(self.picture) for p in track if n and p["start"] < start + event["duration"] and start < p["start"] + p["duration"]), default=0)
                while len(self.picture) <= lane:
                    self.picture.append([])
            asset = self.project["assets"][event["asset"]]
            frozen = event.get("freeze") and asset["kind"] == "video"
            piece = self.piece(event, self.held(event) if frozen else self.source(event["asset"]), start, Fraction(0) if frozen or asset["kind"] == "image" else None,
                               mix=event.get("transition", 0), shape=shape(asset, event, d, window))
            self.picture[lane].append(piece)
            if event.get("steady"):
                steadied.append(event["id"])
            if event.get("effects"):
                effects.append(event["id"])
            if event.get("transition_style", "dissolve") != "dissolve":
                styles.append(f"{event['id']} ({event['transition_style']})")
            if event.get("note"):
                self.markers.append((start, 0, event["id"], event["note"]))
        for ids, name, text in ((steadied, "Steady", "Steadied shots leave with their original shake; steady them again in the editor"),
                                (effects, "Look", "Colour and effects of single clips stay in FrameCut; rebuild them by eye against the finished film"),
                                (styles, "Transition", "These changes leave as plain dissolves of the same length")):
            if ids:
                self.lose(f"{text}: {', '.join(ids)}.")
                self.markers += [(p["start"], 0, f"{name}: {p['id']}", text) for track in self.picture for p in track if any(i.split(" (")[0] == p["id"] for i in ids)]
        if any(p["ramp"] for track in self.picture for p in track):
            self.lose("Speed ramps are in timeline.xml as a time-remap curve; an importer that skips it, and timeline.otio, play the clip at its average speed.")
        if self.seq.get("background", "#000000").lower() != "#000000":
            self.lose(f"The background colour {self.seq['background']} is not in the timeline; put a colour layer under it.")
        self.looks()

    def looks(self):
        """Camera conversions go along as .cube files; a program has no field for them in either format."""
        from fc_camera import camera_of, table
        for name in sorted({e["asset"] for lane in ("clips", "overlays") for e in self.seq.get(lane, [])}):
            chosen = camera_of(self.project["assets"][name])
            if not chosen:
                continue
            source = confined(self.root, chosen["lut"]["path"], True) if "lut" in chosen else table(self.root, chosen["profile"], chosen.get("exposure", 0))
            folder = self.folder / "looks"
            folder.mkdir(exist_ok=True)
            shutil.copyfile(source, folder / f"{name}.cube")
            self.lose(f"The camera look of {self.project['assets'][name]['path']} is not in the timeline: put looks/{name}.cube on its clips (video levels).")

    def sounds(self):
        from fc_render import DEFAULT_DUCK_DB, audio_events, dialogue_spans
        events = audio_events(self.project, self.seq)
        speech = dialogue_spans(self.project, self.seq, events)
        own = {c["id"]: n for n, c in enumerate(self.seq["clips"])}
        heard = {e["id"] for e in events}
        lanes = {}
        loud = []
        for e in events:
            asset, start = self.project["assets"][e["asset"]], event_start(e, self.seq)
            clip = own.get(e["id"])
            bus = "clip" if clip is not None else e.get("bus", "dialogue")
            fade_in = fade_out = e.get("fade", 0)
            mix = 0
            if clip is not None:
                # A dissolve crosses the sound of both shots; next to a silent one the sound just fades over the same frames.
                before = self.seq["clips"][clip - 1]["id"] if clip else None
                after = self.seq["clips"][clip + 1]["id"] if clip + 1 < len(self.seq["clips"]) else None
                mix = e["_fade_in_frames"] if before in heard else 0
                fade_in = max(fade_in, 0 if mix else float(e["_fade_in_frames"] / self.fps))
                fade_out = max(fade_out, 0 if after in heard else float(e["_fade_out_frames"] / self.fps))
            duck = e.get("duck_db", DEFAULT_DUCK_DB) if e.get("bus") == "music" else 0
            curve = level(e, self.fps, start, (fade_in, fade_out), (10 ** (duck / 20), speech if duck < 0 else []))
            if max(g for _, (g,) in curve) > LOUDEST:
                loud.append(e["id"])
            file, seconds = self.source(e["asset"]), None
            if asset.get("voice"):
                stream = sound_stream(asset)
                begin, _ = span_seconds(asset, e, self.fps)
                origin = Fraction(asset["probe"]["start_pts"]) * Fraction(asset["probe"]["time_base"])
                seconds = max(Fraction(0), begin + origin - Fraction(str(stream.get("start_time") or 0)))
                file = self.file("voice:" + e["asset"], asset["voice"]["path"], seconds=Fraction(str(asset["probe"]["duration"])), channels=self.channels(asset))
            elif sum(s.get("codec_type") == "audio" for s in asset["probe"].get("streams", [])) > 1:
                self.lose(f'Check {asset["path"]} in the editor. FrameCut uses audio stream {asset["probe"]["audio_index"]} (FFprobe index).')
            piece = self.piece(e, file, start, seconds, mix=mix, level=curve)
            tracks = lanes.setdefault(bus, [[]])
            for track in tracks:
                if not track or mix or all(p["start"] + p["duration"] <= start or start + e["duration"] <= p["start"] for p in track):
                    track.append(piece)
                    break
            else:
                tracks.append([piece])
            if clip is None and e.get("effects"):
                self.lose(f"Sound filters stay in FrameCut: {e['id']}.")
            if e.get("note") and clip is None:
                self.markers.append((start, 0, e["id"], e["note"]))
        self.sound = [(bus, sorted(track, key=lambda p: p["start"])) for bus in ("clip", "dialogue", "music", "sfx") for track in lanes.get(bus, [])]
        if loud:
            self.lose(f"Louder than an editor's +12 dB per clip, stopped there: {', '.join(loud)}.")
        if any(f["channels"] > 2 for f in self.files.values()):
            self.lose("Of recordings with more than two channels the first two are laid out.")
        if events:
            self.lose("The final loudness and limiter are made at render time; set the master level in the editor.")

    def channels(self, asset):
        from fc_media import probe
        p = probe(confined(self.root, asset["voice"]["path"], True))
        return int(next(s for s in p["streams"] if s["index"] == p["audio_index"]).get("channels", 1))

    def words(self):
        texts = self.seq.get("texts", [])
        for e in texts:
            self.markers.append((event_start(e, self.seq), e["duration"], "Title: " + e["text"], "Set this title in the editor"))
        if texts:
            self.lose("Titles are markers with their exact words and length; set them in the editor, or lay the film without words (render --mode master) beside it.")
        if self.seq.get("captions", {}).get("enabled"):
            from fc_captions import project_captions, sidecars
            text = sidecars(project_captions(self.project, self.seq))["srt"]
            (self.folder / "captions.srt").write_text(text, encoding="utf-8")
            self.lose("Captions go along as captions.srt; their styling is set in the editor.")

    def url(self, file, host):
        path = f"{self.base}/{file['path']}"
        return f"file://{host}" + quote(path if path.startswith("/") else "/" + path)


def sound_stream(asset):
    index = asset["probe"].get("audio_index")
    return next((s for s in asset["probe"].get("streams", []) if s["index"] == index), None) if index is not None else None


def usual_rate(p):
    """The rate printed on the camera: a phone's 29.987 is 30000/1001 to an editor."""
    for name in ("fps", "nominal_fps"):
        num, _, den = p.get(name, "0/0").partition("/")
        if int(num) and int(den or 1):
            rate = Fraction(int(num), int(den or 1))
            near = min((Fraction(n * k, m) for n in (24, 25, 30, 48, 50, 60, 100, 120, 240) for k, m in ((1, 1), (1000, 1001))), key=lambda r: abs(r - rate))
            return near if abs(near - rate) < rate / 2000 else rate
    return None


def timecode(asset, rate):
    """The first frame's number from the camera's own timecode, 0 without one."""
    text = next((s["tags"]["timecode"] for s in asset["probe"].get("streams", []) if isinstance(s.get("tags"), dict) and s["tags"].get("timecode")), "")
    found = re.fullmatch(r"(\d\d):(\d\d):(\d\d)([:;.])(\d\d)", str(text))
    if not found or not rate:
        return 0
    base = round(rate)
    h, m, s, f = (int(found[n]) for n in (1, 2, 3, 5))
    minutes = h * 60 + m
    dropped = base // 15 * (minutes - minutes // 10) if found[4] != ":" else 0
    return (minutes * 60 + s) * base + f - dropped


# --- Final Cut Pro 7 XML ---

def plain(value):
    return f"{float(value):.6f}".rstrip("0").rstrip(".") if not isinstance(value, (int, str)) else str(value)


def clean(text):
    return re.sub(r"[\x00-\x1f\x7f\ufffe\uffff\ud800-\udfff]", " ", str(text))


def add(parent, tag, text=None, **attributes):
    node = ET.SubElement(parent, tag, {k: str(v) for k, v in attributes.items()})
    if text is not None:
        node.text = clean(text) if isinstance(text, str) else plain(text)
    return node


def xml_rate(fps):
    """(timebase, ntsc) or None: this format knows whole rates and their 1000/1001 forms only."""
    base = round(fps)
    return (base, "FALSE") if fps == base else (base, "TRUE") if fps == Fraction(base * 1000, 1001) else None


def rate_node(parent, fps):
    known = xml_rate(fps) or (round(fps), "FALSE")
    node = add(parent, "rate")
    add(node, "timebase", known[0])
    add(node, "ntsc", known[1])


def curve(effect, name, title, rows, column, tolerances, into, low=None, high=None):
    """A parameter with as few keyframes as describe it; keys count the clip's own frames from the start of its file, like `in`."""
    size = len(tolerances)
    points = simplify([(frame, values[column:column + size]) for frame, values in rows], tolerances)
    node = add(effect, "parameter", authoringApp="PremierePro")
    add(node, "parameterid", name)
    add(node, "name", title)
    if low is not None:
        add(node, "valuemin", low)
        add(node, "valuemax", high)
    def write(parent, values):
        if size == 2:
            pair = add(parent, "value")
            add(pair, "horiz", values[0])
            add(pair, "vert", values[1])
        else:
            add(parent, "value", values[0])
    write(node, points[0][1])
    if len(points) > 1:
        for frame, values in points:
            key = add(node, "keyframe")
            add(key, "when", into + frame)
            write(key, values)


def effect_node(item, name, identifier, category, kind, media):
    node = add(add(item, "filter"), "effect")
    for tag, text in (("name", name), ("effectid", identifier), ("effectcategory", category), ("effecttype", kind), ("mediatype", media)):
        add(node, tag, text)
    return node


def fixed(effect, name, value, low=None, high=None):
    node = add(effect, "parameter", authoringApp="PremierePro")
    add(node, "parameterid", name)
    add(node, "name", name)
    if low is not None:
        add(node, "valuemin", low)
        add(node, "valuemax", high)
    add(node, "value", value)
    return node


def file_node(item, edit, file, written):
    node = add(item, "file", id=file["id"])
    if file["id"] in written:
        return
    written.add(file["id"])
    add(node, "name", file["name"])
    add(node, "pathurl", edit.url(file, "localhost"))
    rate_node(node, file["rate"])
    add(node, "duration", round_boundary(file["seconds"] * file["rate"]))
    if not file["still"]:
        code = add(node, "timecode")
        rate_node(code, file["rate"])
        add(code, "frame", file["timecode"])
        add(code, "displayformat", "NDF")
    media = add(node, "media")
    probe = file["asset"]["probe"] if file["asset"] else {}
    if probe.get("width"):
        what = add(add(media, "video"), "samplecharacteristics")
        rate_node(what, file["rate"])
        turned = abs(probe.get("rotation", 0)) % 180 == 90
        add(what, "width", probe["height" if turned else "width"])
        add(what, "height", probe["width" if turned else "height"])
    if file["channels"]:
        sound = add(media, "audio")
        what = add(sound, "samplecharacteristics")
        add(what, "depth", 16)
        add(what, "samplerate", file["sample_rate"])
        add(sound, "channelcount", file["channels"])


def change_node(track, edit, start, length, sound):
    node = add(track, "transitionitem")
    rate_node(node, edit.fps)
    add(node, "start", start)
    add(node, "end", start + length)
    add(node, "alignment", "center")
    effect = add(node, "effect")
    # The mix lowers and raises the two sounds in straight lines, which is the 0 dB cross fade.
    for tag, text in ((("name", "Cross Fade ( 0dB)"), ("effectid", "KGAudioTransCrossFade0dB"), ("effecttype", "transition"), ("mediatype", "audio")) if sound else
                      (("name", "Cross Dissolve"), ("effectid", "Cross Dissolve"), ("effectcategory", "Dissolve"), ("effecttype", "transition"), ("mediatype", "video"))):
        add(effect, tag, text)
    for tag, text in (("wipecode", 0), ("wipeaccuracy", 100), ("startratio", 0), ("endratio", 1), ("reverse", "FALSE")):
        add(effect, tag, text)


def item_node(track, edit, piece, name, following, written, channel=None):
    fps, speed = edit.fps, piece["speed"]
    into = round_boundary(piece["into"] * fps / speed)          # `in` and `out` count frames after the speed change
    item = add(track, "clipitem", id=name)
    add(item, "name", piece["id"])
    add(item, "enabled", "TRUE")
    add(item, "duration", round_boundary(piece["file"]["seconds"] * fps / speed))
    rate_node(item, fps)
    add(item, "start", -1 if piece["mix"] else piece["start"])
    add(item, "end", -1 if following else piece["start"] + piece["duration"])
    add(item, "in", into)
    add(item, "out", into + piece["duration"])
    if speed == 1 and not piece["ramp"]:
        add(item, "pproTicksIn", round_boundary(piece["into"] * TICKS))
        add(item, "pproTicksOut", round_boundary((piece["into"] + Fraction(piece["duration"]) / fps) * TICKS))
    file_node(item, edit, piece["file"], written)
    if channel:
        source = add(item, "sourcetrack")
        add(source, "mediatype", "audio")
        add(source, "trackindex", min(channel, piece["file"]["channels"] or 1))
    if speed != 1 or piece["ramp"]:
        effect = effect_node(item, "Time Remap", "timeremap", "motion", "motion", "audio" if channel else "video")
        fixed(effect, "variablespeed", int(piece["ramp"]), 0, 1)
        fixed(effect, "speed", speed * 100, -100000, 100000)
        fixed(effect, "reverse", "FALSE")
        fixed(effect, "frameblending", "FALSE")
        if piece["ramp"]:
            event, graph = piece["event"], fixed(effect, "graphdict", 0)
            frames = sorted({p["frame"] for p in speed_points(event)} | set(range(0, piece["duration"] + 1)))
            for frame, (at,) in simplify([(f, (float((piece["into"] + source_offset(event, f, fps)) * fps),)) for f in frames], (.1,)):
                key = add(graph, "keyframe")
                add(key, "when", into + frame)
                add(key, "value", at)
    if channel:
        rows = [(frame, (min(LOUDEST, gain),)) for frame, (gain,) in piece["level"]]
        if any(abs(gain - 1) > 1e-6 for _, (gain,) in rows):
            curve(effect_node(item, "Audio Levels", "audiolevels", "audiolevels", "audiolevels", "audio"), "level", "Level", rows, 0, (.004,), into, 0, 3.98109)
        return item
    rows = piece["shape"]
    motion = effect_node(item, "Basic Motion", "basic", "motion", "motion", "video")
    curve(motion, "scale", "Scale", rows, 0, (.02,), into, 0, 1000)
    curve(motion, "rotation", "Rotation", rows, 3, (.01,), into, -8640, 8640)
    curve(motion, "center", "Center", rows, 1, (.0002, .0002), into)
    if any(values[4] < 100 for _, values in rows):
        curve(effect_node(item, "Opacity", "opacity", "motion", "motion", "video"), "opacity", "Opacity", rows, 4, (.2,), into, 0, 100)
    if any(max(values[5:]) for _, values in rows):
        crop = effect_node(item, "Crop", "crop", "motion", "motion", "video")
        for n, side in enumerate(("left", "top", "right", "bottom")):
            curve(crop, side, side, rows, 5 + n, (.03,), into, 0, 100)
    return item


def xmeml(edit):
    fps, d = edit.fps, edit.delivery
    top = ET.Element("xmeml", version="4")
    seq = add(top, "sequence", id="sequence-1")
    add(seq, "name", edit.seq["id"])
    add(seq, "duration", edit.seq["duration"])
    rate_node(seq, fps)
    code = add(seq, "timecode")
    rate_node(code, fps)
    add(code, "string", "00:00:00:00")
    add(code, "frame", 0)
    add(code, "displayformat", "NDF")
    media, written = add(seq, "media"), set()
    video = add(media, "video")
    look = add(add(video, "format"), "samplecharacteristics")
    rate_node(look, fps)
    for tag, text in (("width", d["width"]), ("height", d["height"]), ("anamorphic", "FALSE"), ("pixelaspectratio", "square"), ("fielddominance", "none")):
        add(look, tag, text)
    tied = {}
    def lay(parent, pieces, index, kind, channel=None, **attributes):
        track, sound = add(parent, "track", **attributes), channel is not None
        for n, piece in enumerate(pieces):
            if piece["mix"]:
                change_node(track, edit, piece["start"], piece["mix"], sound)
            name = f"{kind}{index}-{n + 1}"
            item = item_node(track, edit, piece, name, n + 1 < len(pieces) and pieces[n + 1]["mix"], written, channel)
            tied.setdefault(piece["id"], []).append((item, name, "audio" if sound else "video", index, n + 1))
        add(track, "enabled", "TRUE")
        add(track, "locked", "FALSE")
        if sound:
            add(track, "outputchannelindex", channel)
    for n, pieces in enumerate(edit.picture, 1):
        lay(video, pieces, n, "v")
    audio = add(media, "audio")
    add(audio, "numOutputChannels", 2)
    what = add(add(audio, "format"), "samplecharacteristics")
    add(what, "depth", 16)
    add(what, "samplerate", 48000)
    groups = add(audio, "outputs")
    for side in (1, 2):
        group = add(groups, "group")
        for tag, text in (("index", side), ("numchannels", 1), ("downmix", 0)):
            add(group, tag, text)
        add(add(group, "channel"), "index", side)
    for n, (_, pieces) in enumerate(edit.sound):
        for channel in (1, 2):                                   # Premiere writes a stereo track as two, one for each side
            lay(audio, pieces, 2 * n + channel, "a", channel, currentExplodedTrackIndex=channel - 1, totalExplodedTrackCount=2, premiereTrackType="Stereo")
    for group in tied.values():
        for item, *_ in group if len(group) > 1 else ():
            for _, name, kind, index, place in group:
                link = add(item, "link")
                for tag, text in (("linkclipref", name), ("mediatype", kind), ("trackindex", index), ("clipindex", place)):
                    add(link, tag, text)
    for start, length, name, text in sorted(edit.markers):
        mark = add(seq, "marker")
        for tag, value in (("comment", text), ("name", name), ("in", start), ("out", start + length if length else -1)):
            add(mark, tag, value)
    ET.indent(top)
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + ET.tostring(top, encoding="unicode") + "\n"


# --- OpenTimelineIO ---

def otio(edit):
    rate = float(edit.fps)
    def time(frames):
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": rate, "value": float(frames)}
    def span(start, length):
        return {"OTIO_SCHEMA": "TimeRange.1", "start_time": time(start), "duration": time(length)}
    def thing(schema, name, **more):
        return {"OTIO_SCHEMA": schema, "name": clean(name), "metadata": {}, **more}
    def item(schema, name, source, **more):
        return thing(schema, name, source_range=source, effects=[], markers=[], enabled=True, **more)
    def first(file):
        """Where the file's own clock starts: with a camera timecode, media times count from it."""
        return Fraction(file["timecode"]) / file["rate"] * edit.fps
    def track(name, kind, pieces):
        children, end = [], 0
        for n, piece in enumerate(pieces):
            into = piece["mix"] // 2                              # the cut stands in the middle of the change
            after = pieces[n + 1]["mix"] if n + 1 < len(pieces) else 0
            start, stop = piece["start"] + into, piece["start"] + piece["duration"] - (after - after // 2)
            if piece["mix"]:
                children.append(thing("Transition.1", "Dissolve", transition_type="SMPTE_Dissolve", in_offset=time(into), out_offset=time(piece["mix"] - into)))
            elif start > end:
                children.append(item("Gap.1", "", span(0, start - end)))
            file = piece["file"]
            zero = first(file)
            media = thing("ExternalReference.1", file["name"], target_url=edit.url(file, ""), available_image_bounds=None,
                          available_range=None if file["still"] else span(round_boundary(zero), round_boundary(file["seconds"] * edit.fps)))
            clip = item("Clip.2", piece["id"], span(round_boundary(zero + (piece["into"] * edit.fps + into * piece["speed"])), stop - start),
                        media_references={ATTACH: media}, active_media_reference_key=ATTACH)
            if piece["speed"] != 1:
                clip["effects"].append(thing("LinearTimeWarp.1", "Speed", effect_name="LinearTimeWarp", time_scalar=float(piece["speed"])))
            children.append(clip)
            end = stop
        return item("Track.1", name, None, kind=kind, children=children)
    tracks = [track(f"V{n}", "Video", pieces) for n, pieces in enumerate(edit.picture, 1)]
    names = {"clip": "Clip sound", "dialogue": "Dialogue", "music": "Music", "sfx": "Effects"}
    tracks += [track(f"A{n} {names[bus]}", "Audio", pieces) for n, (bus, pieces) in enumerate(edit.sound, 1)]
    stack = item("Stack.1", "tracks", None, children=tracks)
    stack["markers"] = [thing("Marker.2", name, comment=clean(text), color="RED", marked_range=span(start, length)) for start, length, name, text in sorted(edit.markers)]
    return {"OTIO_SCHEMA": "Timeline.1", "name": edit.seq["id"], "metadata": {}, "global_start_time": time(0), "tracks": stack}
