#!/usr/bin/env python3
"""Choose the frame rate of a new film and say why in one sentence.

    frame_rate.py                                     graphics that mostly stand and can be read: 30
    frame_rate.py --motion fast                       a hand, a cursor, a swipe, scrolling or travelling type: 60
    frame_rate.py --motion poses                      drawn characters, cut paper, stop motion: 24
    frame_rate.py interview.mp4 broll.mov             the recording decides
    frame_rate.py interview.mp4 --motion fast         twice the recording's rate: 25 -> 50, 30 -> 60
    frame_rate.py interview.mp4 --place instagram     25 -> 50, because Instagram asks for at least 30
    frame_rate.py --footage 25:40 --footage 24:6      rates and seconds without the files
    frame_rate.py --delivery 25                       the order or the station's sheet names the rate
    frame_rate.py --keep 25                           an accepted film keeps its rate
    frame_rate.py --wanted 60                         the user's own choice always wins; doubts are warnings

One file has one rate. Times are planned in seconds, so the choice never changes how long anything lasts.
Shared byte for byte by FrameCut (the owner) and FrameMotion. Standard library; ffprobe only when files are named.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from fractions import Fraction

NTSC = (Fraction(24000, 1001), Fraction(30000, 1001), Fraction(60000, 1001))
WHOLE = tuple(map(Fraction, (24, 25, 30, 48, 50, 60)))
MOTIONS = ("calm", "fast", "poses")
# What the services themselves publish (read 2026-12-25). An upload limit is not a promise of how it plays afterwards.
PLACES = {
    "instagram": (30, 60, "https://help.instagram.com/1038071743007909"),
    "facebook": (24, 60, "https://developers.facebook.com/docs/video-api/guides/reels-publishing"),
    "tiktok": (23, 60, "https://developers.tiktok.com/docs/en/content-posting-api-media-requirements"),
    "youtube": (None, None, "https://support.google.com/youtube/answer/1722171"),
    "web": (None, None, None),
    "tv": (None, None, None),
}
NAMES = {"instagram": "Instagram", "facebook": "Facebook", "tiktok": "TikTok", "youtube": "YouTube"}


def rate(value):
    """25, "25", "30000/1001" or {"num": 30000, "den": 1001}; 29.97, 23.976 and 59.94 mean the exact fractions."""
    if isinstance(value, dict):
        value = f"{value.get('num')}/{value.get('den')}"
    text = str(value).strip()
    if isinstance(value, bool) or not re.fullmatch(r"\d{1,10}(/\d{1,10}|\.\d{1,6})?", text) or re.search(r"/0+$", text):
        raise ValueError(f"not a frame rate: {value!r}; use 25 or 30000/1001")
    exact = Fraction(text)
    if "." in text:
        exact = next((n for n in NTSC if abs(n - exact) < Fraction(1, 100)), exact)
    if not 1 <= exact <= 1000:
        raise ValueError(f"not a frame rate: {value!r}")
    return exact


def spelled(fps):
    return str(fps.numerator) if fps.denominator == 1 else f"{fps.numerator}/{fps.denominator}"


def label(fps):
    return spelled(fps) if fps.denominator == 1 else f"{float(fps):.2f} ({spelled(fps)})"


def camera_rate(fps):
    """The camera's own rate behind a measured one: phones report 29.87 for a recording made at 30."""
    if not Fraction(47, 2) <= fps <= 61:
        return fps                                  # a slow screen capture or a high-speed recording stays what it is
    near = min((*NTSC, *WHOLE), key=lambda s: abs(s - fps))
    return near if abs(near - fps) <= Fraction(1, 20) else min(WHOLE, key=lambda s: abs(s - fps))


def recorded_rate(average, nominal):
    """The rate a recording was made at. A phone that slowed down in low light averages 27 but was set to 30."""
    return nominal if nominal in (*NTSC, *WHOLE) and Fraction(82, 100) * nominal < average < nominal else average


def film_rate(source):
    """A usual film rate on which a recording falls evenly: its own, or a multiple or a part of it."""
    while source > 61:
        source /= 2
    if source < Fraction(47, 2):
        return next((w for w in WHOLE if (w / source).denominator == 1), Fraction(30))
    return camera_rate(source)


