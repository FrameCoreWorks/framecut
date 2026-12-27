"""The voice at a cut, and planned words against the words heard in the finished film."""
import math
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / "skills/framecut/assets/framecut"
sys.path.insert(0, str(ENGINE))
import fc_heard  # noqa: E402
from fc_media import probe  # noqa: E402

RATE = 16000


def words(*items):
    return [{"id": f"w{i}", "text": t, "start": a, "end": b} for i, (t, a, b) in enumerate(items)]


def heard(text):
    return [{"text": t} for t in text.split()]


class Heard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        # A "voice" of four held sounds, one second each, half a second of near silence after each.
        with wave.open(str(cls.root / "talk.wav"), "wb") as f:
            f.setnchannels(1), f.setsampwidth(2), f.setframerate(RATE)
            f.writeframes(b"".join(struct.pack("<h", int((9000 if (n / RATE) % 1.5 < 1 else 20) * math.sin(n * .08))) for n in range(RATE * 6)))
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=gray:s=64x64:r=25:d=6", "-i", str(cls.root / "talk.wav"),
                        "-c:v", "libx264", "-c:a", "pcm_s16le", str(cls.root / "talk.mov")], check=True)
        cls.asset = {"path": "talk.mov", "probe": probe(cls.root / "talk.mov")}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def project(self, *cuts):
        base = self.asset["probe"].get("time_base", "1/12800")
        num, den = (int(x) for x in str(base).split("/")) if isinstance(base, str) else (base["num"], base["den"])
        clips = [{"id": f"c{i}", "asset": "talk", "source_in": round(a * den / num), "duration": round((b - a) * 25)} for i, (a, b) in enumerate(cuts, 1)]
        for n, clip in enumerate(clips):
            clip["start"] = sum(c["duration"] for c in clips[:n])
        said = words(*((t, i * 1.5, i * 1.5 + 1) for i, t in enumerate(("one", "two", "three", "four"))))
        return {"assets": {"talk": self.asset}, "analyses": {"talk": {"language": "en", "words": said}},
                "sequences": [{"id": "main", "fps": {"num": 25, "den": 1}, "duration": sum(c["duration"] for c in clips), "clips": clips}]}

    def test_a_cut_in_a_held_sound_is_named_and_a_cut_in_a_pause_is_not(self):
        found, unjudged = fc_heard.voice_at_cuts(self.project((0, 1.2), (1.4, 2.0), (3.6, 4.2)), self.root, "main")
        self.assertEqual([(f["events"], f["code"]) for f in found], [(["c2"], "voice_cut_in_mid_sound"), (["c3"], "voice_cut_in_mid_sound")])
        self.assertEqual([f["at_seconds"] for f in found], [1.8, 1.8])
        self.assertEqual(unjudged, [])

    def test_a_long_measurement_keeps_the_same_levels_off_the_process_log(self):
        from fc_media import run
        from fc_shots import sound_levels
        path = self.root / "talk.wav"
        direct = sound_levels(path, 0, 6, run, 0)
        folders = []

        def bounded(argv, timeout, cwd):
            folders.append(Path(cwd))
            out, errors = run(argv, timeout, cwd)
            self.assertEqual(out, "")
            return out, errors

        # The source ends after six seconds even when asked for a six-hour window.
        long = sound_levels(path, 0, 21600, bounded, 0)
        self.assertEqual(len(direct), 300)
        self.assertEqual(list(long), direct)
        self.assertEqual(len(folders), 1)
        self.assertFalse(folders[0].exists())

    def test_voice_at_cuts_uses_the_picture_clock_and_the_applied_voice(self):
        from fc_core import file_hash
        # At 1.2 on the picture the delayed microphone is 0.6 into a sustained sound. At 0.2 it is silent.
        late = self.root / 'late.mov'
        subprocess.run(['ffmpeg', '-v', 'error', '-i', str(self.root / 'talk.mov'), '-itsoffset', '0.6',
                        '-i', str(self.root / 'talk.wav'), '-map', '0:v', '-map', '1:a', '-c', 'copy', str(late)], check=True)
        p = self.project((.2, 1.2))
        asset = p['assets']['talk'] = {'path': late.name, 'probe': probe(late)}
        self.assertEqual([f['at_seconds'] for f in fc_heard.voice_at_cuts(p, self.root, 'main')[0]], [1.0])
        clean = self.root / 'talk.wav'
        asset['voice'] = {'path': clean.name, 'sha256': file_hash(clean)}
        self.assertEqual([f['at_seconds'] for f in fc_heard.voice_at_cuts(p, self.root, 'main')[0]], [1.0])
        shifted = self.root / 'shift.wav'
        subprocess.run(['ffmpeg', '-v', 'error', '-i', str(clean), '-af', 'adelay=800', str(shifted)], check=True)
        asset['voice'] = {'path': shifted.name, 'sha256': file_hash(shifted)}
        self.assertEqual(fc_heard.voice_at_cuts(p, self.root, 'main'), ([], []))

    def test_only_a_complete_verified_measurement_on_this_track_can_serve_the_next_edit(self):
        from unittest.mock import patch
        from fc_core import file_hash
        from fc_media import ingest, inspect_media, recording_levels
        from fc_shots import sound_levels
        path = self.root / "takes.mka"
        subprocess.run(["ffmpeg", "-v", "error", "-stream_loop", "4", "-i", str(self.root / "talk.wav"), "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=121",
                        "-map", "0:a", "-map", "1:a", "-filter:a:0", "apad=whole_dur=121", "-c:a", "flac", str(path)], check=True)
        asset = ingest(self.root, path.name, "takes", audio_index=0)
        seconds = asset["probe"]["duration"]
        expected = list(recording_levels(self.root, asset, seconds))
        with patch("fc_shots.sound_levels", wraps=sound_levels) as measure:
            inspect_media(self.root, asset, self.root / "part", max_seconds=120, cache_project="test")
            inspect_media(self.root, asset, self.root / "full", cache_project="test")
            self.assertEqual(measure.call_count, 2)
            p = self.project()
            p["assets"]["talk"] = asset
            p["sequences"][0].update(duration=25, audio=[{"asset": "talk", "id": "cue", "source_in": 500, "start": 0, "duration": 25}])
            findings, _ = fc_heard.voice_at_cuts(p, self.root, "main", cache_project="test")
            self.assertEqual([f["at_seconds"] for f in findings], [0.0])
            self.assertEqual(list(recording_levels(self.root, asset, seconds, "test")), expected)
            self.assertEqual(measure.call_count, 2)
            saved, = (self.root / ".framecut/test/cache/levels").glob("*.json")
            saved.write_text('{"levels":"AAAA","proof":"bad"}')
            self.assertEqual(list(recording_levels(self.root, asset, seconds, "test")), expected)
            self.assertEqual(measure.call_count, 3)
            other = ingest(self.root, path.name, "takes", audio_index=1)
            self.assertLess(max(recording_levels(self.root, other, seconds, "test", voice=True)), -85)
            other["voice"] = {"path": "talk.wav", "sha256": file_hash(self.root / "talk.wav")}
            self.assertGreater(max(recording_levels(self.root, other, seconds, "test", voice=True)), -25)
            self.assertEqual(measure.call_count, 5)

    def test_a_split_that_plays_on_is_not_a_cut(self):
        found, _ = fc_heard.voice_at_cuts(self.project((0, .4), (.4, 1.2)), self.root, "main")
        self.assertEqual(found, [])

    def test_one_frame_hole_in_a_held_voice_leaves_two_edges(self):
        p = self.project((0, .4), (.4, 1.2))
        p['sequences'][0]['clips'][1]['start'] += 1
        found, _ = fc_heard.voice_at_cuts(p, self.root, 'main')
        self.assertEqual([f['at_seconds'] for f in found], [.4, .44])

    def test_planned_words_follow_a_speed_change_inside_the_shot(self):
        p = self.project((0, 4.0))
        seq = p['sequences'][0]
        seq['clips'][0]['speed_curve'] = [{'frame': 0, 'speed': {'num': 1, 'den': 2}},
                                          {'frame': 100, 'speed': {'num': 3, 'den': 2}}]
        planned = fc_heard.planned_words(p, seq)
        # 0.5x to 1x over the first two seconds consumes 1.5 source seconds.
        self.assertEqual(planned[1]['text'], 'two')
        self.assertAlmostEqual(planned[1]['at'], 2.0)

    def test_a_word_entered_halfway_cannot_play_before_the_film(self):
        p = self.project((.24, 1.2))
        word, = fc_heard.planned_words(p, p['sequences'][0])
        self.assertEqual((word['text'], word['at']), ('one', 0))

    def test_planned_words_know_the_join_they_stand_beside(self):
        project = self.project((0, 1.2), (3.0, 5.8))
        planned = fc_heard.planned_words(project, project["sequences"][0])
        self.assertEqual([w["text"] for w in planned], ["one", "three", "four"])
        self.assertEqual([round(w["at"], 2) for w in planned], [0, 1.2, 2.7])
        self.assertTrue(all(w["beside"] for w in planned))

    def test_check_heard_reports_an_inserted_not_in_the_delivered_file(self):
        import json
        from unittest.mock import patch
        project = self.project((0, 6))
        bundle = self.root / 'review'
        bundle.mkdir()
        (bundle / 'receipt.json').write_text(json.dumps({'project_hash': fc_heard.fingerprint(project), 'sequence': 'main'}))
        (bundle / 'video.mp4').write_bytes((self.root / 'talk.mov').read_bytes())
        said = heard('one two not three four')
        said[2]['start'] = 2.81
        with patch.object(fc_heard, 'transcribe', return_value={'words': said}):
            checked = fc_heard.check_heard(project, self.root, 'review', sys.executable, 'mock', language='auto')
        self.assertEqual(checked['status'], 'read_the_findings')
        issue, = checked['findings']
        self.assertEqual((issue['code'], issue['at_seconds'], issue['heard']), ('meaning_mismatch', 2.81, 'not'))

    def test_readback_rejects_a_swapped_film_before_speech_decoding(self):
        import json
        from unittest.mock import patch
        project = self.project((0, 6))
        bundle = self.root / 'swapped'
        bundle.mkdir()
        movie = bundle / 'video.mp4'
        movie.write_bytes((self.root / 'talk.mov').read_bytes())
        receipt = {'project_hash': fc_heard.fingerprint(project), 'sequence': 'main',
                   'files': {'video.mp4': fc_heard.file_hash(self.root / 'talk.wav')}}
        (bundle / 'receipt.json').write_text(json.dumps(receipt))
        with patch('fc_media.ffmpeg') as decode, patch('fc_heard.file_hash', wraps=fc_heard.file_hash) as redundant:
            with self.assertRaisesRegex(fc_heard.FrameCutError, 'video changed since render'):
                fc_heard.check_heard(project, self.root, bundle.name, sys.executable, movie)
        decode.assert_not_called()
        redundant.assert_not_called()
        receipt['files'].clear()
        (bundle / 'receipt.json').write_text(json.dumps(receipt))
        with self.assertRaisesRegex(fc_heard.FrameCutError, 'No video.mp4'):
            fc_heard.check_heard(project, self.root, bundle.name, sys.executable, movie)


