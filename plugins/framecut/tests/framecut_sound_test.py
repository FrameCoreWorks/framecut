"""sound-cues: the moments and the free time a composer or sound designer gets from a locked cut."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ENGINE = TESTS.parent / "skills/framecut/assets/framecut"
sys.path[:0] = [str(ENGINE), str(TESTS)]
from fc_core import FrameCutError  # noqa: E402
from fc_sound import sound_cues  # noqa: E402
from framecut_craft_test import project  # noqa: E402

CLIPS = [{"source_in": 0, "duration": 100}, {"source_in": 2500, "duration": 75, "transition": 25, "transition_style": "dissolve"}, {"source_in": 5000, "duration": 100, "mute": True}]
WORDS = [{"text": "one", "start": 1.0, "end": 1.4}, {"text": "two", "start": 1.6, "end": 2.0}, {"text": "late", "start": 3.9, "end": 4.6}, {"text": "three", "start": 101.0, "end": 101.5}, {"text": "muted", "start": 201.0, "end": 202.0}]


class SoundCues(unittest.TestCase):
    def test_cuts_dissolves_titles_and_moves_are_named_with_their_time(self):
        p = project(*CLIPS, words=WORDS, texts=[{"id": "t", "text": "Open now\nsmall", "start": 160, "duration": 40}])
        p["sequences"][0]["clips"][2]["keyframes"] = {"scale": [{"frame": 10, "value": 1.0}, {"frame": 14, "value": 1.2}, {"frame": 90, "value": 1.22}]}
        r = sound_cues(p, "main")
        self.assertEqual([(m["t"], m["what"]) for m in r["moments"]], [(3.5, "transition"), (6.0, "cut"), (6.4, "title"), (6.4, "move")])
        self.assertEqual(r["moments"][2]["label"], "Open now")
        self.assertEqual(r["seconds"], 10.0)
        self.assertIn([6.4, "Open now"], r["strongest"])

    def test_speech_follows_the_words_and_leaves_room(self):
        r = sound_cues(project(*CLIPS, words=WORDS), "main")
        self.assertEqual(r["speech"], [[1.0, 2.0], [3.9, 4.5]])      # joined across 0.2 s; the muted clip is silent; "late" ends with its clip
        self.assertEqual(r["free_of_speech"], [[0.0, 1.0], [2.0, 3.9], [4.5, 10.0]])
        self.assertEqual(r["warnings"], [])

    def test_a_clip_nobody_transcribed_counts_as_speech_and_says_so(self):
        r = sound_cues(project(*CLIPS), "main")
        self.assertEqual(r["speech"], [[0.0, 6.0]])
        self.assertIn("c1", r["warnings"][0])
        with self.assertRaises(FrameCutError):
            sound_cues(project(*CLIPS), "other")

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run([sys.executable, str(ENGINE / "framecut.py"), "sound-cues", "--help"], capture_output=True, text=True, cwd=tmp)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("--sequence", run.stdout)


if __name__ == "__main__":
    unittest.main()
