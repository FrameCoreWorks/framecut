"""check-edit: what an editor would send back about a cut that is technically fine."""
import json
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


class Numbers(unittest.TestCase):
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

    def check(self, name, *clips):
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
            return self.fc("check-edit", "--sequence", "main", "--out", f"{name}.json", "--sheet", f"{name}.jpg"), json.loads((self.root / f"{name}.json").read_text())
        finally:
            path.write_text(saved)

    def test_joins_are_measured_and_drawn(self):
        r, full = self.check("joins", (0.4, 40, {}), (4.4, 60, {}), (9, 35, {}))
        self.assertEqual([(j["from"], j["to"], j["kind"]) for j in full["joins"]], [("c1", "c2", "cut"), ("c2", "c3", "cut")])
        self.assertTrue((self.root / "joins.jpg").stat().st_size > 2000 and r["sheets"] == ["joins.jpg"])
        self.assertGreater(full["joins"][0]["motion_after_at"][0], .6)            # the moving square is on the right
        self.assertNotIn("jump_cut", codes(full))

    def test_a_jump_inside_one_framing(self):
        _, full = self.check("jump", (4.2, 30, {}), (6.8, 28, {}), (9, 50, {}))
        self.assertIn("jump_cut", codes(full))
        _, full = self.check("punched", (4.2, 30, {}), (6.8, 28, {"crop": [.45, .3, .5, .5]}), (9, 50, {}))
        self.assertNotIn("jump_cut", codes(full))

    def test_a_recording_that_went_silent_counts_as_silence(self):
        _, full = self.check("quiet", (0.4, 40, {}), (4.4, 60, {}), (8.5, 50, {}))
        self.assertEqual([f["message"][:33] for f in full["findings"] if f["code"] == "silent_stretch"], ["Nothing sounds at 4.00-6.00 s: ca"])

    def test_the_same_picture_again_from_another_moment(self):
        _, full = self.check("alike", (0.2, 30, {}), (4.5, 45, {}), (2.4, 38, {}))
        self.assertEqual([f["clips"] for f in full["findings"] if f["code"] == "looks_the_same"], [["c1", "c3"]])


if __name__ == "__main__":
    unittest.main()