class Compare(unittest.TestCase):
    def test_readback_needs_one_recognition_pass_and_keeps_the_same_words(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from fc_media import recognise
        model = Mock()
        line = [SimpleNamespace(text=" Still ", t0=40, t1=65), SimpleNamespace(text="", t0=65, t1=67)]
        model.transcribe.return_value = line
        segments, words = recognise(model, "audio.wav", "words")
        self.assertEqual((segments, model.transcribe.call_count), (line, 2))
        self.assertEqual(words, [{"text": "Still", "start": .4, "end": .65}])
        model.transcribe.reset_mock()
        self.assertEqual(recognise(model, "audio.wav", "words-only"), ([], words))
        model.transcribe.assert_called_once_with("audio.wav", token_timestamps=True, max_len=1, split_on_word=True)
        model.transcribe.reset_mock()
        self.assertEqual(recognise(model, "audio.wav", "segments"), (line, []))
        model.transcribe.assert_called_once_with("audio.wav")

    def plan(self, text, beside=()):
        return [{"text": t, "at": i, "event": "c1", "cut": i, "beside": "before" if i in beside else None} for i, t in enumerate(text.split())]

    def test_a_word_missing_at_a_join_is_found(self):
        beside, away, total = fc_heard.compare_words(self.plan("we roast by hand every morning", {3}), heard("we roast by every morning"), "en")
        self.assertEqual(([m[0]["text"] for m in beside], away, total), (["hand"], [], 6))

    def test_a_single_qualified_word_or_value_can_reverse_a_line(self):
        for first, second in (("100", "1000"), ("100", "-100"), ("15", "1.5"), ("5", ".5"),
                              ("5%", "5"), ("$5", "€5"), ("can", "cannot"), ("can", "can't"),
                              ("only", "lonely"), ("never", "ever"), ("nie", "nic"), ("prawie", "prawda")):
            language = "pl" if first in ("nie", "prawie") else "en"
            with self.subTest(first=first, second=second):
                beside, _, _ = fc_heard.compare_words(self.plan(first, {0}), heard(second), language)
                self.assertEqual(len(beside), 1)
                issues = []
                fc_heard.compare_words(self.plan(first), heard(second), language, changes=issues)
                self.assertEqual(issues[0]["code"], "meaning_mismatch")
                self.assertEqual((issues[0]["words"], issues[0]["heard"]), ([first], second))

    def test_inserted_negation_is_located_even_away_from_the_join(self):
        said = heard("we did not leave")
        said[2]["start"] = 1.87
        issues = []
        fc_heard.compare_words(self.plan("we did leave"), said, "en", changes=issues)
        self.assertEqual([(m["at_seconds"], m["heard"], m["events"]) for m in issues], [(1.87, "not", ["c1"])])
        issues.clear()
        fc_heard.compare_words(self.plan("we did not leave"), heard("we did leave"), "en", changes=issues)
        self.assertEqual((issues[0]["words"], issues[0]["at_seconds"]), (["not"], 2))

    def test_numbers_and_contractions_tolerate_typography(self):
        issues = []
        beside, away, _ = fc_heard.compare_words(self.plan("“−100,” can't"), heard("-100 can’t."), "en", changes=issues)
        self.assertEqual((beside, away, issues), ([], [], []))

    def test_spelling_that_sounds_the_same_is_the_same_word(self):
        beside, away, _ = fc_heard.compare_words(self.plan("bez burzy, na chmurze", {1, 3}), heard("bez bórzy na hmuże"), "pl")
        self.assertEqual((beside, away), ([], []))

    def test_one_word_heard_as_two_is_not_a_loss(self):
        beside, away, _ = fc_heard.compare_words(self.plan("a notebook here", {1}), heard("a note book here"), "en")
        self.assertEqual((beside, away), ([], []))

    def test_close_substitutions_need_a_listen_without_claiming_a_loss(self):
        issues = []
        beside, away, _ = fc_heard.compare_words(self.plan("Keep the soil wet.", {0}), heard("Deep the soil went."), "en", changes=issues)
        self.assertEqual((beside, away), ([], []))
        self.assertEqual([(i["code"], i["at_seconds"], i["words"], i["heard"]) for i in issues],
                         [("check_wording", 0, ["Keep"], "Deep"), ("check_wording", 3, ["wet."], "went.")])
        issues.clear()
        fc_heard.compare_words(self.plan("Keep"), heard("Deep below"), "en", changes=issues)
        self.assertEqual([i["heard"] for i in issues], ["Deep"])
        issues.clear()
        fc_heard.compare_words(self.plan("a notebook here"), heard("a note book here"), "en", changes=issues)
        fc_heard.compare_words(self.plan("bez burzy, na chmurze"), heard("bez bórzy na hmuże"), "pl", changes=issues)
        self.assertEqual(issues, [])

    def test_a_filler_that_nobody_writes_down_is_not_a_loss(self):
        beside, away, _ = fc_heard.compare_words(self.plan("um we roast", {0}), heard("we roast"), "en")
        self.assertEqual((beside, away), ([], []))


if __name__ == "__main__":
    unittest.main()
