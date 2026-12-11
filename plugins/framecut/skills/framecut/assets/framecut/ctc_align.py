#!/usr/bin/env python3
"""Precise word times by CTC forced alignment of a known text to its audio.

A speech recogniser (Whisper) gives the words and rough times; this module takes the text as fixed and
finds where each word starts and ends in the audio, using a wav2vec2 model fine-tuned with CTC for the
language. The model never changes the words: it only places them.

    python3 ctc_align.py audio.wav words.json --model /path/to/wav2vec2-dir --out aligned.json

words.json: {"segments": [{"start", "end", "words": ["text", ...]}]}, or a list of {"text", "start", "end"}
words (they are grouped into windows of up to --window seconds). Output: the same words with start, end
and score (mean frame probability, 0..1), "aligned": false where a word has no letter the model knows.

Needs numpy, torch and transformers in the Python that runs it, and a local model folder (nothing is
downloaded here). Models with a permissive licence: jonatasgrosman/wav2vec2-large-xlsr-53-polish
(Apache-2.0) for Polish, facebook/wav2vec2-base-960h (Apache-2.0) for English.

Adapted from WhisperX alignment.py (https://github.com/m-bain/whisperX, commit
8d8e43bf3698dd1df4b011c0f1a8dd1d468ae365); the trellis and backtrack follow the PyTorch forced
alignment tutorial that WhisperX cites. WhisperX licence:

    BSD 2-Clause License

    Copyright (c) 2024, Max Bain

    Redistribution and use in source and binary forms, with or without modification, are permitted
    provided that the following conditions are met:

    1. Redistributions of source code must retain the above copyright notice, this list of conditions
       and the following disclaimer.
    2. Redistributions in binary form must reproduce the above copyright notice, this list of
       conditions and the following disclaimer in the documentation and/or other materials provided
       with the distribution.

    THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR
    IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND
    FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR
    CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
    DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
    DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER
    IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT
    OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

Changes from WhisperX: no pyannote, no diarization, no sentence splitting; numpy dynamic programming
(no numba, no torchaudio); local model folders only; windows padded into the gaps between neighbours.
"""
import argparse
import json
import subprocess
import sys
import unicodedata
from pathlib import Path

import numpy as np

SR = 16000


def load_audio(path):
    """Mono 16 kHz float32 samples, decoded by ffmpeg."""
    cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path), '-ac', '1', '-ar', str(SR), '-f', 'f32le', '-']
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def trellis(emission, tokens, blank):
    """Best log score of having emitted tokens[:j] by frame t (rows t = 0..T, columns j = 0..J).

    Staying on a token may emit a blank or the token again (CTC repeats), so a held sound keeps its letter."""
    frames, count = emission.shape[0], len(tokens)
    out = np.full((frames + 1, count + 1), -np.inf, dtype=np.float32)
    out[0, 0] = 0.0
    out[1:, 0] = np.cumsum(emission[:, blank])
    if count:
        out[-count:, 0] = np.inf   # as WhisperX: the last frames cannot stay before the first token
    tok = np.asarray(tokens, dtype=np.int64)
    for t in range(frames):
        stay = out[t, 1:] + np.maximum(emission[t, blank], emission[t, tok])
        change = out[t, :-1] + emission[t, tok]
        out[t + 1, 1:] = np.maximum(stay, change)
    return out


def backtrack(score, emission, tokens, blank):
    """(token index, frame, label, probability) along the best path, or None when no full path exists."""
    j, t = score.shape[1] - 1, score.shape[0] - 1   # from the last frame, so a held last sound keeps its letter
    if not np.isfinite(score[t, j]):
        return None
    path = []
    while t > 0:
        token = tokens[j - 1]
        held = max(emission[t - 1, blank], emission[t - 1, token])
        stayed = score[t - 1, j] + held
        changed = score[t - 1, j - 1] + emission[t - 1, token]
        label = token if changed > stayed or emission[t - 1, token] >= emission[t - 1, blank] else blank
        path.append((j - 1, t - 1, label, float(np.exp(emission[t - 1, label]))))
        if changed > stayed:
            j -= 1
            if j == 0:
                return path[::-1]
        t -= 1
    return None


