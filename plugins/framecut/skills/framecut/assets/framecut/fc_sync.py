"""Several recordings of one moment: found on one clock by their sound, then cut between by name.

`sync` compares what every microphone heard, so no clap and no timecode is needed; it answers with how well the pieces agree and
refuses recordings that do not belong together. `plan_cameras` changes the picture of named clips and leaves the words alone."""
from __future__ import annotations

import array
import cmath
import copy
import math
import tempfile
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from statistics import median

from fc_core import confined, event_start, ratio, require, round_boundary, source_clock, span_seconds

RATE = 8000                     # speech is recognised by what lies under 4 kHz, on every microphone
WINDOW = 4.0                    # seconds of sound compared at each point
POINTS = 7
REACH = .25                     # how far a point may lie from the first estimate: the clocks of two devices drift
CLEAR = 1.6                     # a point counts when its best match stands this far above the next one
AGREE = .004                    # points within 4 ms of one straight line are the same meeting
LONGEST = 3 * 3600


def spectrum(values, back=False):
    """The discrete Fourier transform of a list whose length is a power of two."""
    n, out = len(values), [complex(v) for v in values]
    sign, size, half = (1 if back else -1), n, n // 2
    # Stockham's order: no bit reversal, whole slices at a time.
    stride = 1
    while size > 1:
        half = size // 2
        turned = [cmath.exp(sign * 2j * math.pi * k / size) for k in range(half)]
        new = [0j] * n
        for k, w in enumerate(turned):
            a, b = out[k * stride:(k + 1) * stride], out[(k + half) * stride:(k + half + 1) * stride]
            new[2 * k * stride:(2 * k + 1) * stride] = [x + y for x, y in zip(a, b)]
            new[(2 * k + 1) * stride:(2 * k + 2) * stride] = [(x - y) * w for x, y in zip(a, b)]
        out, size, stride = new, half, stride * 2
    return out


def alike(one, two, even=False):
    """How well `two` moved by each lag fits `one`: a list indexed by lag, negative lags at the end."""
    n = 1 << (len(one) + len(two)).bit_length()
    a, b = (spectrum([*v, *([0.0] * (n - len(v)))]) for v in (one, two))
    both = [y * x.conjugate() for x, y in zip(a, b)]
    if even:                    # every pitch counts the same, so the room and the microphone matter less
        floor = 1e-3 * sum(map(abs, both)) / n + 1e-20
        both = [v / (abs(v) + floor) for v in both]
    return [v.real for v in spectrum(both, True)]


def _sound(root, asset, chain, start=None, length=None, timeout=600):
    """Samples on the clock of the edit: second 0 is the first picture (or the first sample of a sound file)."""
    from fc_media import ffmpeg
    stream = next(s for s in asset['probe']['streams'] if s['index'] == asset['probe']['audio_index'])
    late = float(Fraction(str(stream.get('start_time') or 0)) - source_clock(asset)[1])
    cut = []
    if start is not None:
        cut = [f'atrim=start={max(0.0, start - late):.6f}:duration={length:.6f}', 'asetpts=PTS-STARTPTS']
        late = max(start, late)
    with tempfile.TemporaryDirectory(prefix='framecut-sync-') as temp:
        raw = Path(temp) / 'sound.f32'
        ffmpeg(['-t', str(LONGEST), '-protocol_whitelist', 'file,pipe', '-i', str(confined(root, asset['path'], True)), '-map', f"0:{asset['probe']['audio_index']}", '-vn',
                '-af', ','.join(['asetpts=PTS-STARTPTS', *cut, 'aformat=sample_fmts=fltp:channel_layouts=mono', *chain]), '-f', 'f32le', str(raw)], timeout)
        values = array.array('f')
        values.frombytes(raw.read_bytes())
    return values, late


def _onsets(root, asset, rate, timeout):
    """Where the voice rises, `rate` values a second."""
    values, late = _sound(root, asset, ['aresample=8000', 'highpass=f=250', 'lowpass=f=3000', 'aeval=val(0)*val(0)', f'aresample={rate}'], timeout=timeout)
    floor = max(1e-9, .003 * sum(max(0.0, v) for v in values) / max(1, len(values)))
    level = [math.log(floor + max(0.0, v)) for v in values]
    rise = [0.0, *(max(0.0, b - a) for a, b in zip(level, level[1:]))]
    mean = sum(rise) / max(1, len(rise))
    return [v - mean for v in rise], late


