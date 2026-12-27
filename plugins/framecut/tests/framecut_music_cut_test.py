"""Shots measured in bars and beats of a song, and the check that the finished cuts land on them."""
import json
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / "skills/framecut/assets/framecut"
sys.path.insert(0, str(ENGINE))
from fc_assembly import plan_assembly  # noqa: E402
from fc_core import FrameCutError, apply_operations  # noqa: E402
from fc_music import Song, check_music  # noqa: E402

SONG = "a" * 64


def grid(bpm=126.0, bars=40, first=0.31, meter=4, confidence="clear", sections=((1, 8), (9, 16), (17, 40))):
    p = 60 / bpm
    beats = [round(first + i * p, 4) for i in range(bars * meter)]
    line = lambda n: round(first + (n - 1) * meter * p, 4)
    return {"schema": "framecore-music-map/1", "source_hash": SONG, "tempo": {"kind": "steady", "bpm": bpm}, "beats": beats, "warnings": [],
            "meter": {"beats_per_bar": meter, "confidence": confidence},
            "bars": [{"bar": n, "beat": (n - 1) * meter, "start": line(n), "end": line(n + 1)} for n in range(1, bars + 1)],
            "sections": [{"letter": chr(65 + i), "bars": list(b), "start": line(b[0]), "end": line(b[1] + 1), "energy": "low"} for i, b in enumerate(sections)]}


def project():
    def asset(kind, sha, duration, **probe):
        return {"path": f"{sha[0]}.mov", "sha256": sha, "kind": kind,
                "probe": {"time_base": "1/48000" if kind == "audio" else "1/25000", "clock": {"num": 1, "den": 48000 if kind == "audio" else 25000},
                          "start_pts": 0, "duration": duration, "has_audio": kind == "audio", **probe}}
    return {"schema_version": 1, "id": "clip", "revision": 1, "analyses": {}, "sequences": [], "deliverables": [],
            "assets": {"song": asset("audio", SONG, 80.0), "cam": asset("video", "b" * 64, 60.0), "short": asset("video", "c" * 64, 2.0), "pic": asset("image", "d" * 64, 1.0)}}


class Base(unittest.TestCase):
    def plan(self, *clips, music=None, g=None, **spec):
        g = g or grid()
        return plan_assembly(project(), {"sequence": "main", "fps": 25, "music": {"asset": "song", "beats": "b.json", **(music or {})}, "clips": list(clips), **spec}, g)

    def fails(self, message, *clips, **k):
        with self.assertRaises(FrameCutError) as e:
            self.plan(*clips, **k)
        self.assertIn(message, str(e.exception))


class SoundMap(Base):
    """An Earshot sound map is accepted wherever a beats file is, and FrameCut's own beats file needs no Earshot."""
    def wrap(self, song, **fields):
        inner = {k: v for k, v in song.items() if k != "source_hash"} if song else None
        return {"schema": "framecore-sound-map/1", "file": {"name": "song.wav", "sha256": SONG}, "warnings": [], "music": inner, **fields}

    def test_the_same_song_gives_the_same_cuts_from_either_file(self):
        shots = [{"asset": "cam", "in": 1, "bars": 2}, {"asset": "cam", "in": 9, "beats": 3}]
        own, mapped = (self.plan(*shots, music={"from_bar": 5}, g=g) for g in ({**grid(), "pulse": "clear"}, self.wrap({**grid(), "pulse": "clear"})))
        self.assertEqual(own, mapped)
        p, _ = apply_operations(project(), own["operations"])
        self.assertEqual(check_music(p, "main", {**grid(), "pulse": "clear"}), check_music(p, "main", self.wrap({**grid(), "pulse": "clear"})))

    def test_its_doubts_are_repeated(self):
        r = self.plan({"asset": "cam", "in": 1, "bars": 2}, g=self.wrap({**grid(), "pulse": "weak"}, warnings=["music_under_voice: read through the voice"]))
        self.assertTrue(any("low_confidence" in w for w in r["warnings"]) and any("music_under_voice" in w for w in r["warnings"]), r["warnings"])

    def test_no_music_and_another_file_are_refused(self):
        self.fails("holds no music", {"asset": "cam", "in": 1, "bars": 2}, g=self.wrap(None))
        self.fails("another audio file", {"asset": "cam", "in": 1, "bars": 2}, g=self.wrap(grid(), file={"name": "x", "sha256": "f" * 64}))


