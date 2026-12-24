"""An editor's changed timeline comes back into the project: `read-edit` takes the timeline.xml or .otio saved by Resolve or Premiere.

The sequence is written out again in memory and both files are read by the same reader, so only what the editor changed differs. Each
returning clip finds its own event again and keeps what a timeline file cannot carry (effects, steadying, notes, transition style); the
changes are laid into a new sequence beside the old one and told in words. At the end the new sequence is written out once more and
compared with the editor's file: whatever still differs is listed instead of being passed over."""
from __future__ import annotations

import copy
import json
import math
import re
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

from fc_core import FrameCutError, confined, event_start, ratio, require, round_boundary, source_clock, validate
from fc_interchange import LOUDEST, TICKS, Edit, clean, otio, simplify, xml_rate, xmeml
from fc_time import fraction_data, remainder, trim_time

LARGEST = 64 * 1024 * 1024
MOVES = ("x", "y", "scale", "rotation", "opacity")
STILL = {"scale": (100.0,), "rotation": (0.0,), "center": (0.0, 0.0), "opacity": (100.0,), "left": (0.0,), "top": (0.0,), "right": (0.0,), "bottom": (0.0,)}
WORDS = {2: "two", 3: "three", 4: "four"}


# --- reading a timeline file into rows ---

def row(**values):
    """One clip on a track: `start`..`end` with the frames under a dissolve, `into` = seconds from the file's first frame at `start`."""
    return SimpleNamespace(**{"speed": Fraction(1), "graph": None, "clock": Fraction(0), "step": Fraction(1), "mix": 0, "mixed_out": 0, "fade_in": 0, "fade_out": 0,
                              "style": "", "shape": None, "level": None, "on": True, "origin": None, **values})


def basename(url):
    return unicodedata.normalize("NFC", unquote(url or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]).casefold()


def figure(node, tag, default=None):
    text = node.findtext(tag) if node is not None else None
    try:
        return Fraction(text.strip()) if text else default
    except (ValueError, ZeroDivisionError):
        return default


def rate_of(node, default):
    base = figure(node.find("rate"), "timebase") if node.find("rate") is not None else None
    return default if not base else base * 1000 / 1001 if (node.findtext("rate/ntsc") or "").strip().upper() == "TRUE" else base


def points_of(parameter):
    """A parameter as [(when, (values))]; one point for a value that does not move."""
    def read(node):
        value = node.find("value")
        if value is None:
            return None
        if value.find("horiz") is not None:
            return float(figure(value, "horiz", 0)), float(figure(value, "vert", 0))
        try:
            return (float(value.text),)
        except (TypeError, ValueError):
            return None
    keyed = [(float(figure(k, "when", 0)), read(k)) for k in parameter.findall("keyframe")]
    keyed = sorted((k for k in keyed if k[1] is not None), key=lambda k: k[0])
    value = read(parameter)
    return keyed or ([(0.0, value)] if value is not None else [])


def at(points, when, default):
    if not points:
        return default
    if when <= points[0][0]:
        return points[0][1]
    low, high = 0, len(points)
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if points[middle][0] <= when else (low, middle)
    if low + 1 == len(points):
        return points[-1][1]
    (a, x), (b, y) = points[low], points[low + 1]
    return tuple(p + (q - p) * (when - a) / (b - a) for p, q in zip(x, y))


def read_xml(text, wanted):
    require("<!ENTITY" not in text, "The timeline file defines entities; export it again as Final Cut Pro 7 XML")
    try:
        # Decoded above, so a declared encoding no longer holds.
        top = ET.fromstring(re.sub(r"<\?xml[^>]*\?>|<!DOCTYPE[^>]*>", "", text).strip().encode("utf-8"))
    except (ET.ParseError, ValueError) as error:
        raise FrameCutError("invalid_input", f"The file is not readable as XML: {error}") from error
    require(top.tag == "xmeml", "Expected Final Cut Pro 7 XML (File > Export > Final Cut Pro XML in Premiere, FCP 7 XML V5 in Resolve); .fcpxml is another format", "unsupported_operation")
    nested = {id(s) for item in top.iter("clipitem") for s in item.iter("sequence")}
    found = [s for s in top.iter("sequence") if id(s) not in nested and s.find("media") is not None]
    require(found, "The file holds no timeline")
    seq = next((s for s in found if s.findtext("name") == wanted), max(found, key=lambda s: sum(1 for _ in s.iter("clipitem"))))
    fps = rate_of(seq, None)
    files = {}
    for node in top.iter("file"):
        if node.get("id") and (node.find("pathurl") is not None or node.find("name") is not None):
            files.setdefault(node.get("id"), node)
    read = SimpleNamespace(fps=fps, picture=[], sound=[], markers=[], odd=[])
    for kind, rows in (("video", read.picture), ("audio", read.sound)):
        lane = 0
        for track in seq.findall(f"media/{kind}/track"):
            if kind == "audio" and track.get("currentExplodedTrackIndex", "0") != "0":
                continue                                             # the second side of a stereo track
            laid = read_track(track, kind, lane, fps, files, read)
            if kind == "audio":                                      # some programs do not mark the second side
                known = {(r.name, r.file, r.start, r.end, r.into) for r in rows}
                laid = [r for r in laid if (r.name, r.file, r.start, r.end, r.into) not in known]
            rows += laid
            lane += 1
    for mark in seq.findall("marker"):
        read.markers.append((int(figure(mark, "in", 0)), mark.findtext("name") or "", mark.findtext("comment") or ""))
    return read


def read_track(track, kind, lane, fps, files, read):
    children = [c for c in track if c.tag in ("clipitem", "transitionitem", "generatoritem")]
    rows, changes = [], []
    lit = (track.findtext("enabled") or "TRUE").strip().upper() != "FALSE"
    for n, node in enumerate(children):
        if node.tag == "transitionitem":
            changes.append(SimpleNamespace(start=int(figure(node, "start", 0)), end=int(figure(node, "end", 0)), name=(node.findtext("effect/name") or "").strip()))
            continue
        name = node.findtext("name") or ""
        if node.tag == "generatoritem" or node.find("sequence") is not None or node.find("file") is None:
            words = next((p.findtext("value") for p in node.iter("parameter") if p.findtext("parameterid") == "str"), None)
            read.odd.append((max(0, int(figure(node, "start", 0))), f"{'title' if words else 'generated or nested clip'} \"{(words or name).strip()}\""))
            continue
        clip = read_item(node, name, kind, lane, fps, files)
        before, after = (children[i] if 0 <= i < len(children) and children[i].tag == "transitionitem" else None for i in (n - 1, n + 1))
        start, end = int(figure(node, "start", -1)), int(figure(node, "end", -1))
        length = int(figure(node, "out", 0) - figure(node, "in", 0))
        if start < 0:
            start = int(figure(before, "start", 0)) if before is not None else end - length
        elif before is not None and int(figure(before, "start", start)) < start:
            shift_head(clip, int(figure(before, "start")) - start, fps)
            start = int(figure(before, "start"))
        if end < 0:
            end = int(figure(after, "end", 0)) if after is not None else start + length
        elif after is not None:
            end = max(end, int(figure(after, "end", end)))
        clip.start, clip.end, clip.on = start, end, clip.on and lit
        rows.append(clip)
    return joined(rows, changes)


