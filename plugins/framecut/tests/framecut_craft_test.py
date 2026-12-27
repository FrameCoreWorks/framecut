"""check-edit: what an editor would send back about a cut that is technically fine."""
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / "skills/framecut/assets/framecut"
sys.path.insert(0, str(ENGINE))
from fc_core import FrameCutError  # noqa: E402
from fc_craft import check_edit  # noqa: E402


def asset(kind, duration, **probe):
    return {"path": "a.mov", "sha256": "a" * 64, "kind": kind, "probe": {"time_base": "1/25", "clock": {"num": 1, "den": 25}, "start_pts": 0, "duration": duration, "has_audio": True, "width": 640, "height": 360, **probe}}


def project(*clips, duration=None, words=None, **lanes):
    at, placed = 0, []
    for i, c in enumerate(clips):
        c = {"id": f"c{i + 1}", "asset": "cam", **c}
        at -= c.get("transition", 0)
        placed.append({**c, "start": at})
        at += c["duration"]
    p = {"schema_version": 1, "id": "cut", "revision": 1, "deliverables": [], "analyses": {},
         "assets": {"cam": asset("video", 600.0), "spare": asset("video", 9.0), "song": asset("audio", 600.0)},
         "sequences": [{"id": "main", "fps": {"num": 25, "den": 1}, "duration": duration or at, "clips": placed, **lanes}]}
    if words:
        p["analyses"]["cam"] = {"source_hash": "a" * 64, "words": words}
    return p


def codes(result):
    return [f["code"] for f in result["findings"]]


# Seven shots of clearly different lengths from different moments: nothing to report.
GOOD = [{"source_in": n * 500, "duration": d} for n, d in enumerate((40, 65, 30, 80, 45, 70, 55))]
MUSIC = {"audio": [{"id": "m", "asset": "song", "start": 0, "duration": 385, "bus": "music"}]}


class Damage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.file = self.root/'observe/cam/analysis.json'
        self.file.parent.mkdir(parents=True)
        self.log = {'source_hash': 'a'*64, 'analyzed_seconds': 10,
                    'picture_errors': [{'start': 1.5, 'end': 2, 'until': 'keyframe'}]}
        self.p = project({'duration': 75, 'source_in': 25})
        self.seq = self.p['sequences'][0]
        self.p['assets']['spare']['kind'] = 'image'

    def review(self):
        from fc_craft import picture_damage
        self.file.write_text(json.dumps(self.log))
        return picture_damage(self.p, self.seq, self.root, 'observe')

    def test_a_trim_and_nonuniform_speed_move_the_error_into_film_time(self):
        self.seq['clips'][0]['start'] = 25
        self.seq['duration'] = 100
        issue, = self.review()[0]
        self.assertEqual((issue['timeline_frames'], issue['source_seconds']), ([37, 50], [1.5, 2]))
        self.seq['clips'][0].update(start=0, duration=100, source_in=0,
                                   speed_curve=[{'frame': 0, 'speed': {'num': 1, 'den': 2}}, {'frame': 100, 'speed': {'num': 3, 'den': 2}}])
        issue, = self.review()[0]
        self.assertEqual(issue['timeline_frames'], [50, 62])

    def test_a_cover_hides_only_the_frames_it_replaces(self):
        cover = {'asset': 'spare', 'id': 'away', 'rect': [0, 0, 1, 1], 'duration': 5, 'start': 15}
        self.seq['overlays'] = [cover]
        self.assertEqual([f['timeline_frames'] for f in self.review()[0]], [[12, 15], [20, 25]])
        cover.update(start=12, duration=13)
        self.assertEqual(self.review(), ([], []))
        cover.update(alpha='straight')
        self.assertEqual(self.review()[0][0]['timeline_frames'], [12, 25])

    def test_a_freeze_can_hold_one_broken_picture_for_the_whole_shot(self):
        clip = self.seq['clips'][0]
        clip.update(source_in=40, freeze=True)
        self.assertEqual(self.review()[0][0]['timeline_frames'], [0, 75])
        clip['source_in'] = 50
        self.assertEqual(self.review(), ([], []))

    def test_incomplete_or_changed_source_reports_are_disclosed(self):
        self.log['analyzed_seconds'] = 2.0
        self.assertIn('--max-seconds', self.review()[1][0])
        self.log['source_hash'] = 'b'*64
        self.assertEqual(self.review()[0], [])
        self.assertIn('no matching', self.review()[1][0])
        self.log['source_hash'] = 'a'*64
        (self.file.parent/'.reuse.json').write_text(json.dumps({'files': {'analysis.json': '0'*64}}))
        self.assertIn('no matching', self.review()[1][0])