class Cutting(Base):
    def test_count_matches_rounded_endpoints_even_with_a_lead_and_short_final_bar(self):
        g = grid(bpm=180, bars=30, first=.01)
        g["bars"][-1]["end"] = g["beats"][-1] + .005
        for rate in (Fraction(2), Fraction(30000, 1001)):
            song = Song(g, rate, start=Fraction(5, 3), lead=2)
            marks = [b for b in song.beats if b < song.lines[-1] - Fraction(1, 100)] + song.lines[-1:]
            for kind, times in (("bars", song.lines), ("beats", marks)):
                frames = list(map(song.frame, times))
                for at in (0, 1, 7, frames[-2]):
                    left = [f for f in frames if f > at]
                    for n in {1, len(left)} if left else ():
                        self.assertEqual(song.end_of({kind: n}, at, "test"), left[n - 1])
                    with self.assertRaises(FrameCutError):
                        song.end_of({kind: len(left) + 1}, at, "test")

    def test_every_bar_cut_is_rounded_from_the_song_and_never_drifts(self):
        g = grid()
        r = self.plan(*[{"asset": "cam", "in": 1, "bars": 1} for _ in range(30)], music={"from_bar": 1}, g=g)
        start = g["bars"][0]["start"]
        for n, shot in enumerate(r["shots"]):
            self.assertLessEqual(abs(shot["start_frame"] - (g["bars"][n]["start"] - start) * 25), 0.5)

    def test_the_song_is_laid_under_the_whole_sequence(self):
        r = self.plan({"asset": "cam", "in": 0, "bars": 2}, music={"from_bar": 9, "gain_db": -1})
        event, = r["operations"][0]["value"]["audio"]
        self.assertEqual((event["asset"], event["bus"], event["start"], event["gain_db"], event["duration"]), ("song", "music", 0, -1, r["duration_frames"]))
        self.assertAlmostEqual(event["source_in"] / 48000, grid()["bars"][8]["start"], 3)

    def test_from_seconds_the_first_bar_count_runs_to_the_next_bar_line(self):
        r = self.plan({"asset": "cam", "in": 0, "bars": 1}, {"asset": "cam", "in": 5, "beats": 2}, music={"from": 0})
        self.assertEqual(r["shots"][0]["duration_frames"], round(0.31 * 25))
        self.assertEqual(r["duration_frames"], round((0.31 + 2 * 60 / 126) * 25))

    def test_until_names_a_bar_a_beat_or_a_second_of_the_song(self):
        g = grid()
        for until, second in (({"bar": 3}, g["bars"][2]["start"]), ({"bar": 3, "beat": 3}, g["beats"][10]), (4.4, 4.4)):
            r = self.plan({"asset": "cam", "in": 0, "until": until}, music={"from": 0})
            self.assertEqual(r["duration_frames"], round(second * 25), until)

    def test_the_last_bar_line_can_end_the_film(self):
        r = self.plan({"asset": "cam", "in": 0, "until": {"bar": 41}}, music={"from_bar": 33})
        self.assertEqual(r["duration_frames"], round(8 * 4 * 60 / 126 * 25))

    def test_the_last_beats_can_be_counted_to_the_last_bar_line(self):
        r = self.plan({"asset": "cam", "in": 0, "beats": 4}, music={"from_bar": 40})
        self.assertEqual(r["duration_frames"], round(4 * 60 / 126 * 25))

    def test_lead_frames_put_the_picture_before_the_beat_but_not_the_start(self):
        a, b = (self.plan(*[{"asset": "cam", "in": 0, "bars": 1}] * 3, music={"from_bar": 1, "lead_frames": n}) for n in (0, 2))
        self.assertEqual([s["start_frame"] for s in b["shots"]], [0] + [s["start_frame"] - 2 for s in a["shots"][1:]])

    def test_a_dissolve_is_complete_on_the_beat(self):
        a = self.plan(*[{"asset": "cam", "in": 1, "bars": 1}] * 2, music={"from_bar": 1})
        b = self.plan({"asset": "cam", "in": 1, "bars": 1}, {"asset": "cam", "in": 1, "bars": 1, "transition": {"seconds": 0.4}}, music={"from_bar": 1})
        self.assertEqual(b["shots"][1]["start_frame"] + 10, a["shots"][1]["start_frame"])
        self.assertEqual(b["duration_frames"], a["duration_frames"])

    def test_a_still_and_a_speed_change_fill_the_bar(self):
        r = self.plan({"asset": "pic", "bars": 1}, {"asset": "cam", "in": 2, "bars": 1, "speed": "1/2"}, music={"from_bar": 1})
        self.assertEqual(r["duration_frames"], round(8 * 60 / 126 * 25))
        self.assertAlmostEqual(r["shots"][1]["actual_out"] - 2, r["shots"][1]["duration_frames"] / 50, 3)

    def test_a_movement_lands_on_the_beat(self):
        r = self.plan({"asset": "cam", "in": 0, "bars": 1}, {"asset": "cam", "bars": 2, "hit": {"source": 12.0, "on": {"bar": 3}}}, music={"from_bar": 1})
        s = r["shots"][1]
        target = round(8 * 60 / 126 * 25)
        self.assertAlmostEqual(s["actual_in"] + (target - s["start_frame"]) / 25, 12.0, 2)

    def test_the_table_says_where_in_the_song_each_shot_begins(self):
        r = self.plan({"asset": "cam", "in": 0, "bars": 1}, {"asset": "cam", "in": 0, "beats": 2}, {"asset": "cam", "in": 0, "beats": 2}, music={"from_bar": 9})
        self.assertEqual([(s["song"]["bar"], s["song"]["beat"], s["song"]["section"]) for s in r["shots"]], [(9, 1, "B"), (10, 1, "B"), (10, 3, "B")])

    def test_mistakes_are_named(self):
        self.fails("short", {"asset": "short", "in": 1, "bars": 2}, music={"from_bar": 1})
        self.fails("one of", {"asset": "cam", "in": 0, "bars": 1, "beats": 2})
        self.fails("one of", {"asset": "cam", "in": 0, "out": 2, "bars": 1})
        self.fails("bar 41", {"asset": "cam", "in": 0, "until": {"bar": 60}})
        self.fails("already", {"asset": "cam", "in": 0, "bars": 4}, {"asset": "cam", "in": 0, "until": {"bar": 2}}, music={"from_bar": 1})
        self.fails("hit", {"asset": "cam", "bars": 1, "hit": {"source": 12, "on": {"bar": 30}}}, music={"from_bar": 1})
        self.fails("before the start", {"asset": "cam", "bars": 2, "hit": {"source": 0.1, "on": {"bar": 2}}}, music={"from_bar": 1})
        with self.assertRaises(FrameCutError) as e:
            plan_assembly(project(), {"sequence": "main", "fps": 25, "clips": [{"asset": "cam", "in": 0, "bars": 1}]})
        self.assertIn("music", str(e.exception))
        self.fails("another audio file", {"asset": "cam", "in": 0, "bars": 1}, g={**grid(), "source_hash": "e" * 64})

    def test_bars_without_a_known_downbeat_warn(self):
        r = self.plan({"asset": "cam", "in": 0, "bars": 1}, g=grid(confidence="uncertain"))
        self.assertTrue(any("downbeat" in w for w in r["warnings"]))