def shift_head(clip, frames, fps):
    clip.into += frames * clip.speed / fps
    clip.clock += frames * clip.step


def joined(rows, changes):
    """Changes between two clips become their overlap; at the edge of one clip alone they are fades from or to nothing."""
    rows = sorted((r for r in rows if r.end > r.start), key=lambda r: (r.start, r.end))
    for change in changes:
        length = change.end - change.start
        earlier = next((r for r in rows if r.end == change.end and r.start < change.start), None)
        later = next((r for r in rows if r.start == change.start and r.end > change.end), None)
        if earlier and later:
            later.mix, later.style, earlier.mixed_out = length, change.name, length
        elif later:
            later.fade_in = length
        elif earlier:
            earlier.fade_out = length
    return rows


def read_item(node, name, kind, lane, fps, files):
    file = files.get(node.find("file").get("id"), node.find("file"))
    own = rate_of(node, fps)
    begin = figure(node, "in", Fraction(0))
    clip = row(name=name, lane=lane, path=file.findtext("pathurl") or file.findtext("name") or name, clock=begin, step=own / fps,
               on=(node.findtext("enabled") or "TRUE").strip().upper() != "FALSE", notes=[(m.findtext("name") or "", m.findtext("comment") or "") for m in node.findall("marker")])
    clip.file = basename(clip.path)
    found = {}
    for effect in node.iter("effect"):
        if (effect.findtext("effectid") or "").strip() != "audiopan":
            for parameter in effect.findall("parameter"):
                found.setdefault((parameter.findtext("parameterid") or "").strip().lower().replace("crop", ""), parameter)
    if "speed" in found:
        points = points_of(found["speed"])
        clip.speed = Fraction(str(round(points[0][1][0], 6))) / 100 if points else Fraction(1)
        backwards = (found["reverse"].findtext("value") or "").strip().upper() == "TRUE" if "reverse" in found else False
        clip.speed = -abs(clip.speed) if backwards else clip.speed
        if "graphdict" in found and found["graphdict"].find("keyframe") is not None and (figure(found["variablespeed"], "value", 0) if "variablespeed" in found else 0):
            clip.graph = points_of(found["graphdict"])
    clip.into = begin / own * clip.speed
    ticks = figure(node, "pproTicksIn")
    if clip.speed == 1 and ticks is not None and abs(ticks / TICKS - clip.into) <= 1 / own:
        clip.into = ticks / TICKS
    if kind == "video":
        clip.shape = {key: points_of(found[key]) for key in STILL if key in found}
    else:
        clip.level = points_of(found["level"]) if "level" in found else [(0.0, (1.0,))]
    return clip


def read_otio(data, wanted):
    def kind_of(node):
        return str(node.get("OTIO_SCHEMA", "")).split(".")[0]
    if kind_of(data) == "SerializableCollection":
        data = next((c for c in data.get("children", []) if kind_of(c) == "Timeline"), {})
    require(kind_of(data) == "Timeline", "The .otio file holds no timeline")
    start = data.get("global_start_time") or {}
    fps = Fraction(str(start["rate"])).limit_denominator(1001) if start.get("rate") else None
    read = SimpleNamespace(fps=fps, picture=[], sound=[], markers=[], odd=[])
    def seconds(time):
        return Fraction(str(time["value"])) / Fraction(str(time["rate"])).limit_denominator(1001)
    def frames(time):
        return round_boundary(seconds(time) * read.fps)
    lanes = {"Video": 0, "Audio": 0}
    for track in data["tracks"].get("children", []):
        kind = track.get("kind")
        if kind not in lanes:
            continue
        rows, changes, cursor, children = [], [], 0, track.get("children", [])
        for n, child in enumerate(children):
            what = kind_of(child)
            if what == "Transition":
                changes.append(SimpleNamespace(start=cursor - frames(child["in_offset"]), end=cursor + frames(child["out_offset"]), name=""))
                continue
            media = child.get("media_references", {}).get(child.get("active_media_reference_key", "DEFAULT_MEDIA")) or child.get("media_reference") or {}
            span = child.get("source_range") or media.get("available_range")
            require(span or what == "Clip", "The .otio file holds a nested timeline of unknown length; flatten it in the editor first", "unsupported_operation")
            require(span, f"The .otio file does not say which part of {child.get('name')!r} is used")
            read.fps = read.fps or Fraction(str(span["duration"]["rate"])).limit_denominator(1001)
            length = frames(span["duration"])
            if what == "Clip":
                speed = next((Fraction(str(round(e["time_scalar"], 6))) for e in child.get("effects", []) if kind_of(e) == "LinearTimeWarp"), Fraction(1))
                zero = seconds(media["available_range"]["start_time"]) if media.get("available_range") else Fraction(0)
                path = media.get("target_url") or media.get("name") or child.get("name") or ""
                before = frames(children[n - 1]["in_offset"]) if n and kind_of(children[n - 1]) == "Transition" else 0
                after = frames(children[n + 1]["out_offset"]) if n + 1 < len(children) and kind_of(children[n + 1]) == "Transition" else 0
                clip = row(name=child.get("name") or "", lane=lanes[kind], path=path, file=basename(path), into=max(Fraction(0), seconds(span["start_time"]) - zero), speed=speed,
                           start=cursor, end=cursor + length + after, on=child.get("enabled", True) is not False and track.get("enabled", True) is not False,
                           notes=[(m.get("name") or "", m.get("comment") or "") for m in child.get("markers", [])])
                clip.start -= before
                shift_head(clip, -before, read.fps)
                rows.append(clip)
            elif what != "Gap":
                read.odd.append((cursor, f"nested clip \"{child.get('name') or ''}\""))
            cursor += length
        (read.picture if kind == "Video" else read.sound).extend(joined(rows, changes))
        lanes[kind] += 1
    for mark in data["tracks"].get("markers", []):
        read.markers.append((frames(mark["marked_range"]["start_time"]), mark.get("name") or "", mark.get("comment") or ""))
    return read