class Intent(unittest.TestCase):
    def setUp(self):
        self.p = project({"duration": 250}, words=[{"start": .4, "end": .85}, {"start": 3.65, "end": 4.3}],
                         overlays=[{"id": "view", "asset": "spare", "start": 100, "duration": 35, "rect": [0, 0, 1, 1]}],
                         texts=[{"id": "offer", "text": "Look inside", "anchor": {"clip": "c1", "offset": 218}, "duration": 10}])
        self.p["assets"]["spare"]["sha256"] = "b" * 64

    def test_same_material_different_measured_choices(self):
        for intent, at, evidence in (("interview", 4, "Dialogue track c1"), ("event", 0, "camera sound"),
                                     ("tutorial", 4, "view"), ("family", .85, "2.80 s"), ("ad", 8.72, "offer"),
                                     ("documentary", 4, "spare"), ("music", 5.4, "4.6 s")):
            with self.subTest(intent=intent):
                r = check_edit(self.p, "main", intent=intent)
                self.assertEqual(codes(r), ["text_too_short"])
                self.assertFalse(r["length_checks"])
                self.assertEqual(r["review_point"]["at_seconds"], at)
                self.assertIn(evidence, r["review_point"]["observation"])
                self.assertTrue(r["review_point"]["try"])

    def test_explicit_format_also_checks_length_and_no_intent_keeps_defaults(self):
        self.assertIn("slow_opening", codes(check_edit(self.p, "main")))
        self.assertIn("slow_opening", codes(check_edit(self.p, "main", "short", intent="interview")))
        with self.assertRaises(FrameCutError):
            check_edit(self.p, "main", intent="typo")

    def test_reaction_review_distinguishes_a_return_a_real_response_and_a_borrowed_look(self):
        p = project({"id": "talk", "duration": 100, "source_in": 5}, words=[{"start": 1.54, "end": 2.32, "text": "flower?"}],
                    overlays=[{"id": "opening", "asset": "spare", "start": 0, "duration": 17, "rect": [0, 0, 1, 1]}])
        seq = p["sequences"][0]

        def point():
            return check_edit(p, "main", intent="interview")["review_point"]

        self.assertIn("from opening to talk", point()["observation"])
        look = {"id": "listener", "asset": "cam", "anchor": {"clip": "talk", "offset": 39},
                "duration": 52, "source_in": 44, "rect": [0, 0, 1, 1], "crop": [.5, 0, .5, 1]}
        seq["overlays"].append(look)
        self.assertEqual(point()["at_seconds"], 1.56)
        for fact in ("listener", "flower?", "1.760 s"):
            self.assertIn(fact, point()["observation"])
        look["source_in"] += 50
        self.assertIn("2.000 s later", point()["observation"])
        self.assertIn("in sync", point()["try"])
        look.update(source_in=44, speed={"num": 3, "den": 4})
        self.assertIn("0.510 s earlier", point()["observation"])
        seq["clips"][0]["mute"] = True
        self.assertIn("mute settings", point()["try"])

    def test_independent_recordist_and_a_song_that_leaves_before_the_picture(self):
        seq = self.p["sequences"][0]
        seq["clips"][0]["mute"] = True
        seq["audio"] = [{"id": "mic", "asset": "cam", "start": 25, "duration": 225},
                        {"id": "song", "asset": "song", "bus": "music", "anchor": {"clip": "c1", "offset": 50}, "duration": 150}]
        for intent, at, evidence in (("event", 1, "mic"), ("music", 8, "2.0 s before")):
            point = check_edit(self.p, "main", intent=intent)["review_point"]
            self.assertEqual(point["at_seconds"], at)
            self.assertIn(evidence, point["observation"])

    def test_missing_speech_times_and_silent_picture_do_not_invent_a_pause_or_room_tone(self):
        self.p["analyses"]["cam"]["words"].append({"text": "Lost"})
        self.assertNotIn("gap", check_edit(self.p, "main", intent="family")["review_point"]["observation"])
        self.p["sequences"][0]["clips"][0]["mute"] = True
        for intent in ("family", "event", "documentary", "interview"):
            r = check_edit(self.p, "main", intent=intent)
            self.assertIn("no_sound", codes(r))
            self.assertNotIn("camera sound", r["review_point"]["observation"])