class Checking(Base):
    def check(self, lengths, start=0, source=None, g=None, fps=25, **timing):
        g = g or grid()
        p = project()
        clips, at = [], 0
        for i, n in enumerate(lengths):
            clips.append({"id": f"c{i}", "asset": "cam", "start": at, "duration": n, "source_in": 0})
            at += n
        source = g["bars"][0]["start"] if source is None else source
        p, _ = apply_operations(p, [{"op": "add_sequence", "value": {"id": "main", "fps": {"num": fps, "den": 1}, "duration": at, "clips": clips,
                                     "audio": [{"id": "m", "asset": "song", "start": start, "duration": at - start, "source_in": round(source * 48000), "bus": "music", **timing}]}}])
        return check_music(p, "main", g)

    def bars(self, n, first=1):
        lines = [round((n - first) * 4 * 60 / 126 * 25) for n in range(first, first + n + 1)]
        return [b - a for a, b in zip(lines, lines[1:])]

    def codes(self, r):
        return {f["code"] for f in r["findings"]}

    def test_cuts_on_bars_pass(self):
        r = self.check([sum(self.bars(16)[i:i + 2]) if i % 3 else sum(self.bars(16)[i:i + 2]) for i in range(0, 16, 2)])
        self.assertEqual((r["cuts_on_bar"], r["cuts_off"]), (7, 0))
        self.assertNotIn("off_the_beat", self.codes(r))

    def test_lengths_added_by_hand_are_caught_as_drift(self):
        r = self.check([48] * 24)
        self.assertIn("drift", self.codes(r))

    def test_a_cut_between_beats_and_a_late_cut_are_told_apart(self):
        b = self.bars(4)
        r = self.check([b[0] + 6, b[1] - 6 + 3, b[2] - 3, b[3]])
        self.assertEqual([c["place"] for c in r["cuts"]], ["half_beat", "late", "bar"])

    def test_a_slightly_early_cut_counts_as_on_the_beat(self):
        b = self.bars(3)
        r = self.check([b[0] - 2, b[1], b[2] + 2])
        self.assertEqual([c["place"] for c in r["cuts"]], ["bar", "bar"])

    def test_the_same_moment_is_judged_the_same_at_every_rate(self):
        """100 ms early is on the beat and 67 ms late is not, at 30 and at 60; frames alone would swap the first one."""
        step = 4 * 60 / 126
        for early, late in ((0.1, 0.067), (0.034, 0.1)):
            places = []
            for fps in (30, 60):
                ends = [round(step * fps) - round(early * fps), round(2 * step * fps) + round(late * fps), round(3 * step * fps), round(4 * step * fps)]
                places.append([c["place"] for c in self.check([b - a for a, b in zip([0, *ends], ends)], fps=fps)["cuts"]])
            self.assertEqual(places[0], places[1])
            self.assertEqual(places[0], ["bar", "late", "bar"])

    def test_a_section_that_starts_without_a_cut_is_named(self):
        b = self.bars(12)
        r = self.check([sum(b[:7]), sum(b[7:10]), sum(b[10:])])
        f = next(f for f in r["findings"] if f["code"] == "section_without_cut")
        self.assertIn("B", f["message"])

    def test_full_inserts_replace_hidden_cuts_and_return_to_the_song(self):
        g = grid(bpm=120, first=0)
        result = self.plan(*[{"asset": "cam", "in": 0, "beats": 2} for _ in range(4)], g=g,
                           cutaways=[{"asset": "short", "id": "hands", "in": 0, "at": .84, "seconds": 1.36}])
        p, _ = apply_operations(project(), result["operations"])
        cuts = check_music(p, "main", g)["cuts"]
        self.assertEqual([(c["clip"], c["frame"]) for c in cuts], [("hands", 21), ("c03", 55), ("c04", 75)])

    def test_the_same_length_over_and_over_is_mentioned(self):
        self.assertIn("even_rhythm", self.codes(self.check(self.bars(12))))

    def test_four_beats_stay_four_beats_across_a_tempo_change(self):
        g = grid(first=0, bars=12, sections=((1, 4), (5, 12)))
        def second(i):
            return min(i, 16) * .6 + max(0, i - 16) * .48
        g["beats"] = [second(i) for i in range(48)]
        for i, bar in enumerate(g["bars"]):
            bar.update(start=second(i * 4), end=second((i + 1) * 4))
        for section in g["sections"]:
            start, stop = section["bars"]
            section.update(start=second((start - 1) * 4), end=second(stop * 4))
        g["tempo"] = {"kind": "steps"}
        r = self.check([60] * 4 + [48] * 8, g=g)
        self.assertEqual([s["beats"] for s in r["shot_beats"]], [4] * 12)
        self.assertEqual(len(next(f["clips"] for f in r["findings"] if f["code"] == "even_rhythm")), 12)
        # Half of the last slow beat and half of the first fast one.
        r = self.check([385, 27, 40], g=g, fps=50, source=1.6)
        self.assertEqual(r["shot_beats"][1]["beats"], 1)

    def test_do_not_invent_a_rhythm_after_the_end_of_the_map(self):
        g = grid(bpm=120, first=0, bars=2, sections=((1, 2),))
        r = self.check([50] * 12, g=g)
        self.assertEqual([s["beats"] for s in r["shot_beats"]], [4, 4] + [None] * 10)
        self.assertNotIn("even_rhythm", self.codes(r))
        self.assertGreater(r["cuts_outside_the_map"], 0)

    def test_the_song_may_start_later_in_the_film(self):
        b = self.bars(4)
        r = self.check([50 + b[0], b[1], b[2]], start=50)
        self.assertEqual([c["place"] for c in r["cuts"]], ["bar", "bar"])

    def test_speed_and_a_fitted_song_report_lateness_in_picture_frames(self):
        g = grid(bpm=120, first=0)
        twice = {"num": 2, "den": 1}
        for change in ({"speed": twice}, {"speed_curve": [{"frame": f, "speed": twice} for f in (0, 90)]}):
            r = self.check([30, 32, 28], source=2, g=g, fps=30, **change)
            self.assertEqual([(c["place"], c["off_frames"]) for c in r["cuts"]], [("bar", 0), ("late", 2)])
            self.assertEqual(r["cuts"][0]["song_seconds"], 4)
            self.assertEqual(r["shot_beats"][0]["beats"], 4)

    def test_a_ramp_moves_the_half_beat_and_the_new_section(self):
        g = grid(bpm=120, first=0, sections=((1, 4), (5, 40)))
        curve = [{"frame": f, "speed": {"num": n, "den": 1}} for f, n in ((0, 1), (300, 2))]
        r = self.check([150, 150], g=g, fps=30, speed_curve=curve)
        cut, = r["cuts"]
        self.assertEqual((cut["song_seconds"], cut["place"]), (6.25, "half_beat"))
        self.assertEqual([s["beats"] for s in r["shot_beats"]], [12.5, 17.5])
        self.assertIn("6.13 s", next(f["message"] for f in r["findings"] if f["code"] == "section_without_cut"))

    def test_a_run_before_the_song_is_not_counted_in_beats(self):
        result = self.check([25] * 12, start=250)
        self.assertIsNone(result["shot_beats"][0]["beats"])
        self.assertNotIn("even_rhythm", self.codes(result))
        self.assertEqual(result["cuts"][0]["frame"], 250)

    def test_check_includes_the_first_frame_of_each_new_music_piece(self):
        g = grid(bpm=120, first=0)
        plan = self.plan(*[{"asset": "cam", "in": 0, "bars": 1} for _ in range(3)], g=g)
        p, _ = apply_operations(project(), plan["operations"])
        first, = p["sequences"][0]["audio"]
        parts = [{**first, "duration": 50}, {**first, "id": "tail", "start": 50, "duration": 100, "source_in": 4 * 48000}]
        p, _ = apply_operations(p, [{"op": "set_audio", "sequence": "main", "value": parts}])
        self.assertEqual([(row["frame"], row["bar"]) for row in check_music(p, "main", g)["cuts"]], [(50, 3), (100, 4)])

    def test_repeated_music_shares_one_map_without_sharing_its_clock(self):
        from unittest.mock import patch
        import fc_music
        g = grid(bpm=120, first=0)
        p, _ = apply_operations(project(), self.plan(*[{"asset": "cam", "in": 0, "bars": 1} for _ in range(8)], g=g)["operations"])
        first, = p["sequences"][0]["audio"]
        parts = [{**first, "id": f"m{i}", "start": i * 50, "duration": 50, "source_in": (7 - i) * 2 * 48000} for i in range(8)]
        p, _ = apply_operations(p, [{"op": "set_audio", "sequence": "main", "value": parts}])
        with patch("fc_music._exact", wraps=fc_music._exact) as exact:
            report = check_music(p, "main", g)
        self.assertEqual([cut["bar"] for cut in report["cuts"]], list(range(7, 0, -1)))
        self.assertEqual(exact.call_count, len(g["beats"]) + len(g["bars"]) + 1 + 2 * len(g["sections"]))

    def test_a_sequence_without_the_song_is_refused(self):
        with self.assertRaises(FrameCutError):
            self.check([40, 40], g={**grid(), "source_hash": "f" * 64})

    def test_review_a_recorded_performance_under_silent_cutaways(self):
        g = grid(bpm=120, first=0)
        p = project()
        p["assets"]["cam"]["sha256"] = SONG
        p["assets"]["cam"]["probe"]["has_audio"] = True
        seq = dict(id="live", duration=200, fps={"num": 25, "den": 1},
                   clips=[dict(id="stage", asset="cam", duration=200, start=0, source_in=50000)],
                   overlays=[dict(id="hands", asset="short", start=50, duration=50, mute=True, rect=[0, 0, 1, 1])])
        p, _ = apply_operations(p, [{"op": "add_sequence", "value": seq}])
        report = check_music(p, "live", g)
        self.assertEqual([(c["clip"], c["frame"], c["bar"]) for c in report["cuts"]], [("hands", 50, 3), ("stage", 100, 4)])
        self.assertEqual([s["beats"] for s in report["shot_beats"]], [4, 4, 8])
        shot = p["sequences"][0]["clips"][0]
        for field in ("mute", "freeze"):
            shot[field] = True
            with self.assertRaises(FrameCutError):
                check_music(p, "live", g)
            del shot[field]

    def test_a_sting_cut_from_the_same_file_cannot_move_the_score(self):
        g = grid(bpm=120, first=0)
        p, _ = apply_operations(project(), self.plan(*[{"asset": "cam", "in": 0, "bars": 1} for _ in range(3)], g=g)["operations"])
        original = check_music(p, "main", g)
        p["sequences"][0]["audio"].insert(0, dict(id="accent", asset="song", start=0, duration=60, source_in=123456, bus="sfx"))
        self.assertEqual(check_music(p, "main", g), original)