def shown(source, fps):
    """How the pictures of a recording fall on the film's frames, at normal speed."""
    ratio = fps / source
    if ratio.denominator == 1:
        return {"even": True, "text": "every picture once" if ratio == 1 else "every picture exactly twice" if ratio == 2 else f"every picture exactly {ratio} times"}
    if (1 / ratio).denominator == 1:
        return {"even": True, "text": f"one picture in {1 / ratio}"}
    if abs(ratio - round(ratio)) < Fraction(1, 200) and round(ratio) >= 1:
        return {"even": True, "text": f"every picture {round(ratio)} times, with one more or less every {round(float(1 / abs(fps - round(ratio) * source)))} s"}
    if ratio < Fraction(11, 10) and ratio > Fraction(10, 11):
        gap = round(float(abs(fps - source)), 2)
        return {"even": False, "text": f"{gap:g} picture{'' if gap == 1 else 's'} a second {'repeated' if ratio > 1 else 'left out'}, a small hitch in slow pans"}
    if ratio > 1:
        low = int(ratio)
        return {"even": False, "text": f"pictures {low} or {low + 1} times in turn, so slow pans pulse"}
    return {"even": False, "text": "some pictures are left out, so slow pans jump"}


def choose(motion="calm", footage=(), place="web", delivery=None, keep=None, wanted=None, family=None):
    """`footage` is (rate, seconds) pairs. Returns the rate, one sentence, what else is possible and what to watch."""
    if motion not in MOTIONS:
        raise ValueError(f"motion is one of {', '.join(MOTIONS)}")
    if place not in PLACES:
        raise ValueError(f"place is one of {', '.join(PLACES)}")
    if family not in (None, 25, 30):
        raise ValueError("family is 25 or 30")
    keep, wanted, delivery = (None if v is None else rate(v) for v in (keep, wanted, delivery))
    if keep and wanted and keep != wanted:
        raise ValueError(f"the accepted film runs at {label(keep)}; another rate is a new version of it: leave keep out")
    low, high, _ = PLACES[place]
    totals = {}
    for value, seconds in footage:
        source = rate(value)
        totals[source] = totals.get(source, 0) + max(0, float(seconds))
    main = max(totals, key=totals.get) if totals else None
    main_source = camera_rate(main) if main else None
    camera = film_rate(main) if main else None
    if camera and motion != "fast" and main > 61 and camera > 47:
        camera /= 2                              # a 120 fps recording played at normal speed is ordinary film
    double = camera * 2 if camera and camera < 31 else None

    if keep:
        fps, why = keep, "the accepted film already runs at this rate, and changing it would move its cuts"
    elif wanted:
        fps, why = wanted, "you chose it"
    elif delivery:
        fps, why = delivery, "the delivery specification asks for it"
    elif camera and motion == "fast" and double:
        fps = double
        why = f"the recording at {label(main_source)} stays even, {shown(main_source, fps)['text']}, and the fast graphics get {round(double)} positions a second"
    elif camera and double and low and round(camera) < low:
        fps = double
        why = f"{NAMES[place]} asks for at least {low}, and the recording at {label(main_source)} stays even: {shown(main_source, fps)['text']}"
    elif camera:
        fps, why = camera, "it is the recording's own rate, so nothing is repeated or left out"
        if camera != main_source:
            why = f"the recording at {label(main_source)} falls evenly on it: {shown(main_source, fps)['text']}"
    elif motion == "poses" and family != 25:
        fps, why = Fraction(24), "drawn poses are held for two frames, 12 drawings a second, as in hand animation"
        if low and fps < low:
            fps, why = Fraction(low), f"{NAMES[place]} asks for at least {low}, and drawings held for two frames, 15 a second, still look made by hand"
    elif motion == "fast":
        fps = Fraction(50 if family == 25 else 60)
        why = "the movement is fast and continuous, and closer positions keep its edges clear"
    else:
        fps = Fraction(25 if family == 25 and not (low and low > 25) else 50 if family == 25 else 30)
        why = "the words and shapes mostly stand and can be read, so more pictures would only double the rendering"
        if family == 25:
            why = "it joins material made at 25" + (f", and {NAMES[place]} asks for at least {low}" if fps == 50 else "")

    warnings = []
    if low and round(fps) < low:
        warnings.append(f"{NAMES[place]} asks for at least {low} frames a second.")
    if high and fps > high:
        warnings.append(f"{NAMES[place]} takes at most {high} frames a second.")
    if delivery and fps != delivery:
        warnings.append(f"The delivery specification asks for {label(delivery)}; make a separate version for it.")
    if place == "tv" and not delivery:
        warnings.append("Television has no common rate: take rate, scan and field order from the station's own sheet before building.")
    rows = []
    for source, seconds in sorted(totals.items(), key=lambda r: -r[1]):
        own = camera_rate(source)
        row = {"fps": spelled(own), "seconds": round(seconds, 3), **shown(own, fps)}
        if own != source:
            row["measured"] = round(float(source), 3)
        rows.append(row)
        if not row["even"]:
            better = f"; {label(own * 2)} would be even" if source == main and own < 31 and fps > own * Fraction(3, 2) else ""
            warnings.append(f"Recording at {label(own)} in a film at {label(fps)}: {row['text']}{better}. Look at its slow pans.")

    options = []
    if not keep and not delivery:
        if camera:
            options = [(camera, "half the rendering, graphics move in larger steps")] if fps == double else \
                [(double, "smoother graphics over the same recording, twice the rendering")] if double else \
                [(camera / 2, "half the rendering, every second recorded picture")] if camera > 47 and motion != "fast" else []
        elif family == 25:
            options = [(Fraction(50), "smoother fast moves, still even with 25 fps material"), (Fraction(25), "half the rendering, larger steps in fast moves")]
        elif motion == "fast":
            options = [(Fraction(30), "half the rendering, larger steps in fast moves"), (Fraction(50), "for a film joined with 25 fps material")]
        else:
            options = [(Fraction(60), "smoother fast moves, twice the rendering"), (Fraction(25), "for a film joined with 25 fps material")]
    alternatives = [{"fps": spelled(f), "when": text} for f, text in options if f and f != fps and not (low and round(f) < low)]
    return {"schema": "frame-rate/1", "fps": spelled(fps), "num": fps.numerator, "den": fps.denominator,
            "sentence": f"{label(fps)} frames a second: {why}.", "why": why, "motion": motion, "place": place,
            "footage": rows, "alternatives": alternatives, "warnings": warnings,
            "work_vs_30": round(float(fps / 30), 2)}