def read_file(path, wanted):
    require(path.stat().st_size <= LARGEST, "The timeline file exceeds 64 MiB", "resource_limit")
    raw = path.read_bytes()
    text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace")
    if path.suffix.lower() == ".otio":
        try:
            return read_otio(json.loads(text), wanted)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise FrameCutError("invalid_input", f"The .otio file is not readable: {error}") from error
    require(path.suffix.lower() == ".xml", "Give the .xml (Final Cut Pro 7 XML) or .otio the editor saved", "unsupported_operation")
    return read_xml(text, wanted)


def written(project, seq, root, delivery, as_otio):
    """The same reader over our own export, with nothing left on disk."""
    with tempfile.TemporaryDirectory(prefix=".framecut-readback-", dir=root) as folder:
        edit = Edit(project, seq, Path(root), Path(folder), "export", delivery)
    return read_otio(json.loads(json.dumps(otio(edit))), seq["id"]) if as_otio else read_xml(xmeml(edit), seq["id"])


# --- what a clip shows and how loud it is, frame by frame ---

def fading(clip, frame, mixes=False):
    into, out = (clip.fade_in or (clip.mix if mixes else 0)), (clip.fade_out or (clip.mixed_out if mixes else 0))
    here = min(1, frame / into) if into else 1
    return here * max(0, min(1, (clip.end - clip.start - frame) / out)) if out else here


def stands(clip, frame):
    when = float(clip.clock + frame * clip.step)
    return {key: at(clip.shape.get(key), when, still) for key, still in STILL.items()}


def heard(clip, frame):
    return max(0.0, at(clip.level, float(clip.clock + frame * clip.step), (1.0,))[0])