def _peak(fit, reach, rate, apart):
    """(lag in values, best against the best that lies further than `apart` values away), with a parabola between values."""
    lags = range(-reach, reach + 1)
    best = max(lags, key=lambda k: fit[k])
    other = max((fit[k] for k in lags if abs(k - best) > apart), default=0.0)
    a, b, c = fit[best - 1], fit[best], fit[best + 1]
    bend = a - 2 * b + c
    return (best + (.5 * (a - c) / bend if bend < 0 else 0)) / rate, b / max(1e-12, other)


def _pair(root, reference, other, a, first, rate, timeout):
    """One recording against the reference: other's time = reference's time * (1 + drift) + offset."""
    b, second = _onsets(root, other, rate, timeout)
    if len(a) < rate or len(b) < rate:
        return {'found': False, 'why': 'Less than a second of sound.'}
    fit = alike(a, b)
    reach = max(len(a), len(b))
    lags = sorted((k for k in range(-len(a) + rate, len(b) - rate)), key=lambda k: -fit[k])
    rough = [lags[0]]                                                       # the few best places, each tried at full detail
    for k in lags[:4000]:
        if all(abs(k - r) > rate // 4 for r in rough):
            rough.append(k)
        if len(rough) == 3:
            break
    answer = {'found': False, 'why': 'The sound of the two recordings does not match anywhere.'}
    for lag in rough:
        guess = lag / rate + second - first
        start, end = max(first, second - guess), min(first + len(a) / rate, second + len(b) / rate - guess)
        if end - start < 2:
            continue
        window = min(WINDOW, (end - start) / 2)
        part, points = (end - start - window) / POINTS, []
        for i in range(POINTS):
            places = [start + part * i + part * j / 4 for j in range(4)]
            busy = lambda t: sum(max(0.0, v) for v in a[max(0, round((t - first) * rate)):max(0, round((t - first + window) * rate))])
            points.append(max(places, key=busy))

        def compare(at):
            x, x_at = _sound(root, reference, [f'aresample={RATE}', 'highpass=f=120'], at, window, timeout)
            y, y_at = _sound(root, other, [f'aresample={RATE}', 'highpass=f=120'], at + guess, window, timeout)
            if len(x) < RATE or len(y) < RATE:
                return None
            moved, clear = _peak(alike(x, y, True), round(REACH * RATE), RATE, round(.002 * RATE))
            return at + window / 2, moved + y_at - x_at, clear
        with ThreadPoolExecutor(3) as pool:
            measured = [m for m in pool.map(compare, points) if m]
        sure = [m for m in measured if m[2] >= CLEAR]
        if len(sure) < 3:
            continue
        slopes = [(q[1] - p[1]) / (q[0] - p[0]) for n, p in enumerate(sure) for q in sure[n + 1:] if q[0] - p[0] > 1]
        drift = median(slopes) if slopes and end - start > 30 else 0.0
        offset = median(m[1] - drift * m[0] for m in sure)
        on_line = [m for m in sure if abs(m[1] - drift * m[0] - offset) <= AGREE]
        if len(on_line) >= 3 and len(on_line) >= .6 * len(sure) and abs(drift) < .002:
            return {'found': True, 'offset': round(offset, 4), 'drift': round(drift, 8), 'drift_ms_per_minute': round(60000 * drift, 2), 'shared': [round(start, 2), round(end, 2)],
                    'agreement': f'{len(on_line)} of {len(measured)} points', 'spread_ms': round(1000 * max(abs(m[1] - drift * m[0] - offset) for m in on_line), 1)}
    return answer


def sync(project, reference, others, root, timeout=600):
    names = [reference, *others]
    require(others and len(set(names)) == len(names), 'Name the reference and at least one other recording, each once')
    for name in names:
        asset = project['assets'].get(name)
        require(asset is not None and asset['probe'].get('has_audio'), f'{name}: sync needs a recording with sound')
    longest = max(float(project['assets'][n]['probe']['duration']) for n in names)
    require(longest <= LONGEST, 'Longer than three hours: sync the parts')
    rate = 100 if longest < 900 else 50
    values, first = _onsets(root, project['assets'][reference], rate, timeout)
    found = {n: _pair(root, project['assets'][reference], project['assets'][n], values, first, rate, timeout) for n in others}
    return {'schema': 'framecut-sync/1', 'reference': reference, 'recordings': found, 'sources': {n: project['assets'][n]['sha256'] for n in names},
            'reading': "A moment at second t of the reference is at t * (1 + drift) + offset of the other recording. `shared` is the stretch both recorded, in seconds of the reference. "
                       'Sound reaches a distant microphone late, about 3 ms a metre: check lips against the chosen sound once.'}


def there(entry, seconds):
    return Fraction(str(seconds)) * (1 + Fraction(str(entry['drift']))) + Fraction(str(entry['offset']))


def by_speaker(project, sequence_id, synced, root, python=None, timeout=600):
    """({clip: camera}, report): for every clip the synced camera that shows the one who talks; where that is not clear the clip stays."""
    from fc_expression import lips, speaker
    seq = next((s for s in project['sequences'] if s['id'] == sequence_id), None)
    require(seq is not None, 'Unknown sequence')
    require(synced.get('schema') == 'framecut-sync/1', '--sync needs the result of sync-recordings')
    assets, fps = project['assets'], ratio(seq['fps'])
    table = {synced['reference']: {'found': True, 'offset': 0, 'drift': 0}, **{n: r for n, r in synced['recordings'].items() if r['found']}}
    for name in table:
        require(name in assets and assets[name]['sha256'] == synced['sources'][name], f'{name} changed since it was synced', 'stale_source')
    cameras, show, report = [n for n in table if assets[n]['kind'] == 'video'], {}, []
    for clip in sorted(seq['clips'], key=lambda c: c['start']):
        if clip['asset'] not in table or clip.get('freeze') or clip.get('speed_curve') or ratio(clip.get('speed', {'num': 1, 'den': 1})) != 1:
            continue
        seconds, length = span_seconds(assets[clip['asset']], clip, fps)
        known, moves = table[clip['asset']], {}
        common = (seconds - Fraction(str(known['offset']))) / (1 + Fraction(str(known['drift'])))
        for name in cameras:
            at = float(there(table[name], common))
            if at < 0 or at + float(length) > float(assets[name]['probe']['duration']) + 1 / float(fps):
                continue
            seen = [p['moves'] for p in lips(root, assets[name], at, float(length), python, timeout) if p['moves'] is not None]
            moves[name] = max(seen, default=None)
        order = list(moves)
        one = speaker([moves[n] for n in order]) if len(order) > 1 else None
        talks = order[one] if one is not None else None
        if talks and talks != clip['asset']:
            show[clip['id']] = talks
        report.append({'clip': clip['id'], 'talks': talks, 'lips_move': {n: round(m, 4) if m is not None else None for n, m in moves.items()}})
    return show, report


def plan_cameras(project, sequence_id, synced, show, sound=None):
    """Other pictures for named clips; what is heard comes from one recording throughout, so a cut between cameras cannot be heard."""
    seq = next((s for s in project['sequences'] if s['id'] == sequence_id), None)
    require(seq is not None, 'Unknown sequence')
    require(synced.get('schema') == 'framecut-sync/1', '--sync needs the result of sync-recordings')
    reference, table, fps, assets = synced['reference'], dict(synced['recordings']), ratio(seq['fps']), project['assets']
    table[reference] = {'found': True, 'offset': 0, 'drift': 0}
    for name, digest in synced['sources'].items():
        require(name in assets and assets[name]['sha256'] == digest, f'{name} changed since it was synced', 'stale_source')
    sound = sound or reference
    clips = {c['id']: c for c in seq['clips']}
    for name, camera in show.items():
        require(name in clips, f'{name}: no such clip')
        require(camera in table and assets[camera]['kind'] == 'video', f'{camera}: not a synced video recording')
    for name in {sound, *show.values()}:
        require(name in table and table[name]['found'], f"{name} is not in sync with {reference}: {table.get(name, {}).get('why', 'it was not part of sync-recordings')}")
    require(assets[sound]['probe'].get('has_audio'), f'{sound} has no sound')

    def place(name, seconds, frames, what):
        at = there(table[name], seconds)
        end = Fraction(str(assets[name]['probe']['duration']))
        require(at >= 0 and at + Fraction(frames) / fps <= end + 1 / fps, f'{what}: {name} was not recording then', 'insufficient_handles')
        return assets[name]['probe']['start_pts'] + round_boundary(at / Fraction(assets[name]['probe']['time_base']))
    operations, voice, warnings, moved = [], [], [], []
    for clip in sorted(seq['clips'], key=lambda c: c['start']):
        new = copy.deepcopy(clip)
        if clip['asset'] not in table or clip.get('freeze'):
            require(clip['id'] not in show, f"{clip['id']}: only a running clip of a synced recording can change camera")
            continue
        plain = not clip.get('speed_curve') and ratio(clip.get('speed', {'num': 1, 'den': 1})) == 1
        require(plain or clip['id'] not in show, f"{clip['id']}: runs at another speed; change its camera before its speed")
        if not plain:
            continue
        seconds, _ = span_seconds(assets[clip['asset']], clip, fps)
        known = table[clip['asset']]
        require(known['found'], f"{clip['asset']} is not in sync with {reference}")
        common = (seconds - Fraction(str(known['offset']))) / (1 + Fraction(str(known['drift'])))
        if clip['id'] in show and show[clip['id']] != clip['asset']:
            new['asset'] = show[clip['id']]
            new['source_in'] = place(new['asset'], common, clip['duration'], clip['id'])
            for field in ('source_remainder', 'crop', 'effects', 'keyframes'):
                if new.pop(field, None):
                    warnings.append(f"{clip['id']}: its {field.replace('_', ' ')} belonged to the other camera and was left out") if field != 'source_remainder' else None
            moved.append({'clip': clip['id'], 'from': clip['asset'], 'to': new['asset'], 'source_seconds': round(float(there(table[new['asset']], common)), 3)})
        if not clip.get('mute'):
            new['mute'] = True
            last = voice[-1] if voice else None
            gain = clip.get('gain_db', 0)
            # Words that run on under a change of camera stay one piece of sound.
            if last and last['end'] == clip['start'] and abs(last['until'] - common) < Fraction(1, 1000) + 1 / fps / 2 and last['gain'] == gain and not clip.get('transition') and not clip.get('keyframes', {}).get('gain_db'):
                last['end'] += clip['duration']
                last['until'] = common + Fraction(clip['duration']) / fps
            else:
                voice.append({'clip': clip['id'], 'start': clip['start'], 'end': clip['start'] + clip['duration'], 'from': common, 'until': common + Fraction(clip['duration']) / fps, 'gain': gain})
            # The voice runs at normal speed, possibly from an earlier clip. Compare its playback
            # with both ends of the chosen picture on the fitted recording clocks.
            v = voice[-1]
            picture_rate = 1 + Fraction(str(table[new['asset']]['drift']))
            errors = []
            for frame in (0, clip['duration']):
                expected = there(table[sound], common + Fraction(frame) / fps / picture_rate)
                played = there(table[sound], v['from']) + Fraction(clip['start'] - v['start'] + frame) / fps
                errors.append(float(expected - played))
            if max(map(abs, errors)) * float(fps) > 1:
                warnings.append(f"{clip['id']}: estimated {sound} source time minus playback is {errors[0]*1000:+.1f} ms at the start "
                                f"and {errors[1]*1000:+.1f} ms at the end. No drift correction applied. Check sync before rendering.")
            if clip.get('transition') or clip.get('keyframes', {}).get('gain_db'):
                warnings.append(f"{clip['id']}: its sound crossfade or level curve is not carried over; set it on the new sound event")
        if new != clip:
            operations.append({'op': 'replace_clip', 'sequence': seq['id'], 'id': clip['id'], 'value': new})
    taken, events = {e['id'] for lane in ('clips', 'audio', 'overlays', 'texts') for e in seq.get(lane, [])}, []
    for v in voice:
        name = f"voice-{v['clip']}"
        require(name not in taken, f'{name} exists already: the sound was laid under this sequence before')
        event = {'id': name, 'asset': sound, 'anchor': {'clip': v['clip'], 'offset': 0}, 'duration': v['end'] - v['start'], 'source_in': place(sound, v['from'], v['end'] - v['start'], name), 'bus': 'dialogue'}
        if v['gain']:
            event['gain_db'] = v['gain']
        events.append(event)
    if events:
        operations.append({'op': 'set_audio', 'sequence': seq['id'], 'value': [*copy.deepcopy(seq.get('audio', [])), *events]})
    if events and not project.get('analyses', {}).get(sound, {}).get('words') and any(project.get('analyses', {}).get(clips[v['clip']]['asset'], {}).get('words') for v in voice):
        warnings.append(f'{sound} has no transcript with word times: captions and check-speech follow the sound that is heard, so transcribe {sound} too')
    if moved and any(m['clip'] in d.get('framing', {}) for m in moved for d in project['deliverables']):
        warnings.append('A deliverable holds a framing made for the old camera: run plan-reframe or set_framing for the changed clips')
    return {'schema': 'framecut-cameras/1', 'sequence': seq['id'], 'sound': sound, 'changed': moved, 'voice': [e['id'] for e in events], 'warnings': warnings, 'operations': operations}