def probe(path):
    """(rate, seconds, the rate varies) of a video file."""
    done = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                           "stream=avg_frame_rate,r_frame_rate,duration:format=duration", "-of", "json", "--", str(path)],
                          capture_output=True, text=True, stdin=subprocess.DEVNULL)
    data = json.loads(done.stdout or "{}") if done.returncode == 0 else {}
    stream = next(iter(data.get("streams") or []), None)
    if not stream or stream.get("avg_frame_rate") in (None, "0/0"):
        raise ValueError(f"no moving picture in {path}")
    average, nominal = rate(stream["avg_frame_rate"]), stream.get("r_frame_rate")
    nominal = average if nominal in (None, "0/0") else Fraction(nominal)
    varies = abs(nominal / average - 1) > Fraction(1, 200)
    return recorded_rate(average, nominal), float(stream.get("duration") or data.get("format", {}).get("duration") or 0), varies


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", help="recordings the film is cut from")
    parser.add_argument("--footage", action="append", default=[], metavar="FPS[:SECONDS]")
    parser.add_argument("--motion", choices=MOTIONS, default="calm", help="how the graphics move (default: calm)")
    parser.add_argument("--place", choices=tuple(PLACES), default="web", help="where the film will be shown")
    parser.add_argument("--delivery", help="rate named by the order or the station's sheet")
    parser.add_argument("--keep", help="rate of a film that is already accepted")
    parser.add_argument("--wanted", help="the user's own choice")
    parser.add_argument("--family", type=int, choices=(25, 30), help="25 when it joins material made at 25 or 50")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        footage, varying = [], []
        for item in args.footage:
            value, _, seconds = item.partition(":")
            footage.append((rate(value), float(seconds or 1)))
        for path in args.files:
            value, seconds, varies = probe(path)
            footage.append((value, seconds))
            varying += [path] if varies else []
        result = choose(args.motion, footage, args.place, args.delivery, args.keep, args.wanted, args.family)
    except (ValueError, FileNotFoundError) as error:
        parser.exit(2, f"frame_rate: {error}\n")
    result["warnings"] += [f"{path}: the camera changed its rate while recording; convert it to a constant rate before other tools use it." for path in varying]
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    print(result["sentence"])
    for option in result["alternatives"]:
        print(f"  or {option['fps']}: {option['when']}")
    for warning in result["warnings"]:
        print(f"  note: {warning}")


if __name__ == "__main__":
    main()