class CommandLine(unittest.TestCase):
    def test_the_map_and_click_follow_the_selected_microphone_and_its_late_start(self):
        from fc_core import file_hash
        from fc_media import ffmpeg, ingest
        from fc_music import same_track
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pulse = "0.8*sin(2*PI*60*t)*exp(-30*mod(t\\,0.5))"
            ffmpeg(["-f", "lavfi", "-i", f"aevalsrc={pulse}:s=48000:d=10", str(root / "song.wav")])
            ffmpeg(["-i", str(root / "song.wav"), "-af", "adelay=800", str(root / "direct.wav")])
            ffmpeg(["-f", "lavfi", "-i", "color=gray:s=64x64:d=10.8:r=25",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=10.8", "-itsoffset", "0.8", "-i", str(root / "song.wav"),
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-c:a", "pcm_s16le", str(root / "show.mov")])
            def fc(*args):
                done = subprocess.run([sys.executable, str(ENGINE / "framecut.py"), args[0], str(root / "p.json"), *args[1:]],
                                      capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            fc("init", "--id", "concert")
            fc("ingest", "--asset", "stage", "--media", "show.mov", "--audio-index", "2", "--base-revision", "1")
            fc("ingest", "--asset", "direct", "--media", "direct.wav", "--base-revision", "2")
            for name in ("stage", "direct"):
                fc("beats", "--asset", name, "--click", name + "-click.wav", "--accents", "--out", name + ".json")
            stage, direct = [json.loads((root / (name + ".json")).read_text()) for name in ("stage", "direct")]
            self.assertEqual(stage["audio_index"], 2)
            self.assertGreater(len(stage["beats"]), 10)
            for key in ("beats", "accents", "bars"):
                self.assertEqual(stage[key], direct[key])
            self.assertEqual(file_hash(root / "stage-click.wav"), file_hash(root / "direct-click.wav"))
            self.assertFalse(same_track(ingest(root, "show.mov", "other", audio_index=1), stage))
            asset = ingest(root, "show.mov", "stage", audio_index=2)
            self.assertFalse(same_track(asset, {"source_hash": asset["sha256"]}))
            asset["voice"] = {"path": "song.wav", "sha256": file_hash(root / "song.wav")}
            self.assertFalse(same_track(asset, stage))
            self.assertTrue(same_track(asset, {**stage, "voice_hash": asset["voice"]["sha256"]}))

    def test_from_song_to_checked_cut(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pulse = "0.8*sin(2*PI*60*t)*exp(-30*mod(t\\,0.5))"
            for args in (["-f", "lavfi", "-i", f"aevalsrc={pulse}:d=24:s=22050", str(root / "song.wav")],
                         ["-f", "lavfi", "-i", "testsrc=s=160x90:r=25:d=12", "-pix_fmt", "yuv420p", str(root / "cam.mp4")]):
                subprocess.run(["ffmpeg", "-v", "error", *args], check=True)

            def fc(*args):
                done = subprocess.run([sys.executable, "-B", str(ENGINE / "framecut.py"), *map(str, args)], capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stderr)
                return json.loads(done.stdout)
            p = root / "p.json"
            fc("init", p, "--id", "clip")
            fc("ingest", p, "--asset", "song", "--media", "song.wav", "--base-revision", 1)
            fc("ingest", p, "--asset", "cam", "--media", "cam.mp4", "--base-revision", 2)
            fc("beats", p, "--asset", "song", "--bpm", 120, "--downbeat-at", 0, "--out", "beats.json")
            (root / "spec.json").write_text(json.dumps({"sequence": "main", "fps": 25, "music": {"asset": "song", "beats": "beats.json", "from_bar": 1},
                                                        "clips": [{"asset": "cam", "in": 1, "bars": 2}, {"asset": "cam", "in": 3, "beats": 2}, {"asset": "cam", "in": 5, "bars": 1}]}))
            fc("plan-assembly", p, "--spec", root / "spec.json", "--out", "plan.json", "--ops-out", "ops.json")
            fc("apply", p, "--ops", root / "ops.json", "--reason", "cut", "--base-revision", 3)
            r = fc("check-music", p, "--sequence", "main", "--beats", "beats.json", "--out", "check.json")
            self.assertEqual((r["cuts_on_bar"], r["cuts_on_beat"], r["cuts_off"]), (1, 1, 0))
            self.assertTrue((root / "check.json").is_file())
            r = fc("sound-cues", p, "--sequence", "main", "--out", "cues.json")
            cues = json.loads((root / "cues.json").read_text())
            self.assertEqual([m["what"] for m in cues["moments"]], ["cut", "cut"])
            self.assertEqual((r["moments"], r["placed"], cues["speech"]), (2, {"music": 1, "sfx": 0}, []))


if __name__ == "__main__":
    unittest.main()