class Aligner:
    tail = 0.25   # seconds a word may keep after its last letter fires

    def __init__(self, model_dir, threads=None):
        import torch
        from transformers import Wav2Vec2ForCTC, Wav2Vec2Processor
        if threads:
            torch.set_num_threads(int(threads))
        self.torch = torch
        self.processor = Wav2Vec2Processor.from_pretrained(model_dir, local_files_only=True)
        self.model = Wav2Vec2ForCTC.from_pretrained(model_dir, local_files_only=True).eval()
        vocab = self.processor.tokenizer.get_vocab()
        self.vocab = {k.lower(): v for k, v in vocab.items()}
        self.blank = self.processor.tokenizer.pad_token_id
        self.delimiter = self.vocab.get('|')
        self.upper = any(k.isupper() for k in vocab if len(k) == 1)

    def chars(self, word):
        word = unicodedata.normalize('NFC', word.lower().replace('’', "'"))
        return [self.vocab[c] for c in word if c in self.vocab and c != '|']

    def emission(self, samples):
        values = self.processor(samples, sampling_rate=SR, return_tensors='pt').input_values
        with self.torch.inference_mode():
            logits = self.model(values).logits[0]
        return self.torch.log_softmax(logits.float(), dim=-1).numpy()

    def align_window(self, samples, offset, words):
        """Place words (strings) inside samples that start at offset seconds; returns one dict per word."""
        result = [{'text': w, 'start': None, 'end': None, 'score': None, 'aligned': False} for w in words]
        tokens, owner = [], []
        for i, word in enumerate(words):
            ids = self.chars(word)
            if not ids:
                continue
            if tokens and self.delimiter is not None:
                tokens.append(self.delimiter)
                owner.append(-1)
            tokens += ids
            owner += [i] * len(ids)
        if not tokens or len(samples) < SR // 10:
            return result
        emission = self.emission(samples)
        if emission.shape[0] < len(tokens):
            return result
        path = backtrack(trellis(emission, tokens, self.blank), emission, tokens, self.blank)
        if path is None:
            return result
        step = len(samples) / SR / emission.shape[0]
        frames = {}
        for index, frame, label, prob in path:
            word = owner[index]
            if word < 0 or label == self.blank:
                continue   # a word spans the frames that emit its own letters
            entry = frames.setdefault(word, [frame, frame, []])
            entry[0], entry[1] = min(entry[0], frame), max(entry[1], frame)
            entry[2].append(prob)
        # CTC fires a letter near the start of its sound, so the last letter's frame ends a word too early:
        # the word keeps half of the silence before the next word, at most `tail` seconds.
        order = sorted(frames)
        last_frame = emission.shape[0]
        for k, word in enumerate(order):
            first, last, probs = frames[word]
            following = frames[order[k + 1]][0] if k + 1 < len(order) else last_frame
            end = last + 1 + min((following - last - 1) / 2, self.tail / step)
            result[word].update(start=round(offset + first * step, 3), end=round(offset + end * step, 3),
                                score=round(float(np.mean(probs)), 3), aligned=True)
        return result


def windows_from_words(words, window, pad):
    """Group rough-timed words into windows of up to `window` seconds, split at the longest pauses."""
    groups, current = [], []
    for w in words:
        if current and (w['end'] - current[0]['start'] > window):
            groups.append(current)
            current = []
        current.append(w)
    if current:
        groups.append(current)
    return [{'start': g[0]['start'], 'end': g[-1]['end'], 'words': g} for g in groups]


def align(aligner, audio, segments, pad=0.4, min_score=0.3):
    """Align each segment inside its rough span, padded into the gaps between neighbouring segments.

    Words are strings or {"text", "start", "end"} dicts. A word whose score is under min_score, or every word
    of a window whose median score is under it (the model did not hear the text, as on a loud mix), keeps
    its rough time and gets "aligned": false, so a bad alignment never replaces a usable recogniser time.
    """
    total = len(audio) / SR
    out = []
    for i, seg in enumerate(segments):
        lo = max(0.0, seg['start'] - pad, segments[i - 1]['end'] if i else 0.0)
        hi = min(total, seg['end'] + pad, segments[i + 1]['start'] if i + 1 < len(segments) else total)
        if hi - lo < 0.1:
            lo, hi = max(0.0, seg['start'] - pad), min(total, seg['end'] + pad)
        rough = [w if isinstance(w, dict) else {'text': w} for w in seg['words']]
        words = aligner.align_window(audio[int(lo * SR):int(hi * SR)], lo, [w['text'] for w in rough])
        scores = [w['score'] for w in words if w['score'] is not None]
        heard = bool(scores) and float(np.median(scores)) >= min_score
        for w, r in zip(words, rough):
            if not heard or (w['score'] or 0) < min_score:
                w.update(start=r.get('start'), end=r.get('end'), aligned=False)
        out.append({'start': seg['start'], 'end': seg['end'], 'heard': heard, 'words': words})
    ordered(w for s in out for w in s['words'])
    return out


def ordered(words, shortest=0.02):
    """Keep timed words in order and apart: a mix of aligned and kept rough times can overlap."""
    previous = 0.0
    for w in words:
        if w.get('start') is None or w.get('end') is None:
            continue
        if w['start'] < previous:
            w['start'] = round(previous, 3)
        if w['end'] < w['start'] + shortest:
            w['end'] = round(w['start'] + shortest, 3)
        previous = w['end']


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('audio')
    p.add_argument('words', help='JSON: {"segments": [...]} or a list of {"text", "start", "end"}')
    p.add_argument('--model', required=True, help='local wav2vec2 CTC model folder')
    p.add_argument('--out', help='write JSON here (default: stdout)')
    p.add_argument('--window', type=float, default=20.0, help='max seconds per window for a plain word list')
    p.add_argument('--pad', type=float, default=0.4, help='seconds searched around each window')
    p.add_argument('--min-score', type=float, default=0.3, help='below this a word keeps its rough time')
    p.add_argument('--threads', type=int)
    a = p.parse_args()
    data = json.loads(Path(a.words).read_text(encoding='utf-8'))
    segments = data['segments'] if isinstance(data, dict) else windows_from_words(data, a.window, a.pad)
    result = align(Aligner(a.model, a.threads), load_audio(a.audio), segments, a.pad, a.min_score)
    words = [w for s in result for w in s['words']]
    report = {'engine': 'ctc-align', 'model': Path(a.model).name, 'segments': result,
              'aligned': sum(w['aligned'] for w in words), 'words': len(words)}
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text + '\n', encoding='utf-8')
    else:
        print(text)
    print(f"aligned {report['aligned']} of {report['words']} words", file=sys.stderr)


if __name__ == '__main__':
    main()
