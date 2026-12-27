"""A clean voice for a recording: less room, an even level, no boom and no sharp s, laid under every cut of that recording.

The recording is never changed. The clean voice is a sound file beside it on the same clock; the project names it (`set_voice`)
and the mix plays it wherever the recording's own sound would play. Taking it off again is one operation."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from fc_core import FrameCutError, confined, file_hash, require

RATE, LONGEST = 48000, 3 * 3600
MODEL = Path(__file__).resolve().parents[1] / 'voice' / 'dpdfnet2_48khz_hr.onnx'
PLAN = 'Cleaning a voice needs onnxruntime and numpy (about 25 MB): after the user agrees, `pip install onnxruntime==1.29.0 numpy` in a virtual environment and pass its Python with --python'
SAY = {
    'no_speech': 'No voice stands out in this recording, so nothing was changed',
    'much_taken': 'More than 3 dB of the loud passages went with the noise: there may be music, singing or a crowd in the recording. Compare the sample, and use a lower --strength or leave this recording as it is',
    'loud_room': 'Something nearly as loud as the voice fills the pauses (music, traffic, people), and it goes too. If it belongs to the scene, use a lower --strength',
    'clipped': 'The recording itself is clipped in places; that crackle cannot be cleaned away',
    'one_side': 'The voice is on one side only (or much clearer there): that side was taken for both',
    'against': 'The two sides cancel each other out when added: only the left one was taken',
    'two_sides': 'Different voices on the left and on the right: both were kept, in the middle',
    'backing': 'Check the sample before applying. Everything on the matched track can disappear, including a speaker if you supplied the wrong recording',
    'center': 'Only for a voice identical on both sides. A speaker louder on one side can disappear with the music. Compare the sample with both channels',
}


def sound_of(root, asset):
    """What the mix plays for a recording: (file, stream, filters that bring it to the recording's clock)."""
    voice = asset.get('voice')
    if not voice:
        return confined(root, asset['path'], True), asset['probe'].get('audio_index'), []
    stream = next(s for s in asset['probe']['streams'] if s['index'] == asset['probe']['audio_index'])
    late = str(stream.get('start_time') or 0)
    return confined(root, voice['path'], True), 0, [f'asetpts=PTS+({float(late):.6f})/TB'] if float(late) else []


def side(raw):
    """Which channel carries the voice of an interleaved stereo file: mix, left or right, and why."""
    from array import array
    import math
    size = raw.stat().st_size // 8
    step, want = RATE // 100, 3000
    left, right, both = [], [], []
    with raw.open('rb') as file:
        for n in range(want):
            file.seek(int(n * max(0, size - step) / want) * 8)
            v = array('f')
            v.frombytes(file.read(step * 8))
            l, r = v[::2], v[1::2]
            left.append(sum(x * x for x in l) / step)
            right.append(sum(x * x for x in r) / step)
            both.append(sum(x * y for x, y in zip(l, r)) / step)
    if sum(both) < -.5 * math.sqrt(sum(left) * sum(right)) and sum(both):
        return 'left', 'against'
    loud = lambda p: 10 * math.log10(sorted(p)[int(len(p) * .95)] + 1e-12)
    rise = lambda p: loud(p) - 10 * math.log10(sorted(p)[int(len(p) * .1)] + 1e-12)
    high = max(max(left), max(right)) * 1e-3
    talk = [(a, b) for a, b in zip(left, right) if max(a, b) > high]
    ahead = [sum(a > 4 * b for a, b in talk) / max(1, len(talk)), sum(b > 4 * a for a, b in talk) / max(1, len(talk))]
    if min(ahead) > .1:
        return 'mix', 'two_sides'
    for name, one, other in (('left', left, right), ('right', right, left)):
        if loud(one) - loud(other) > 6 or loud(one) - loud(other) > -3 and rise(one) - rise(other) > 6:
            return name, 'one_side'
    return 'mix', None


def clean_voice(project, asset_id, root, target, sample=None, strength=18.0, level=6.0, tone=True, channel='auto', python=None, timeout=7200,
                backing=None, backing_at=0):
    from fc_media import ffmpeg, run
    require(asset_id in project['assets'], f'Unknown asset: {asset_id}')
    asset = project['assets'][asset_id]
    require(asset['kind'] in ('video', 'audio') and asset['probe'].get('has_audio'), f'{asset_id} has no sound')
    require(0 <= strength <= 40, '--strength is 0 (keep the room) to 40 decibels')
    require(0 <= level <= 12, '--level is 0 (leave the levels) to 12 decibels')
    require(channel in ('auto', 'mix', 'left', 'right', 'center'), '--channel is auto, mix, left, right or center')
    require(not backing_at or backing, '--backing-at needs --backing')
    require(-LONGEST <= backing_at <= LONGEST, '--backing-at must be within three hours')
    require(float(asset['probe']['duration']) <= LONGEST, 'Longer than three hours: cut the recording first', 'resource_limit')
    source = confined(root, asset['path'], True)
    require(file_hash(source) == asset['sha256'], 'Source changed', 'stale_source')
    require(target.suffix.lower() == '.wav' and not target.exists(), '--voice needs a new .wav path')
    require(sample is None or sample.suffix.lower() == '.wav' and not sample.exists(), '--sample needs a new .wav path')
    require(not strength or MODEL.is_file(), 'The voice model is missing from this copy of FrameCut', 'missing_capability')
    index = asset['probe']['audio_index']
    stream = next(s for s in asset['probe']['streams'] if s['index'] == index)
    center = channel == 'center'
    require(not center or stream.get('channels') == 2, '--channel center needs a stereo recording')
    require(not center or backing is None, 'Use --channel center or --backing separately')
    notes = []
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='framecut-voice-', dir=target.parent) as temp:
        temp = Path(temp)
        stereo = int(stream.get('channels') or 1) > 1
        raw, plain, clean, told, read = (temp / n for n in ('raw.f32', 'plain.f32', 'clean.f32', 'told.json', 'read.json'))
        ffmpeg(['-protocol_whitelist', 'file,pipe', '-i', str(source), '-map', f'0:{index}', '-vn', '-af',
                f"asetpts=PTS-STARTPTS,aresample={RATE}:async=1:first_pts=0,aformat=sample_fmts=flt:channel_layouts={'stereo' if stereo else 'mono'}", '-f', 'f32le', str(raw)], timeout)
        require(raw.stat().st_size, f'{asset_id}: no sound could be read')
        track = temp / 'backing.f32'
        if stereo:
            if channel == 'auto':
                channel, why = side(raw)
                notes += [why] if why else []
            take = {'mix': '0.5*c0+0.5*c1', 'left': 'c0', 'right': 'c1'}['mix' if center else channel]
            # If dialogue is identical on both sides, the difference contains only the off-centre backing.
            side_track = ['-map', '0:0', '-af', 'pan=mono|c0=0.5*c0-0.5*c1', '-f', 'f32le', str(track)] if center else []
            ffmpeg(['-f', 'f32le', '-ar', str(RATE), '-ac', '2', '-i', str(raw), '-af', f'pan=mono|c0={take}', '-f', 'f32le', str(plain), *side_track], timeout)
            raw.unlink()
        else:
            channel, plain = 'mix', raw
        settings = {'strength': strength, 'level': level, 'tone': tone, 'workers': max(1, min(4, os.cpu_count() or 1))}
        if backing is not None:
            bed = project['assets'].get(backing)
            require(bed and bed['probe'].get('has_audio'), f'Need a backing asset with sound: {backing}')
            require(bed['sha256'] != asset['sha256'], 'The backing must be a separate music recording without the interview')
            require(float(bed['probe']['duration']) <= LONGEST, 'Backing exceeds three hours', 'resource_limit')
            path = confined(root, bed['path'], True)
            require(file_hash(path) == bed['sha256'], 'Backing changed', 'stale_source')
            channels = next(s.get('channels') for s in bed['probe']['streams'] if s['index'] == bed['probe']['audio_index'])
            mono = 'pan=mono|c0=0.5*c0+0.5*c1' if channels == 2 else 'aformat=channel_layouts=mono'
            ffmpeg(['-protocol_whitelist', 'file,pipe', '-i', str(path), '-map', f"0:{bed['probe']['audio_index']}", '-vn', '-af',
                    f'asetpts=PTS-STARTPTS,aresample={RATE}:async=1:first_pts=0,aformat=sample_fmts=flt,{mono}', '-f', 'f32le', str(track)], timeout)
            require(track.stat().st_size, f'{backing}: no sound could be read')
        if center or backing is not None:
            settings.update(backing=str(track), backing_at=round(backing_at * RATE), center=center)
        told.write_text(json.dumps(settings))
        try:
            run([str(Path(python or sys.executable).absolute()), str(Path(__file__).resolve().with_name('voice_clean.py')), str(plain), str(clean), str(told), str(read)], timeout)
        except FrameCutError as error:
            if 'No module named' in str(error):
                raise FrameCutError('missing_capability', PLAN) from error
            raise
        facts = json.loads(read.read_text())
        if center:
            require('backing' in facts, 'No steady music louder on one side. Try --channel auto or use the separate song with --backing', 'backing_mismatch')
            facts['center'] = facts.pop('backing')
            notes.append('center')
        if 'backing_error' in facts:
            raise FrameCutError('backing_mismatch', facts['backing_error'])
        if backing is not None:
            facts['backing'].update(asset=backing, source_hash=bed['sha256'])
            notes.append('backing')
        notes += facts.pop('notes')
        at, sound = facts.pop('listen_at', 0), ['-f', 'f32le', '-ar', str(RATE), '-ac', '1']
        useful = 'no_speech' not in notes
        if useful:
            done = temp / 'done.wav'
            ffmpeg([*sound, '-i', str(clean), '-c:a', 'pcm_s24le', str(done)], timeout)
            if sample:
                # The same words before and after, brought to one loudness: the louder of two sounds always seems the better one.
                start = max(0.0, min(at - .5, facts['seconds'] - 10))
                lift = facts['after']['voice_db'] - facts['before']['voice_db']
                sample.parent.mkdir(parents=True, exist_ok=True)
                part = f'atrim=start={start:.3f}:duration=10,asetpts=PTS-STARTPTS'
                ffmpeg([*sound, '-i', str(plain), *sound, '-i', str(clean), '-filter_complex',
                        f'[0]{part},volume={lift:.2f}dB,apad=pad_dur=1[a];[1]{part}[b];[a][b]concat=n=2:v=0:a=1,alimiter=limit=0.9:level=0', '-c:a', 'pcm_s16le', str(sample)], timeout)
                facts['sample'] = {'from': round(start, 2), 'order': 'ten seconds before, one of silence, the same ten after'}
            os.replace(done, target)
    base = Path(root).resolve()
    value = {'path': target.resolve().relative_to(base).as_posix(), 'sha256': file_hash(target)} if useful else None
    return {'schema': 'framecut-voice/1', 'asset': asset_id, 'source_hash': asset['sha256'], 'channel': channel, 'strength': strength, 'level': level, **facts,
            'voice': value, 'warnings': [{'code': n, 'message': SAY[n]} for n in notes], 'operations': [{'op': 'set_voice', 'id': asset_id, 'value': value}] if useful else []}
