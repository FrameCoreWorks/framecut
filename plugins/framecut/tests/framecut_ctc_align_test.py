"""Precise word boundaries: CTC forced alignment (ctc_align.py, adapted from WhisperX, BSD-2-Clause) and the align-words command.

The model itself (torch, transformers, a wav2vec2 folder) is not available in CI; these tests drive the alignment with a crafted
emission matrix and check the command's refusals. The full path was run by hand on 2026-12-11 (see the 0.1.25 changelog entry)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

PACKAGE = Path(__file__).resolve().parents[1]
RUNTIME = PACKAGE / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
import ctc_align
import fc_media
from fc_core import FrameCutError
from fc_media import align_words

VOCAB = {'<pad>': 0, '|': 1, 'a': 2, 'l': 3, 'o': 4, 'm': 5}


class FakeAligner(ctc_align.Aligner):
    """The real alignment code with a scripted model: frame k emits label plan[k]."""

    def __init__(self, plan, confidence=0.98):
        self.vocab, self.blank, self.delimiter = VOCAB, 0, 1
        self.plan, self.confidence = plan, confidence

    def emission(self, samples):
        frames = np.full((len(self.plan), len(VOCAB)), np.log((1 - self.confidence) / (len(VOCAB) - 1)), dtype=np.float32)
        for k, label in enumerate(self.plan):
            frames[k, VOCAB[label]] = np.log(self.confidence)
        return frames


def plan_for(layout, frames):
    """layout: [(label, first frame, last frame)] -> one label per frame, blank elsewhere."""
    plan = ['<pad>'] * frames
    for label, first, last in layout:
        for k in range(first, last + 1):
            plan[k] = label
    return plan


class Dynamic(unittest.TestCase):
    def test_path_follows_the_emitted_letters(self):
        plan = plan_for([('a', 3, 4), ('l', 8, 8), ('a', 12, 13)], 20)
        aligner = FakeAligner(plan)
        tokens = [VOCAB['a'], VOCAB['l'], VOCAB['a']]
        emission = aligner.emission(None)
        path = ctc_align.backtrack(ctc_align.trellis(emission, tokens, 0), emission, tokens, 0)
        first, last = {}, {}
        for token, frame, label, _ in path:
            if label == tokens[token]:
                first.setdefault(token, frame)
                last[token] = frame
        self.assertEqual(first, {0: 3, 1: 8, 2: 12})
        self.assertEqual(last, {0: 4, 1: 8, 2: 13})   # a held sound keeps its letter (CTC repeat)

    def test_no_path_when_text_is_longer_than_audio(self):
        aligner = FakeAligner(plan_for([('a', 0, 0)], 2))
        self.assertEqual(aligner.align_window(np.zeros(16000, np.float32), 0.0, ['alamola'])[0]['aligned'], False)


class Window(unittest.TestCase):
    def test_words_get_boundaries_from_their_letters(self):
        # 50 frames over 1 s: 20 ms each. "ala" at frames 5-14, "ma" at frames 30-39.
        plan = plan_for([('a', 5, 6), ('l', 7, 9), ('a', 10, 14), ('|', 20, 20), ('m', 30, 32), ('a', 33, 39)], 50)
        words = FakeAligner(plan).align_window(np.zeros(16000, np.float32), 2.0, ['Ala', 'ma'])
        self.assertTrue(all(w['aligned'] for w in words))
        # A word ends after its last letter plus half the silence before the next word, at most 0.25 s.
        self.assertAlmostEqual(words[0]['start'], 2.10, places=2)
        self.assertAlmostEqual(words[0]['end'], 2.45, places=2)
        self.assertAlmostEqual(words[1]['start'], 2.60, places=2)
        self.assertAlmostEqual(words[1]['end'], 2.90, places=2)
        self.assertGreater(words[0]['score'], 0.5)

    def test_word_without_known_letters_is_left_to_its_rough_time(self):
        plan = plan_for([('m', 10, 12), ('a', 13, 20)], 50)
        words = FakeAligner(plan).align_window(np.zeros(16000, np.float32), 0.0, ['ma', '42'])
        self.assertTrue(words[0]['aligned'])
        self.assertFalse(words[1]['aligned'])

    def test_unheard_window_keeps_recogniser_times(self):
        # The model hears only blanks (a loud mix): the best path exists but every word scores low.
        aligner = FakeAligner(['<pad>'] * 50, confidence=0.98)
        rough = [{'text': 'ala', 'start': 1.0, 'end': 1.3}, {'text': 'ma', 'start': 1.4, 'end': 1.6}]
        audio = np.zeros(16000 * 3, np.float32)
        out = ctc_align.align(aligner, audio, [{'start': 1.0, 'end': 1.6, 'words': rough}])
        self.assertFalse(out[0]['heard'])
        self.assertEqual([(w['start'], w['end'], w['aligned']) for w in out[0]['words']], [(1.0, 1.3, False), (1.4, 1.6, False)])

    def test_mixed_times_stay_ordered(self):
        words = [{'start': 1.0, 'end': 1.5}, {'start': 1.2, 'end': 1.25}, {'start': None, 'end': None}, {'start': 1.6, 'end': 1.9}]
        ctc_align.ordered(words)
        self.assertEqual([(w['start'], w['end']) for w in words], [(1.0, 1.5), (1.5, 1.52), (None, None), (1.6, 1.9)])

    def test_windows_split_a_long_word_list(self):
        words = [{'text': f'w{i}', 'start': i * 1.0, 'end': i * 1.0 + 0.5} for i in range(30)]
        windows = ctc_align.windows_from_words(words, 10.0, 0.4)
        self.assertEqual(sum(len(w['words']) for w in windows), 30)
        self.assertTrue(all(w['end'] - w['start'] <= 10.0 for w in windows))


class Command(unittest.TestCase):
    def test_refuses_without_word_times(self):
        with self.assertRaises(FrameCutError) as caught:
            align_words('.', {}, {'words': [{'text': 'a', 'start': None, 'end': None}]}, sys.executable, '.')
        self.assertIn('needs word times', str(caught.exception))

    def test_refuses_a_missing_model_folder_and_never_downloads(self):
        analysis = {'words': [{'id': 'w1', 'text': 'ala', 'start': 0.1, 'end': 0.4}]}
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaises(FrameCutError) as caught:
                align_words('.', {}, analysis, sys.executable, empty)
        self.assertEqual(caught.exception.code, 'model_unavailable')

    def test_a_kept_word_takes_the_place_the_aligner_left_for_it(self):
        """An aligned word may move over a neighbour that was not heard; the words must stay in order."""
        def fake_run(command, timeout):
            Path(command[command.index('--out') + 1]).write_text(json.dumps({'segments': [{'words': [
                {'text': 'have', 'start': 1.0, 'end': 1.6, 'score': 0.9, 'aligned': True},
                {'text': 'he', 'start': 1.6, 'end': 1.62, 'score': 0.1, 'aligned': False}]}]}), encoding='utf-8')
        analysis = {'words': [{'id': 'w1', 'text': 'have', 'start': 1.0, 'end': 1.2}, {'id': 'w2', 'text': 'he', 'start': 1.2, 'end': 1.4}]}
        with tempfile.TemporaryDirectory() as folder:
            for name in ('config.json', 'model.safetensors', 'a.wav'):
                (Path(folder) / name).write_text('{}', encoding='utf-8')
            asset = {'path': 'a.wav', 'sha256': fc_media.file_hash(Path(folder) / 'a.wav'), 'probe': {'audio_index': 0}}
            with mock.patch.object(fc_media, 'ffmpeg'), mock.patch.object(fc_media, 'run', fake_run):
                result = align_words(folder, asset, analysis, sys.executable, folder)
        self.assertEqual([(w['start'], w['end']) for w in result['words']], [(1.0, 1.6), (1.6, 1.62)])
        self.assertEqual(result['report']['kept_recogniser_times'], ['w2'])

    def test_alignment_follows_the_same_selected_voice_as_transcription(self):
        def fake_run(command, timeout):
            Path(command[command.index('--out') + 1]).write_text(json.dumps({
                'segments': [{'words': [{'start': .7, 'end': .9, 'score': .9, 'aligned': True}]}]}))

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('config.json', 'model.safetensors', 'a.mov', 'clean.wav'):
                (root / name).write_text(name)
            voice = {'path': 'clean.wav', 'sha256': fc_media.file_hash(root / 'clean.wav')}
            asset = {'path': 'a.mov', 'sha256': fc_media.file_hash(root / 'a.mov'), 'voice': voice,
                     'probe': {'duration': 3, 'time_base': '1/25', 'start_pts': 0, 'audio_index': 2,
                               'streams': [{'index': 2, 'start_time': '.6'}]}}
            analysis = {'words': [{'id': 'w1', 'text': 'here', 'start': .7, 'end': .8}]}
            with mock.patch.object(fc_media, 'ffmpeg') as decode, mock.patch.object(fc_media, 'run', fake_run):
                result = align_words(folder, asset, analysis, sys.executable, folder)
            command = decode.call_args.args[0]
            self.assertEqual(Path(command[command.index('-i') + 1]), (root / 'clean.wav').resolve())
            self.assertEqual(command[command.index('-map') + 1], '0:0')
            self.assertIn('asetpts=PTS+(0.600000)/TB', command[command.index('-af') + 1])
            self.assertEqual(result['report']['voice_hash'], voice['sha256'])


if __name__ == '__main__':
    unittest.main()