def looked_at(length, dense=400):
    step = max(1, length // dense)
    return sorted({*range(0, length, step), length - 1})


def same_place(a, b, asset, delivery):
    """Whether two framings show the same picture; what is cut off outside the frame does not count."""
    near = {"scale": max(.12, a["scale"][0] * .002), "rotation": .06, "center": .0012}
    if not all(abs(p - q) <= limit for key, limit in near.items() for p, q in zip(a[key], b[key])):
        return False
    sides = ("left", "top", "right", "bottom")
    if all(abs(a[side][0] - b[side][0]) <= .25 for side in sides):
        return True
    if a["rotation"][0] % 360:
        return False
    return all(abs(p - q) <= 1.5 for p, q in zip(window(a, asset, delivery), window(b, asset, delivery)))


def window(v, asset, delivery):
    """The visible edges of a framing in the frame's pixels."""
    p = asset["probe"]
    source = (p["height"], p["width"]) if abs(p.get("rotation", 0)) % 180 == 90 else (p["width"], p["height"])
    edges = []
    for n, (size, side, other) in enumerate(((delivery["width"], "left", "right"), (delivery["height"], "top", "bottom"))):
        full = source[n] * v["scale"][0] / 100
        begin = size / 2 + v["center"][n] * source[n] - full / 2
        edges += [min(size, max(0, begin + full * v[side][0] / 100)), min(size, max(0, begin + full * (1 - v[other][0] / 100)))]
    return edges


def same_level(a, b):
    return abs(a - b) <= max(.015, .04 * max(a, b))


# --- finding each clip's own event again ---

def likeness(clip, other, fps):
    """How much of the same recording two clips play, 0..1; a tie goes to the same speed and place."""
    a, b = (sorted((r.into, r.into + (r.end - r.start) * r.speed / fps)) for r in (clip, other))
    common = min(a[1], b[1]) - max(a[0], b[0])
    return float(common / (max(a[1], b[1]) - min(a[0], b[0]))) + (.01 if clip.speed == other.speed else 0) + (.005 if clip.start == other.start else 0) if common > 0 else 0


def same_file(clip, other):
    return clip.file == other.file or (clip.name == other.name and clip.file.rsplit(".", 1)[0] == other.file.rsplit(".", 1)[0])


def match(rows, sent, fps):
    names = {r.name: r for r in sent}
    for clip in rows:
        known = names.get(clip.name)
        if known is not None and same_file(clip, known):
            clip.origin = known
        else:
            best = max(((likeness(clip, r, fps), r) for r in sent if same_file(clip, r)), key=lambda x: x[0], default=(0, None))
            clip.origin = best[1] if best[0] > 0 else None


def asset_of(project, clip):
    """The project's own asset for a file the editor used, by its name and then by the longest common end of its path."""
    def tail(path):
        return [unicodedata.normalize("NFC", unquote(p)).casefold() for p in path.replace("\\", "/").split("/")][::-1]
    found = []
    for name, asset in project["assets"].items():
        for path in (asset["path"], (asset.get("voice") or {}).get("path")):
            if path and basename(path) == clip.file:
                common = next((n for n, (p, q) in enumerate(zip(tail(path), tail(clip.path))) if p != q), len(tail(path)))
                found.append((common, name))
    return max(found)[1] if found else None


class Return:
    """Builds the new sequence from the editor's rows and remembers what changed."""

    def __init__(self, project, seq, delivery, sent, got, new_id):
        self.project, self.old, self.delivery, self.sent, self.got = project, seq, delivery, sent, got
        self.fps = ratio(seq["fps"])
        self.events = {e["id"]: e for lane in ("clips", "overlays", "audio") for e in seq.get(lane, [])}
        self.base = {c["id"] for c in seq["clips"]}
        self.used = {e["id"] for e in seq.get("texts", [])}
        self.changes, self.lost, self.missing, self.frames = [], [], [], {}
        self.new = {**copy.deepcopy({k: v for k, v in seq.items() if k not in ("clips", "overlays", "audio", "texts")}), "id": new_id, "clips": [], "overlays": [], "audio": [], "texts": []}
        self.pieces, self.placed = {}, []                    # original id -> its new pieces; [(row, event)] of everything laid

    def tell(self, name, text, frame=None):
        self.changes.append({"id": name, "text": text, **({"frame": frame} if frame is not None else {})})

    def lose(self, text):
        if text not in self.lost:
            self.lost.append(text)

    def span(self, frames):
        return f"{abs(frames)} frame{'s' if abs(frames) != 1 else ''} ({abs(frames) / float(self.fps):.2f} s)"

    def name(self, wanted):
        wanted = re.sub(r"[^A-Za-z0-9_-]+", "-", unicodedata.normalize("NFKD", wanted).encode("ascii", "ignore").decode()).strip("-_")[:48] or "clip"
        if wanted in self.project.get("locks", []):
            wanted += "-editor"
        result, n = wanted, 2
        while result in self.used:
            result, n = f"{wanted}-{n}", n + 1
        self.used.add(result)
        return result

    # --- one event from one row ---

    def event(self, clip, wanted=None, source=None):
        """The row's own event with its new place and source, or a plain one for a clip that was not there before."""
        length = clip.end - clip.start
        old = source or (self.events[clip.origin.name] if clip.origin else None)
        if old is None:
            name = asset_of(self.project, clip)
            asset = self.project["assets"][name]
            new = {"id": self.name(wanted or Path(clip.name).stem or name), "asset": name, "start": clip.start, "duration": length}
            self.sourced(new, asset, clip)
            return new
        asset, was = self.project["assets"][old["asset"]], clip.origin
        new = copy.deepcopy(old)
        new.pop("anchor", None)
        new.pop("transition", None)
        begin = round_boundary((clip.into - was.into) * self.fps / was.speed) if was.speed else 0
        still = old.get("freeze") or asset["kind"] == "image"
        same_speed = abs(clip.speed - was.speed) < Fraction(1, 2000)
        if clip.graph and was.graph and same_speed:
            same_speed = all(abs(at(clip.graph, float(clip.clock + f * clip.step), (0,))[0] - at(was.graph, float(was.clock + (begin + f) * was.step), (0,))[0]) < 1 for f in looked_at(length, 60))
        elif bool(clip.graph) != bool(was.graph):
            same_speed = False
        if still:
            new["duration"] = length
            new["keyframe_offset"] = old.get("keyframe_offset", 0) + begin
        elif same_speed and old.get("speed_curve") and begin >= 0 and begin + length <= old["duration"]:
            new = {**trim_time(old, begin, begin + length, asset, self.fps)}
            new.pop("anchor", None)
            new.pop("transition", None)
        elif same_speed and not old.get("speed_curve"):
            tick, _ = source_clock(asset)
            if begin:
                self.at_source(new, asset, Fraction(old.get("source_in", asset["probe"]["start_pts"])) * tick + remainder(old) + begin * ratio(old.get("speed", {"num": 1, "den": 1})) / self.fps, length)
            new["duration"] = length
            new["keyframe_offset"] = old.get("keyframe_offset", 0) + begin
        else:
            if clip.graph or old.get("speed_curve"):
                self.lose(f"The speed ramp of {old['id']} was changed in the editor; it comes back at its average speed.")
            new["duration"] = length
            new["keyframe_offset"] = old.get("keyframe_offset", 0) + begin
            self.sourced(new, asset, clip)
            self.tell(old["id"], f"speed {float(clip.speed) * 100:g} % (was {float(was.speed) * 100:g} %)", clip.start)
        if not new["keyframe_offset"]:
            new.pop("keyframe_offset")
        if new.get("steady") and (begin < 0 or begin + length > old["duration"] or not same_speed):
            new.pop("steady")
            self.lose(f"{old['id']} now shows frames that were not steadied: run plan-steady for it again.")
        if any("path" in e.get("mask", {}) for e in new.get("effects", [])) and (begin < 0 or begin + length > old["duration"] or not same_speed):
            self.lose(f"{old['id']} now shows frames its followed mask does not know: run plan-mask for it again before rendering.")
        if new.get("fade"):
            new["fade"] = min(new["fade"], float(Fraction(length, 2) / self.fps))
        new["start"] = clip.start
        new["id"] = self.name(wanted or old["id"])
        return new

    def sourced(self, event, asset, clip):
        speed = clip.speed.limit_denominator(1000)
        if asset["kind"] != "image":
            if speed <= 0:
                self.lose(f"{clip.name} plays backwards or stands still in the editor; FrameCut plays it forwards. Use a freeze or a reversed copy of the recording.")
                speed = max(Fraction(1, 4), -speed)
            if not Fraction(1, 4) <= speed <= 4:
                self.lose(f"{clip.name} runs at {float(speed) * 100:g} %; FrameCut goes from 25 to 400 %.")
                speed = min(Fraction(4), max(Fraction(1, 4), speed))
        else:
            speed = Fraction(1)
        for key in ("speed", "speed_curve"):
            event.pop(key, None)
        if speed != 1:
            event["speed"] = fraction_data(speed)
        self.at_source(event, asset, (clip.into if asset["kind"] != "image" else 0) + source_clock(asset)[1], event["duration"])

    def at_source(self, event, asset, seconds, length):
        """Set the first shown moment; a last frame that a program rounded past the end of the file is pulled back in."""
        tick, origin = source_clock(asset)
        if asset["kind"] != "image":
            past = seconds - origin + length * ratio(event.get("speed", {"num": 1, "den": 1})) / self.fps - Fraction(str(asset["probe"]["duration"]))
            if 0 < past <= 2 / self.fps:
                seconds -= past
        seconds = max(origin, seconds)
        event["source_in"] = seconds // tick
        rest = seconds - event["source_in"] * tick
        event.pop("source_remainder", None)
        if rest:
            event["source_remainder"] = fraction_data(rest)

    # --- the lanes ---

    def build(self):
        self.lay_pictures()
        self.lay_sounds()
        self.follow_texts()
        self.finish()
        return self.new

    def usable(self, clip):
        if not clip.on:
            return False
        if clip.origin is None and asset_of(self.project, clip) is None:
            name = unquote(clip.path.rstrip("/").rsplit("/", 1)[-1])
            found = {"file": name, "frame": clip.start, "frames": clip.end - clip.start, "path": unquote(clip.path)}
            if found not in self.missing:
                self.missing.append(found)
            return False
        return True

    def lay_pictures(self):
        rows = [r for r in self.got.picture if self.usable(r)]
        ground = [r for r in rows if r.lane == 0]
        for clip in rows:                                    # a base shot lifted to a free place above nothing is still a base shot
            if clip.lane and clip.origin and clip.origin.name in self.base and not any(r is not clip and r.start < clip.end and clip.start < r.end for r in rows):
                clip.lane = 0
                ground.append(clip)
        previous = None
        for clip in sorted(ground, key=lambda r: r.start):
            new = self.event(clip)
            for key in ("rect", "alpha"):
                new.pop(key, None)
            old = self.events.get(clip.origin.name) if clip.origin else None
            if clip.mix and previous is not None:
                new["transition"] = clip.mix
                kept = old and old.get("transition_style") if old and old.get("transition") else None
                name = clip.style.lower()
                style = kept or ("dip_black" if "dip" in name and "white" not in name else "dip_white" if "dip" in name else None)
                new.pop("transition_style", None)
                if style:
                    new["transition_style"] = style
                elif name and "dissolve" not in name and "fade" not in name:
                    self.lose(f"The change \"{clip.style}\" before {new['id']} comes back as a dissolve.")
            else:
                new.pop("transition_style", None)
            self.new["clips"].append(new)
            self.remember(clip, new)
            previous = clip
        for clip in sorted((r for r in rows if r not in ground), key=lambda r: (r.lane, r.start)):
            new = self.event(clip)
            new.pop("transition_style", None)
            new.setdefault("rect", [0, 0, 1, 1])
            if clip.mix:
                clip.fade_in = clip.mix
            self.new["overlays"].append(new)
            self.remember(clip, new)

    def remember(self, clip, event):
        self.placed.append((clip, event))
        if clip.origin:
            self.pieces.setdefault(clip.origin.name, []).append((clip, event))

    def lay_sounds(self):
        rows = [r for r in self.got.sound if self.usable(r)]
        free = list(rows)
        self.replaced = {}
        for clip, new in [p for p in self.placed if p[1] in self.new["clips"]]:
            asset = self.project["assets"][new["asset"]]
            if new.get("freeze") or not asset["probe"].get("has_audio") or asset["kind"] == "image":
                continue
            zero = clip.into - clip.start * clip.speed / self.fps
            mine = [r for r in free if (r.origin is None or r.origin.name in self.base) and r.speed == clip.speed and r.start < clip.end and clip.start < r.end
                    and self.recording(r) == new["asset"] and abs(r.into - r.start * r.speed / self.fps - zero) <= Fraction(11, 10) / self.fps]
            silent = bool(self.events[clip.origin.name].get("mute")) if clip.origin else False
            if len(mine) == 1 and (mine[0].start, mine[0].end) == (clip.start, clip.end):
                new.pop("mute", None)
                self.placed.append((mine[0], new))
                free.remove(mine[0])
                if silent:
                    self.tell(clip.origin.name, "its sound is switched on", clip.start)
                continue
            new["mute"] = True
            if not mine and clip.origin and not silent:
                self.tell(clip.origin.name, "its sound is taken off", clip.start)
            for sound in mine:
                free.remove(sound)
                event = self.apart(sound, new)
                self.replaced.setdefault(new["id"], []).append(event["id"])
            if len(mine) == 1:
                head, tail = clip.start - mine[0].start, mine[0].end - clip.end
                self.tell(clip.origin.name if clip.origin else new["id"], "its sound " + " and ".join(
                    f"{'begins' if edge == 'head' else 'ends'} {self.span(n)} {('earlier' if n > 0 else 'later') if edge == 'head' else ('later' if n > 0 else 'earlier')} than the picture"
                    for edge, n in (("head", head), ("tail", tail)) if n), clip.start)
            elif mine:
                self.tell(clip.origin.name if clip.origin else new["id"], f"its sound is cut into {WORDS.get(len(mine), len(mine))} pieces", clip.start)
        for sound in free:
            if sound.origin is not None and sound.origin.name not in self.base:
                new = self.event(sound)
                self.new["audio"].append(new)
                self.fades(sound)
                self.remember(sound, new)
                continue
            new = self.apart(sound, None)
            self.tell(new["id"], f"new sound from {self.project['assets'][new['asset']]['path']}", sound.start)

    def recording(self, sound):
        return self.events[sound.origin.name]["asset"] if sound.origin else asset_of(self.project, sound)

    def fades(self, sound):
        sound.fade_in, sound.fade_out, sound.mix, sound.mixed_out = sound.fade_in or sound.mix, sound.fade_out or sound.mixed_out, 0, 0

    def apart(self, sound, picture):
        """A shot's sound that no longer lies exactly under its picture, as a sound of its own."""
        old = self.events[sound.origin.name] if sound.origin else None
        if old is not None:
            kept = {k: v for k, v in copy.deepcopy(old).items() if k in ("id", "asset", "start", "duration", "source_in", "source_remainder", "speed", "speed_curve", "gain_db", "keyframe_offset", "fade")}
            if old.get("keyframes", {}).get("gain_db"):
                kept["keyframes"] = {"gain_db": copy.deepcopy(old["keyframes"]["gain_db"])}
            new = self.event(sound, f"{picture['id'] if picture else old['id']}-sound", kept)
        else:
            new = self.event(sound, f"{picture['id']}-sound" if picture else None)
        asset = self.project["assets"][new["asset"]]
        if old is None and picture is None and asset["kind"] == "audio":
            others = [e.get("bus", "dialogue") for e in self.old.get("audio", []) if e["asset"] == new["asset"]]
            new["bus"] = others[0] if others else "sfx" if (sound.end - sound.start) / self.fps < 6 else "music"
        else:
            new["bus"] = "dialogue"
        self.new["audio"].append(new)
        self.fades(sound)
        self.placed.append((sound, new))
        return new

    # --- titles, captions, length ---

    def followed(self, frame):
        """Where the picture that stood at `frame` is now, or None when it is gone."""
        under = [r for r in self.sent.picture if r.lane == 0 and r.start <= frame < r.end]
        for old in reversed(under):
            local = frame - old.start
            nearest = None
            for clip, _ in self.pieces.get(old.name, []):
                moved = round_boundary((old.into + local * old.speed / self.fps - clip.into) * self.fps / clip.speed) if clip.speed > 0 and old.speed else local
                inside = min(max(moved, 0), clip.end - clip.start - 1)
                if nearest is None or abs(moved - inside) < nearest[0]:
                    nearest = (abs(moved - inside), clip.start + inside)
            if nearest:
                return nearest[1]
        return None if under else frame

    def follow_texts(self):
        marks = [(m[0], m[1]) for m in self.got.markers]
        last = max((r.end for r, _ in self.placed), default=1)
        old_last = max((r.end for r in [*self.sent.picture, *self.sent.sound]), default=self.old["duration"])
        self.new["duration"] = last + max(0, self.old["duration"] - old_last)
        for text in self.old.get("texts", []):
            was, name = event_start(text, self.old), clean("Title: " + text["text"])
            found = [frame for frame, title in marks if title == name]
            start = self.followed(was)
            if found and was not in found:
                start = min(found, key=lambda f: abs(f - was))
                if start != self.followed(was):
                    self.tell(text["id"], f"the title \"{text['text']}\" moved to {self.clock(start)}", start)
            if start is None:
                self.tell(text["id"], f"the title \"{text['text']}\" went with its shot", was)
                continue
            new = copy.deepcopy(text)
            new.pop("anchor", None)
            new["start"] = start
            self.new["texts"].append(new)
            self.new["duration"] = max(self.new["duration"], start + new["duration"])

    def finish(self):
        """Tied events stay tied where the tie still holds; captions listen to the sounds that carry the words now."""
        starts = {c["id"]: c["start"] for c in self.new["clips"]}
        for lane in ("overlays", "audio", "texts"):
            for new in self.new[lane]:
                old = next((e for e in self.old.get(lane, []) if e["id"] == new["id"]), None)
                if old and "anchor" in old and starts.get(old["anchor"]["clip"]) == new["start"] - old["anchor"]["offset"]:
                    new.pop("start")
                    new["anchor"] = copy.deepcopy(old["anchor"])
        captions = self.new.get("captions")
        if captions is not None and ("sources" in captions or self.replaced):
            here = [e["id"] for lane in ("clips", "audio") for e in self.new[lane]]
            if "sources" in captions:
                wanted = {new["id"] for old in captions["sources"] for _, new in self.pieces.get(old, [])}
            else:
                wanted = {c["id"] for c in self.new["clips"]}
            wanted = {i for i in wanted if i not in self.replaced} | {s for i, sounds in self.replaced.items() if i in wanted for s in sounds}
            captions["sources"] = [i for i in here if i in wanted]
        for lane in ("overlays", "audio", "texts"):
            if not self.new[lane] and lane not in self.old:
                del self.new[lane]

    def clock(self, frame):
        seconds = frame / float(self.fps)
        return f"{int(seconds // 60)}:{seconds % 60:05.2f}"

    # --- the list of changes ---

    def compare(self):
        order = [r.name for r in sorted((r for r in self.sent.picture if r.lane == 0), key=lambda r: r.start)]
        now, seen = [], set()
        for new in self.new["clips"]:
            origin = next((o for o, pieces in self.pieces.items() if any(e is new for _, e in pieces)), None)
            if origin in order and origin not in seen:
                now.append(origin)
                seen.add(origin)
        steady = rising([order.index(o) for o in now])
        for n, origin in enumerate(now):
            if n not in steady:
                self.tell(origin, f"moved: now {'after ' + now[n - 1] if n else 'first'}", self.pieces[origin][0][0].start)
        off = {r.origin.name for r in [*self.got.picture, *self.got.sound] if r.origin and not r.on}
        for old in [*self.sent.picture, *(r for r in self.sent.sound if r.name not in self.base)]:
            pieces = self.pieces.get(old.name)
            if not pieces:
                self.tell(old.name, "switched off in the editor, so it is left out" if old.name in off else "removed", old.start)
                continue
            if len(pieces) > 1:
                shown = sum(c.end - c.start for c, _ in pieces)
                self.tell(old.name, f"cut into {WORDS.get(len(pieces), len(pieces))} pieces ({', '.join(e['id'] for _, e in pieces)}); {self.span(shown)} of {self.span(old.end - old.start)} stay", pieces[0][0].start)
            else:
                self.edges(old, *pieces[0])
        for clip, new in self.placed:
            if clip.origin is None and (new in self.new["clips"] or new in self.new.get("overlays", [])):
                self.tell(new["id"], f"new shot from {self.project['assets'][new['asset']]['path']}, {self.span(clip.end - clip.start)}", clip.start)

    def edges(self, old, clip, new):
        frames = clip.end - clip.start
        if old.speed and clip.speed == old.speed:
            head = round_boundary((clip.into - old.into) * self.fps / old.speed)
            tail = head + frames - (old.end - old.start)
        else:
            head, tail = 0, frames - (old.end - old.start)
        if new.get("freeze") or self.project["assets"][new["asset"]]["kind"] == "image":
            head, tail = 0, frames - (old.end - old.start)
        if head and head == tail:
            self.tell(old.name, f"shows the recording {self.span(head)} {'later' if head > 0 else 'earlier'}, same length", clip.start)
        else:
            if head:
                self.tell(old.name, f"begins {self.span(head)} {'later' if head > 0 else 'earlier'} in the recording", clip.start)
            if tail:
                self.tell(old.name, f"ends {self.span(tail)} {'later' if tail > 0 else 'earlier'} in the recording", clip.end)
        ground = old.name in self.base
        if ground and new not in self.new["clips"]:
            self.tell(old.name, "now lies over the picture on a track of its own", clip.start)
        elif not ground and new in self.new["clips"]:
            self.tell(old.name, "now stands in the main track", clip.start)
        elif ground:
            if clip.mix != old.mix:
                self.tell(old.name, f"now begins with a dissolve of {self.span(clip.mix)}" + (f" (was {old.mix})" if old.mix else "") if clip.mix else "now begins with a plain cut", clip.start)
            gap, was = (self.gap(rows, r) for rows, r in (([p[0] for p in self.placed if p[1] in self.new["clips"]], clip), ([r for r in self.sent.picture if r.lane == 0], old)))
            if gap != was and gap:
                self.tell(old.name, f"an empty gap of {self.span(gap)} stands before it", clip.start - gap)
        elif clip.start - head != self.followed(old.start) and clip.start != self.followed(old.start) and clip.start != old.start:
            self.tell(old.name, f"moved from {self.clock(old.start)} to {self.clock(clip.start)}", clip.start)

    @staticmethod
    def gap(rows, clip):
        return max(0, clip.start - max((r.end for r in rows if r is not clip and r.start < clip.start), default=0))

    # --- framing and loudness ---

    def adjust(self, drawn):
        """Compare each placed clip with what the new sequence would send out itself, and write in what the editor set differently."""
        rows = {(kind, r.name): r for kind, lane in (("picture", drawn.picture), ("sound", drawn.sound)) for r in lane}
        reframed = 0
        for clip, new in self.placed:
            picture = clip in self.got.picture
            mine = rows.get(("picture" if picture else "sound", new["id"]))
            if mine is None:
                continue
            told = clip.origin.name if clip.origin else new["id"]
            frames = looked_at(clip.end - clip.start)
            if picture:
                reframed += self.reframe(clip, new, mine, frames, told)
            else:
                self.relevel(clip, new, mine, frames, told)
        if reframed >= 3 and reframed > len(self.got.picture) / 2:
            self.lose(f"The framing of {reframed} shots differs from what was sent. If the editor did not touch it, their program wrote it its own way: run read-edit again with --only cuts.")

    def reframe(self, clip, new, mine, frames, told):
        moved = clip.shape is not None and not all(same_place(stands(clip, f), stands(mine, f), self.project["assets"][new["asset"]], self.delivery) for f in frames)
        def opacity(f):
            return (stands(clip, f)["opacity"][0] if clip.shape is not None else stands(mine, f)["opacity"][0] if mine.shape is not None else 100) * fading(clip, f)
        faded = any(abs(opacity(f) - (stands(mine, f)["opacity"][0] if mine.shape is not None else 100)) > 1 for f in frames)
        if not moved and not faded:
            return 0
        others = [d for d in self.new_deliveries if d["framing"].get(new["id"])] if self.new_deliveries else []
        place = next((d["framing"] for d in others if d["id"] == self.shown), None)
        target = place[new["id"]] if place else new
        curves, every = {}, range(clip.end - clip.start)
        if moved:
            crop, values = placing(self.project["assets"][new["asset"]], self.delivery, clip, frames if len(clip.shape) and any(len(p) > 1 for p in clip.shape.values()) else [0])
            target["crop"], target["fit"] = crop, "contain"
            if "rect" in new:
                new["rect"] = [0, 0, 1, 1]
            for n, (name, near) in enumerate((("x", .0004), ("y", .0004), ("scale", .0008), ("rotation", .02))):
                curves[name] = eased([(f, (v[n],)) for f, v in values], near)
            if place:
                curves.update(zoom=[(0, (1.0,))], pan_x=[(0, (.5,))], pan_y=[(0, (.5,))])
            if any(len(p) > 1 and any(abs(a[1][0] - p[0][1][0]) > .25 for a in p) for key, p in clip.shape.items() if key in ("left", "top", "right", "bottom")):
                self.lose(f"The moving crop of {told} comes back as it stands on its first frame.")
            self.tell(told, "new framing set in the editor", clip.start)
        if faded:
            curves["opacity"] = eased([(f, (min(1.0, opacity(f) / 100),)) for f in every], .004)
            parts = [f"fades {word} over {self.span(n)}" for word, n in (("in", clip.fade_in), ("out", clip.fade_out)) if n]
            self.tell(told, " and ".join(parts) if parts else "new opacity set in the editor", clip.start)
        keyed = target.setdefault("keyframes", {})
        if moved:
            for name in ("zoom", "pan_x", "pan_y"):
                keyed.pop(name, None)
        self.keyed(new, keyed, curves)
        return int(moved)

    def keyed(self, event, keyframes, curves):
        offset = event.get("keyframe_offset", 0)
        for name, points in curves.items():
            points = [{"frame": f + offset, "value": round(v[0], 5)} for f, v in points]
            default = {"x": 0, "y": 0, "scale": 1, "rotation": 0, "opacity": 1, "gain_db": 0}.get(name)
            if len(points) == 1 and points[0]["value"] == default:
                keyframes.pop(name, None)
            else:
                keyframes[name] = points if len(points) > 1 else [{**points[0], "frame": 0}]

    def relevel(self, clip, new, mine, frames, told):
        def wanted(f):
            return (heard(clip, f) if clip.level is not None else heard(mine, f) if mine.level is not None else 1) * fading(clip, f)
        old = clip.origin
        alone = old is None or len(self.pieces.get(old.name, [])) < 2 or not new.get("fade")
        if old is not None and alone and clip.level is not None and not (clip.fade_in or clip.fade_out):
            begin = (clip.into - old.into) * self.fps / old.speed
            if all(same_level(heard(clip, f), heard(old, float(begin) + f)) for f in frames):
                return                                       # the editor left it; ducking and fades follow the new cut
        def made(f):
            return heard(mine, f) if mine.level is not None else 1
        if all(same_level(wanted(f), made(f)) for f in frames):
            return
        ratios = [wanted(f) / made(f) for f in frames if made(f) > .02]
        if ratios and min(ratios) > .001 and max(ratios) / min(ratios) < 1.03 and all(wanted(f) < .04 for f in frames if made(f) <= .02):
            step = 20 * math.log10(sum(ratios) / len(ratios))
            new["gain_db"] = round(min(24, max(-90, new.get("gain_db", 0) + step)), 2)
            self.tell(told, f"{abs(step):.0f} dB {'louder' if step > 0 else 'quieter'}", clip.start)
            return
        curve = eased([(f, (20 * math.log10(min(LOUDEST, max(.001, wanted(f)))) if wanted(f) > .001 else -90.0,)) for f in range(clip.end - clip.start)], .3)
        new.pop("fade", None)
        new["gain_db"] = 0
        if new.get("bus") == "music":
            new["duck_db"] = 0
        self.keyed(new, new.setdefault("keyframes", {}), {"gain_db": curve})
        parts = [f"its sound fades {word} over {self.span(n)}" for word, n in (("in", clip.fade_in), ("out", clip.fade_out)) if n]
        self.tell(told, " and ".join(parts) if parts else "a loudness curve set by the editor" + ("; it no longer steps back under speech by itself" if new.get("bus") == "music" else ""), clip.start)

    def left_over(self, drawn):
        """The closing check: what the new sequence still shows or plays differently from the editor's file."""
        rows = {(kind, r.name): r for kind, lane in (("picture", drawn.picture), ("sound", drawn.sound)) for r in lane}
        result = []
        for clip, new in self.placed:
            picture = clip in self.got.picture
            mine = rows.get(("picture" if picture else "sound", new["id"]))
            where = f"{new['id']} at {self.clock(clip.start)}"
            if mine is None:
                result.append(f"{where}: the {'picture' if picture else 'sound'} is not in the new sequence.")
                continue
            if (mine.start, mine.end) != (clip.start, clip.end):
                result.append(f"{where}: stands at frames {mine.start}-{mine.end}, in the editor's file at {clip.start}-{clip.end}.")
                continue
            still = new.get("freeze") or self.project["assets"][new["asset"]]["kind"] == "image"
            if not still and not clip.graph and abs(mine.into - clip.into) > Fraction(11, 10) * max(1, abs(clip.speed)) / self.fps:
                result.append(f"{where}: begins at another moment of the recording than in the editor's file.")
            if picture and clip.shape is not None and not all(
                    same_place(stands(clip, f), stands(mine, f), self.project["assets"][new["asset"]], self.delivery) for f in looked_at(clip.end - clip.start, 60)):
                result.append(f"{where}: its framing could not be taken over exactly; compare the two pictures.")
        return result


def rising(values):
    """Positions of a longest rising run: the shots that kept their order."""
    best = []
    for n, value in enumerate(values):
        best.append(max((best[m] for m in range(n) if values[m] < value), key=len, default=[]) + [n])
    return set(max(best, key=len, default=[]))


def eased(points, near):
    """Straight lines through `points`, at most 128 of them."""
    while True:
        chosen = simplify(points, (near,))
        if len(chosen) <= 128:
            return chosen
        near *= 1.6


def placing(asset, delivery, clip, frames):
    """The editor's scale, centre, turn and crop as FrameCut's crop and [(frame, (x, y, scale, rotation))]: `shape` turned around."""
    from fc_picture import geometry
    p = asset["probe"]
    gw, gh = geometry(asset)
    wide, high = (p["height"], p["width"]) if abs(p.get("rotation", 0)) % 180 == 90 else (p["width"], p["height"])
    sharper = max(gw, gh) / max(wide, high)
    first = stands(clip, 0)
    left, top, right, bottom = (min(.98, max(0.0, first[side][0] / 100)) for side in ("left", "top", "right", "bottom"))
    w, h = max(.01, 1 - left - right), max(.01, 1 - top - bottom)
    left, top = min(left, 1 - w), min(top, 1 - h)
    base = min(delivery["width"] / (w * gw), delivery["height"] / (h * gh))
    rows = []
    for frame in frames:
        v = stands(clip, frame)
        scale = v["scale"][0] / 100 / sharper
        turn = math.radians(v["rotation"][0])
        dx, dy = (.5 - left - w / 2) * gw * scale, (.5 - top - h / 2) * gh * scale
        x = v["center"][0] * wide - dx * math.cos(turn) + dy * math.sin(turn)
        y = v["center"][1] * high - dx * math.sin(turn) - dy * math.cos(turn)
        rows.append((frame, (min(2.0, max(-2.0, x / delivery["width"])), min(2.0, max(-2.0, y / delivery["height"])), min(8.0, max(.05, scale / base)), v["rotation"][0])))
    return [round(left, 6), round(top, 6), round(w, 6), round(h, 6)], rows


def read_edit(project, root, sequence_id, relative, name=None, deliverable=None, only=None):
    validate(project, root)
    seq = next((s for s in project["sequences"] if s["id"] == sequence_id), None)
    require(seq is not None, "Unknown sequence")
    path = confined(root, relative, True)
    sizes = [d for d in project["deliverables"] if d["sequence"] == sequence_id]
    chosen = next((d for d in sizes if deliverable in (None, d["id"])), None)
    require(chosen or deliverable is None, f"No deliverable {deliverable!r} for this sequence")
    first = next((project["assets"][c["asset"]]["probe"] for c in seq["clips"]), {})
    delivery = chosen or {"id": "", "sequence": sequence_id, "width": first.get("width", 1920), "height": first.get("height", 1080)}
    taken = {s["id"] for s in project["sequences"]}
    new_id = name or next(i for i in (f"{sequence_id[:50]}-editor{'' if n == 1 else f'-{n}'}" for n in range(1, 102)) if i not in taken)
    require(new_id not in taken, f"A sequence {new_id!r} already exists; choose another name with --as")
    got = read_file(path, sequence_id)
    fps = ratio(seq["fps"])
    require(got.fps is None or abs(got.fps - fps) < Fraction(1, 200), f"The editor's timeline runs at {float(got.fps or 0):g} frames a second, this sequence at {float(fps):g}. "
            "Ask for an export of the timeline at the rate it was sent with", "unsupported_operation")
    got.fps = fps
    as_otio = path.suffix.lower() == ".otio"
    require(as_otio or xml_rate(fps), "This frame rate has no Final Cut Pro 7 XML; give the .otio", "unsupported_operation")
    sent = written(project, seq, root, delivery, as_otio)
    if only == "cuts":
        for clip in [*got.picture, *got.sound]:
            clip.shape = clip.level = None
    match(got.picture, sent.picture, fps)
    match(got.sound, sent.sound, fps)
    require(any(r.origin for r in [*got.picture, *got.sound]), "None of the project's shots are in this timeline; check that it belongs to this sequence")

    back = Return(project, seq, delivery, sent, got, new_id)
    new = back.build()
    back.compare()
    names = {d["id"] for d in project["deliverables"]}
    back.new_deliveries, back.shown = [], None
    for d in sizes:
        copied, n = copy.deepcopy(d), 1
        while copied["id"] in names:
            copied["id"], n = f"{d['id'][:50]}-editor{'' if n == 1 else f'-{n}'}", n + 1
        names.add(copied["id"])
        framing = d.get("framing", {})
        copied.update(sequence=new_id, framing={e["id"]: copy.deepcopy(framing[old]) for old, pieces in back.pieces.items() if old in framing for r, e in pieces if r in got.picture})
        back.new_deliveries.append(copied)
        if d is chosen:
            back.shown = copied["id"]
    settle_offsets(new, back.new_deliveries)
    draft = {**project, "locks": [], "sequences": [new], "deliverables": back.new_deliveries}
    shown = next((d for d in back.new_deliveries if d["id"] == back.shown), {**delivery, "sequence": new_id})
    try:
        validate(draft, root)
        back.adjust(written(draft, new, root, shown, as_otio))
        settle_offsets(new, back.new_deliveries)
        validate(draft, root)
    except FrameCutError as error:
        raise FrameCutError(error.code, f"The editor's cut does not fit FrameCut's rules: {error}") from error
    not_taken = back.left_over(written(draft, new, root, shown, as_otio))
    for d, old in zip(back.new_deliveries, sizes):
        if not d["framing"] and "framing" not in old:
            del d["framing"]
    if len(sizes) > 1 and any("framing" in c["text"] for c in back.changes):
        back.lose(f"The framing was changed for {delivery['id']} only; look at the other formats of the new sequence.")
    not_taken += back.lost + [f"{what} at {back.clock(frame)} was made in the editor; make it again in FrameCut." for frame, what in got.odd]
    known = {(name, text) for _, name, text in sent.markers}
    remarks = [{"frame": frame, "clip": next((c["id"] for c in reversed(new["clips"]) if c["start"] <= frame < c["start"] + c["duration"]), None), "text": ": ".join(t for t in (title.strip(), text.strip()) if t)}
               for frame, title, text in [*got.markers, *((r.start, *note) for r in got.picture for note in r.notes)] if (title, text) not in known]
    changed = bool(back.changes or back.missing)
    operations = [{"op": "add_sequence", "value": new}] + ([{"op": "set_deliverables", "value": [*project["deliverables"], *back.new_deliveries]}] if sizes else []) if changed else []
    order = {c["id"]: n for n, c in enumerate([*new["clips"], *new.get("overlays", []), *new.get("audio", [])])}
    back.changes.sort(key=lambda c: (c.get("frame", 0), order.get(c["id"], 0)))
    return {"status": "changed" if changed else "unchanged", "sequence": new_id if changed else sequence_id, "deliverables": [d["id"] for d in back.new_deliveries] if changed else [],
            "duration_frames": [seq["duration"], new["duration"]], "changes": back.changes, "remarks": remarks, "missing_media": back.missing, "not_taken": not_taken, "operations": operations}


def settle_offsets(seq, deliveries):
    """A shot that begins earlier than before would need animation keys before frame 0: its keys move on instead."""
    for lane in ("clips", "overlays", "audio"):
        for event in seq.get(lane, []):
            back = -event.get("keyframe_offset", 0)
            if back <= 0:
                continue
            event.pop("keyframe_offset")
            for keyframes in [event.get("keyframes", {}), *(d["framing"][event["id"]].get("keyframes", {}) for d in deliveries if event["id"] in d["framing"])]:
                for points in keyframes.values():
                    for point in points:
                        point["frame"] += back