class Numbers(unittest.TestCase):
    def test_blink_groups_keep_an_empty_edge_and_short_searches_in_place(self):
        from unittest.mock import patch
        from fc_craft import EYE_BATCH, closed_eyes
        p = project(*[{"duration": 4, "source_in": 10*n} for n in range(29)])
        seq = p["sequences"][0]
        shots = [{"clips": [c]} for c in seq["clips"]]
        groups = []

        def pictures(root, asset, start, length, *args):
            first = round(start * 25)
            if first == 20:
                return []
            return [(i / 25, first + i) for i in range(round(length * 25))]

        def detect(images, *args):
            groups.append(len(images))
            return [[{}] for _ in images]

        def read(images, *args):
            return [[{"shut": i in (0, 10, 13, 273) or i >= 280, "lids": 0}] for i in images]

        with patch("fc_faces.source_pictures", pictures), patch("fc_faces.find_faces", detect), patch("fc_expression.look_closer", read):
            found = closed_eyes(p, None, seq, shots)
        self.assertLessEqual(max(groups), EYE_BATCH)
        self.assertEqual([(f["clips"][0], f["edge"], f["open_after_frames"]) for f in found],
                         [("c1", "first", 1), ("c2", "first", 1), ("c2", "last", 1),
                          ("c28", "last", 1), ("c29", "first", None), ("c29", "last", None)])

    def test_a_cutaway_changes_two_pictures_and_keeps_the_live_voice(self):
        c = {'id': 'detail', 'asset': 'spare', 'source_in': 0, 'start': 25, 'duration': 40, 'rect': [0, 0, 1, 1]}
        p = project({'duration': 100}, overlays=[c])
        p['assets']['spare']['sha256'] = 'b'*64
        r = check_edit(p, 'main')
        self.assertEqual((r['shot_seconds'], r['cuts_with_sound_running_across']), ([1, 1.6, 1.4], 2))
        self.assertEqual(r['findings'], [])
        p['sequences'][0]['clips'][0]['mute'] = True
        self.assertIn('no_sound', codes(check_edit(p, 'main')))
        c['alpha'] = 'straight'
        self.assertEqual(check_edit(p, 'main')['shots'], 1)

    def test_a_hidden_join_and_repetition_are_not_seen(self):
        p = project({'duration': 50}, {'duration': 50}, overlays=[
            {'id': 'insert', 'asset': 'spare', 'source_in': 0, 'start': 15, 'duration': 70, 'rect': [0, 0, 1, 1]}])
        p['assets']['spare']['sha256'] = 'b'*64
        r = check_edit(p, 'main')
        self.assertEqual(r['shot_seconds'], [.6, 2.8, .6])
        self.assertNotIn('repeated_footage', codes(r))

    def test_a_varied_cut_has_no_findings(self):
        r = check_edit(project(*GOOD, **MUSIC), "main")
        self.assertEqual((r["status"], r["findings"]), ("no_findings", []))
        self.assertEqual((r["shots"], r["median_shot_seconds"], r["longest_shot_seconds"], r["first_change_seconds"]), (7, 2.2, 3.2, 1.6))
        self.assertEqual((r["cuts_per_minute"], r["format"], r["unused_assets"]), (23.4, "short", ["spare"]))

    def test_the_same_second_twice_is_named(self):
        clips = [dict(c) for c in GOOD]
        clips[5]["source_in"] = clips[1]["source_in"] + 10            # 55 of 65 frames come back
        r = check_edit(project(*clips, **MUSIC), "main")
        self.assertEqual(codes(r), ["repeated_footage"])
        self.assertEqual(r["findings"][0]["clips"], ["c2", "c6"])
        self.assertIn("2.2 s", r["findings"][0]["message"])

    def test_dissolve_handles_and_half_a_second_are_not_a_repeat(self):
        clips = [dict(c) for c in GOOD]
        clips[1]["source_in"] = clips[0]["source_in"] + 40 - 12
        clips[1].update(transition=12)
        self.assertNotIn("repeated_footage", codes(check_edit(project(*clips, duration=385, **MUSIC), "main")))

    def test_a_long_still_shot_is_named_unless_something_changes_in_it(self):
        clips = [dict(c) for c in GOOD]
        clips[3]["duration"] = 150
        audio = {"audio": [{"id": "m", "asset": "song", "start": 0, "duration": 455}]}
        self.assertEqual(codes(check_edit(project(*clips, **audio), "main")), ["long_hold"])
        text = {"texts": [{"id": "t", "text": "One word", "start": 200, "duration": 60}]}
        self.assertEqual(codes(check_edit(project(*clips, **audio, **text), "main")), [])
        clips[3]["keyframes"] = {"zoom": [{"frame": 0, "value": 1}, {"frame": 149, "value": 1.2}]}
        self.assertEqual(codes(check_edit(project(*clips, **audio), "main")), [])

    def test_a_person_talking_may_hold_longer(self):
        words = [{"id": f"w{i}", "text": "word", "start": i * .5, "end": i * .5 + .45} for i in range(40)]
        r = check_edit(project({"source_in": 0, "duration": 70}, {"source_in": 100, "duration": 150}, {"source_in": 8000, "duration": 60}, words=words), "main")
        self.assertNotIn("long_hold", codes(r))

    def test_review_windows_match_a_full_scan_on_reordered_and_overlapping_speech(self):
        from fractions import Fraction
        from unittest.mock import patch
        from fc_captions import WordTimes
        from fc_heard import planned_words
        from fc_sound import _spoken
        from fc_speech import check_speech
        words = [{"id": f"w{i}", "text": f"word{i}.", "start": i * .5, "end": i * .5 + .45} for i in range(800)]
        words[38]["end"] = 22.6   # a long overlapping word beginning before the 20 s cut
        p = project(*[{"source_in": i*25, "duration": 150} for i in (220, 375, 20, 118, 22, 84)], words=words)
        seq = p["sequences"][0]
        seen, near = [], WordTimes.near

        def count(index, a, b):
            window = near(index, a, b)
            seen.append(len(window))
            return window

        checks = [lambda: check_speech(p, "main"), lambda: planned_words(p, seq),
                  lambda: _spoken(p, seq, Fraction(25)), lambda: check_edit(p, "main", "short")]
        for check in checks:
            seen.clear()
            with patch.object(WordTimes, "near", count):
                actual = check()
            with patch.object(WordTimes, "near", lambda index, a, b: list(zip(index.units, index.spans))):
                self.assertEqual(actual, check())
            self.assertTrue(seen)
            self.assertLess(sum(seen), len(words))

    def test_a_late_first_change_is_named_in_a_short_film_only(self):
        clips = [dict(c) for c in GOOD]
        clips[0]["duration"] = 90
        audio = {"audio": [{"id": "m", "asset": "song", "start": 0, "duration": 435}]}
        self.assertEqual(codes(check_edit(project(*clips, **audio), "main")), ["slow_opening"])
        self.assertEqual(codes(check_edit(project(*clips, **audio), "main", "long")), [])

    def test_even_lengths(self):
        clips = [{"source_in": n * 500, "duration": 50 + n % 2} for n in range(8)]
        r = check_edit(project(*clips, **{"audio": [{"id": "m", "asset": "song", "start": 0, "duration": 404}]}), "main")
        self.assertEqual(codes(r), ["even_rhythm"])

    def test_silence_and_missing_sound(self):
        muted = [{**c, "mute": True} for c in GOOD]
        self.assertEqual(codes(check_edit(project(*muted), "main")), ["no_sound"])
        late = {"audio": [{"id": "m", "asset": "song", "start": 100, "duration": 285}]}
        r = check_edit(project(*muted, **late), "main")
        self.assertEqual(codes(r), ["silent_stretch"])
        self.assertIn("0.00-4.00 s", r["findings"][0]["message"])

    def test_sound_cut_on_every_picture_cut(self):
        self.assertEqual(codes(check_edit(project(*GOOD), "main")), ["sound_stops_at_every_cut"])

    def test_text_too_short_to_read(self):
        text = {"texts": [{"id": "t", "text": "A whole sentence that nobody can read this fast", "start": 0, "duration": 20}]}
        r = check_edit(project(*GOOD, **MUSIC, **text), "main")
        self.assertEqual((codes(r), r["findings"][0]["clips"]), (["text_too_short"], ["t"]))

    def test_a_cut_that_changes_nothing(self):
        clips = [dict(c) for c in GOOD]
        clips[2]["source_in"] = clips[1]["source_in"] + clips[1]["duration"]
        r = check_edit(project(*clips, **MUSIC), "main")
        self.assertEqual((codes(r), r["findings"][0]["clips"]), (["cut_changes_nothing"], ["c2", "c3"]))
        clips[2]["crop"] = [.2, .2, .6, .6]                           # a punch-in is a change
        self.assertEqual(codes(check_edit(project(*clips, **MUSIC), "main")), [])

    def test_unknown_sequence(self):
        with self.assertRaises(FrameCutError):
            check_edit(project(*GOOD), "other")


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is missing")
class Pictures(unittest.TestCase):
    """A source with three scenes: 0-4 s, 4-8 s and 8-12 s; in the second a square moves on the right."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name).resolve()
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "smptebars=s=320x180:r=25:d=4", "-f", "lavfi", "-i", "color=c=0x204060:s=320x180:r=25:d=4",
                        "-f", "lavfi", "-i", "color=c=white:s=40x40:r=25:d=4", "-f", "lavfi", "-i", "mandelbrot=s=320x180:r=25", "-f", "lavfi", "-i", "sine=f=300:d=8,apad=whole_dur=12", "-map", "[v]", "-map", "4:a", "-filter_complex",
                        "[1][2]overlay=x=240:y='20+30*t':shortest=1[b];[3]trim=duration=4,setpts=PTS-STARTPTS[m];[0][b][m]concat=n=3:v=1,format=yuv420p[v]", str(cls.root / "a.mp4")], check=True)
        cls.fc("init", "--id", "cut")
        cls.fc("ingest", "--asset", "cam", "--media", "a.mp4", "--base-revision", "1")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def fc(cls, command, *args):
        run = subprocess.run([sys.executable, str(ENGINE / "framecut.py"), command, str(cls.root / "project.json"), *args], capture_output=True, text=True)
        assert run.returncode == 0, run.stderr
        return json.loads(run.stdout)

    def check(self, name, *clips, intent=None):
        path = self.root / "project.json"
        saved = path.read_text()
        p = json.loads(saved)
        tick = p["assets"]["cam"]["probe"]["clock"]["den"]
        at = 0
        placed = []
        for i, (second, frames, extra) in enumerate(clips):
            placed.append({"id": f"c{i + 1}", "asset": "cam", "start": at, "duration": frames, "source_in": round(second * tick), **extra})
            at += frames
        p["sequences"] = [{"id": "main", "fps": {"num": 25, "den": 1}, "duration": at, "clips": placed}]
        path.write_text(json.dumps(p))
        try:
            extra = ["--intent", intent] if intent else []
            return self.fc("check-edit", "--sequence", "main", "--out", f"{name}.json", "--sheet", f"{name}.jpg", *extra), json.loads((self.root / f"{name}.json").read_text())
        finally:
            path.write_text(saved)

    def test_tutorial_follows_the_largest_shift_in_movement(self):
        r, full = self.check("lesson", (0.4, 40, {}), (4.4, 60, {}), (9, 35, {}), intent="tutorial")
        self.assertEqual(r["review_point"], full["review_point"])
        shift = max((j for j in full["joins"] if j["eye_travel"] is not None), key=lambda j: j["eye_travel"])
        self.assertEqual(r["review_point"]["at_seconds"], shift["seconds"])
        self.assertIn(str(shift["motion_after_at"]), r["review_point"]["observation"])

    def test_run_the_skill_review_command_on_an_interview_with_an_insert(self):
        skill = (ENGINE.parents[1] / "SKILL.md").read_text(encoding="utf-8")
        command = next(shlex.split(s) for s in skill.split("`") if s.startswith("python3 assets/framecut/framecut.py check-edit "))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project_path = root / command[3]
            project_path.parent.mkdir()
            p = json.loads((self.root / "project.json").read_text())
            shutil.copyfile(self.root / "a.mp4", project_path.parent / "a.mp4")
            tick = p["assets"]["cam"]["probe"]["clock"]["den"]
            p["sequences"] = [{"id": "main", "fps": {"num": 25, "den": 1}, "duration": 100,
                               "clips": [{"asset": "cam", "id": "speaker", "start": 0, "duration": 100}],
                               "overlays": [{"asset": "cam", "id": "view", "start": 25, "duration": 50,
                                             "rect": [0, 0, 1, 1], "source_in": tick * 5}]}]
            project_path.write_text(json.dumps(p))
            scan = project_path.parent / "analysis/all/cam/analysis.json"
            scan.parent.mkdir(parents=True)
            scan.write_text(json.dumps({"source_hash": p["assets"]["cam"]["sha256"], "analyzed_seconds": 12,
                                        "picture_errors": [{"start": 1.2, "end": 2.9}]}))
            raw = subprocess.check_output([sys.executable, str(ENGINE.parents[1] / command[1]), *command[2:]], cwd=root)
            review = json.loads(raw)
            self.assertEqual(review["intent"], "interview")
            self.assertEqual(review["review_point"]["at_seconds"], 1)
            self.assertNotIn("picture_decode_error", codes(review))
            self.assertTrue((project_path.parent / review["sheets"][0]).is_file())
            self.assertTrue((project_path.parent / review["path"]).is_file())

    def test_joins_are_measured_and_drawn(self):
        r, full = self.check("joins", (0.4, 40, {}), (4.4, 60, {}), (9, 35, {}))
        self.assertEqual([(j["from"], j["to"], j["kind"]) for j in full["joins"]], [("c1", "c2", "cut"), ("c2", "c3", "cut")])
        self.assertTrue((self.root / "joins.jpg").stat().st_size > 2000 and r["sheets"] == ["joins.jpg"])
        self.assertGreater(full["joins"][0]["motion_after_at"][0], .6)            # the moving square is on the right
        self.assertNotIn("jump_cut", codes(full))

    def test_nearby_review_frames_share_a_read_and_keep_their_own_clock(self):
        from fractions import Fraction
        from unittest.mock import patch
        from fc_media import run
        from fc_picture import clip_frame, clip_samples
        asset = json.loads((self.root / "project.json").read_text())["assets"]["cam"]
        tick = asset["probe"]["clock"]["den"]
        event = {"id": "move", "duration": 72, "source_in": round(8.05 * tick),
                 "keyframes": {"zoom": [{"frame": 0, "value": 1}, {"frame": 71, "value": 1.3}]},
                 "speed_curve": [{"frame": 0, "speed": {"num": 1, "den": 2}}, {"frame": 72, "speed": {"num": 3, "den": 2}}]}
        delivery, fps, frames = {"width": 160, "height": 90}, Fraction(30), [0, 4, 33, 67, 71]
        for clip, reads in ((event, 3), ({"id": "hold", "duration": 72, "source_in": tick * 9,
                                         "freeze": True, "keyframes": event["keyframes"]}, 1)):
            args = (self.root, asset, clip, delivery, fps)
            expected = [clip_frame(*args, f, 30).tobytes() for f in frames]
            self.assertNotEqual(expected[0], expected[-1])
            with patch("fc_media.run", wraps=run) as decode:
                self.assertEqual([im.tobytes() for im in clip_samples(*args, frames, 30)], expected)
                self.assertEqual(decode.call_count, reads)

    def test_an_incomplete_burst_retries_the_original_frames(self):
        from fractions import Fraction
        from unittest.mock import patch
        from fc_media import run
        from fc_picture import clip_frame, clip_samples
        asset = json.loads((self.root / "project.json").read_text())["assets"]["cam"]
        args = (self.root, asset, {"id": "shot", "duration": 24}, {"width": 160, "height": 90}, Fraction(25))
        frames = [0, 3]
        def read(command, *a, **kw):
            if command[command.index("-frames:v") + 1] == "4":
                return b"truncated", ""
            return run(command, *a, **kw)
        with patch("fc_media.run", side_effect=read) as decode:
            pictures = [im.tobytes() for im in clip_samples(*args, frames, 30)]
            self.assertEqual(decode.call_count, 3)
        self.assertEqual(pictures, [clip_frame(*args, f, 30).tobytes() for f in frames])

    def test_a_return_to_the_interview_uses_the_original_frame_after_the_insert(self):
        from unittest.mock import patch
        from fc_picture import clip_frame
        p = json.loads((self.root/'project.json').read_text())
        tick = p['assets']['cam']['probe']['clock']['den']
        p['sequences'] = [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 150,
                           'clips': [{'id': 'talk', 'asset': 'cam', 'duration': 150, 'start': 0}],
                           'overlays': [{'id': 'scene', 'asset': 'cam', 'source_in': 9*tick, 'duration': 50,
                                         'anchor': {'clip': 'talk', 'offset': 60}, 'rect': [0, 0, 1, 1]}]}]
        with patch('fc_picture.clip_frame', wraps=clip_frame) as get:
            r = check_edit(p, 'main', root=self.root, sheet=self.root/'insert.jpg')
        self.assertEqual([(j['from'], j['to'], j['seconds']) for j in r['joins']], [('talk', 'scene', 2.4), ('scene', 'talk', 4.4)])
        seen = [(c.args[2]['id'], c.args[5]) for c in get.call_args_list]
        for edge in [('talk', 59), ('scene', 0), ('scene', 49), ('talk', 110)]:
            self.assertIn(edge, seen)
        self.assertNotIn('looks_the_same', codes(r))
        self.assertEqual(r['sheets'], ['insert.jpg'])

    def test_a_jump_inside_one_framing(self):
        _, full = self.check("jump", (4.2, 30, {}), (6.8, 28, {}), (9, 50, {}))
        self.assertIn("jump_cut", codes(full))
        _, full = self.check("punched", (4.2, 30, {}), (6.8, 28, {"crop": [.45, .3, .5, .5]}), (9, 50, {}))
        self.assertNotIn("jump_cut", codes(full))

    def test_a_recording_that_went_silent_counts_as_silence(self):
        _, full = self.check("quiet", (0.4, 40, {}), (4.4, 60, {}), (8.5, 50, {}))
        self.assertEqual([f["message"][:33] for f in full["findings"] if f["code"] == "silent_stretch"], ["Nothing sounds at 4.00-6.00 s: ca"])

    def test_the_sound_under_a_cut_must_actually_play(self):
        from fc_craft import measure, quiet_clips
        p = json.loads((self.root / "project.json").read_text())
        tick = p["assets"]["cam"]["probe"]["clock"]["den"]
        seq = project({"source_in": 0, "duration": 25, "gain_db": -70},
                      {"source_in": 5*tick, "duration": 25, "mute": True},
                      audio=[{"id": "song", "asset": "cam", "source_in": 9*tick, "bus": "music",
                              "anchor": {"clip": "c1", "offset": 0}, "duration": 50}])["sequences"][0]
        quiet = quiet_clips(p, self.root, seq)
        self.assertEqual(quiet, {"song", "c1"})
        report, _ = measure(p, seq, "short", quiet)
        self.assertIn("no_sound", codes(report))
        self.assertEqual(report["cuts_with_sound_running_across"], 0)
        seq["audio"][0]["source_in"] = tick
        seq["clips"][0].update(gain_db=0, keyframes={"gain_db": [{"frame": 0, "value": -70}]})
        quiet = quiet_clips(p, self.root, seq)
        self.assertEqual(quiet, {"c1"})
        report, _ = measure(p, seq, "short", quiet)
        self.assertNotIn("no_sound", codes(report))
        self.assertEqual(report["cuts_with_sound_running_across"], 1)

    def test_an_applied_voice_can_change_which_part_of_a_recording_is_silent(self):
        from fc_craft import quiet_clips
        p = json.loads((self.root / "project.json").read_text())
        asset = p["assets"]["cam"]
        tick = asset["probe"]["clock"]["den"]
        seq = project({"source_in": 0, "duration": 25}, {"source_in": 9*tick, "duration": 25})["sequences"][0]
        self.assertEqual(quiet_clips(p, self.root, seq), {"c2"})
        voice = self.root / "late.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=4,adelay=8000", str(voice)], check=True)
        asset["voice"] = {"path": voice.name}
        self.assertEqual(quiet_clips(p, self.root, seq), {"c1"})

    def test_peak_checks_reuse_only_equal_windows_and_keep_their_own_names(self):
        from unittest.mock import patch
        from fc_craft import quiet_clips
        from fc_media import run
        p = json.loads((self.root / "project.json").read_text())
        tick = p["assets"]["cam"]["probe"]["clock"]["den"]
        seq = project({"source_in": 0, "duration": 100, "mute": True}, audio=[
            {"id": f"sound{i}", "asset": "cam", "source_in": second*tick, "start": i*25,
             "duration": 25, "gain_db": gain, "bus": "sfx"}
            for i, (second, gain) in enumerate(((9, 0), (1, 0), (1, -80), (9, 0)))])["sequences"][0]
        with patch("fc_media.run", wraps=run) as calls:
            self.assertEqual(quiet_clips(p, self.root, seq), {"sound0", "sound2", "sound3"})
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(calls.call_args.args[0].count("-i"), 3)

        # An older log that omits the name of a filter cannot say which window was quiet.
        with patch("fc_media.run", side_effect=[("", "max_volume: -91 dB"), ("", "max_volume: -91 dB"),
                                                ("", "max_volume: -10 dB"), ("", "max_volume: -80 dB")]):
            self.assertEqual(quiet_clips(p, self.root, seq), {"sound0", "sound2", "sound3"})

    def test_the_same_picture_again_from_another_moment(self):
        _, full = self.check("alike", (0.2, 30, {}), (4.5, 45, {}), (2.4, 38, {}))
        self.assertEqual([f["clips"] for f in full["findings"] if f["code"] == "looks_the_same"], [["c1", "c3"]])


if __name__ == "__main__":
    unittest.main()
