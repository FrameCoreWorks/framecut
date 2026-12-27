"""The sound of one recorded voice, worked on the way a dialogue editor would: noise, tone, sharp s, level of each line.

Runs in its own Python with numpy (and onnxruntime for the noise). Reads and writes 48 kHz mono 32-bit float samples; the result
has as many samples as the source, and every word stays at its place. Usage: voice_clean.py IN.f32 OUT.f32 SETTINGS.json REPORT.json"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

RATE, HOP, SIZE = 48000, 480, 960           # a look every 10 ms, 20 ms wide: the frames the model was trained on
LATE = 4                                    # the model answers this many looks later than it hears
MODEL = Path(__file__).resolve().parents[1] / 'voice' / 'dpdfnet2_48khz_hr.onnx'
WINDOW = np.sin(.5 * np.pi * np.sin(.5 * np.pi * (np.arange(SIZE) + .5) / HOP) ** 2).astype(np.float32)
RUN_IN = 1000                               # ten seconds: the model has settled before a stretch begins
LOUD = -20.0                                # where the voice ends up, decibels of full scale while somebody speaks
SHARP = -7.0                                # s and sh may be this close to the voice before they are softened
USUAL_SPREAD = 3.0                          # voices and rooms differ this much without sounding wrong
SPEECH = 25.0                               # decibels under the loud voice that still count as speech
BREATH = .35                                # a pause shorter than this many seconds does not end a line
# Long-term average speech in thirds of an octave (Byrne et al. 1994, both sexes together), decibels against each other.
BANDS = (125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000)
USUAL = (57.7, 58.0, 60.4, 60.3, 59.0, 60.8, 62.1, 59.8, 56.4, 53.8, 52.9, 52.3, 50.4, 48.3, 47.7, 47.3, 46.3, 45.7, 45.0)


def db(power):
    return 10 * np.log10(np.maximum(power, 1e-12))


def backing_offset(source, music, guess):
    """Look for the same waveform at several independent places. A beat or a held note alone repeats too often."""
    step, radius = RATE // 2, 2 * RATE
    first, end = max(0, -guess), min(len(music), len(source) - guess)
    count = min(11, (end - first) // step)
    if count < 3:
        raise ValueError('Need at least 1.5 seconds of overlap with the backing track')
    offsets = []
    for start in np.linspace(first, end - step, count, dtype=int):
        left = max(0, start + guess - radius)
        audio = source[left:start + guess + step + radius]
        part = music[start:start + step]
        size = 1 << (len(audio) - 1).bit_length()
        # Downweight dominant harmonics. Only compare positions with a full half-second of real overlap.
        cross = np.fft.rfft(audio, size) * np.fft.rfft(part, size).conj()
        corr = np.abs(np.fft.irfft(cross / np.sqrt(np.abs(cross) + 1e-9), size)[:len(audio) - step + 1])
        at = int(corr.argmax())
        peak = corr[at]
        corr[max(0, at - 48):at + 49] = 0
        if peak > 1.65 * max(1e-6, corr.max()):
            offsets.append(int(left + at - start))
    # At an edge a partial bar can match its reprise. Demand a consensus across the song.
    lag = round(float(np.median(offsets))) if offsets else 0
    matched = sum(abs(v - lag) <= 1 for v in offsets)
    if matched < max(3, .8 * len(offsets)):
        raise ValueError('No steady match within two seconds. Check --backing-at and use the same performance without edits or drift')
    return lag, matched


def remove_backing(source, music, target, guess):
    """Cancel only a verified fixed mix. Work in short blocks even on a long interview."""
    offset, matches = backing_offset(source, music, guess)
    first, skip = max(0, offset), max(0, -offset)
    length = min(len(source) - first, len(music) - skip)
    step = RATE // 2
    parts = []
    for start in range(0, length, step):
        n = min(step, length - start)
        m = music[skip + start:skip + start + n]
        a = source[first + start:first + start + n]
        parts.append((m @ m, m @ a, a @ a))
    power, shared, total = np.asarray(parts, dtype=float).T
    gain = float(shared.sum() / max(1e-12, power.sum()))
    fraction = gain * shared.sum() / max(1e-12, total.sum())
    # A re-encode of the interview would match almost perfectly. A different mix can share just the drum track.
    if not .02 < fraction < .98:
        raise ValueError('Too little backing, or almost the whole recording would disappear. Use only the backing track')
    reliable = np.abs(shared - gain * power) < .4 * abs(gain) * power
    if power[reliable].sum() < .95 * power.sum():
        raise ValueError('The backing level or mix changes. Use the original music at a steady level')
    gain = float(shared[reliable].sum() / power[reliable].sum())
    target[:] = source
    # Leave uncertain parts alone. Ease into and out of each continuous run without moving a single sample.
    edges = np.flatnonzero(np.diff(reliable.astype(int), prepend=0, append=0))
    for lo, hi in edges.reshape(-1, 2):
        a, b = lo * step, min(length, hi * step)
        fade = min(HOP, (b - a) // 2)
        for pos in range(a, b, 1 << 20):
            stop = min(b, pos + (1 << 20))
            target[first + pos:first + stop] -= gain * music[skip + pos:skip + stop]
        if fade:
            ramp_in = np.linspace(1, 0, fade, dtype=np.float32)
            target[first + a:first + a + fade] += ramp_in * gain * music[skip + a:skip + a + fade]
            target[first + b - fade:first + b] += ramp_in[::-1] * gain * music[skip + b - fade:skip + b]
    # Require at least 100 ms in which the backing was clearly exposed and fell by 8 dB or more.
    # A delayed second copy, for instance, can give a consistent match but leave an audible echo.
    before = energies(source[first:first + length])
    after = energies(target[first:first + length])
    if np.count_nonzero((before > 1e-7) & (after < before * 10 ** (-8 / 10))) < 10:
        raise ValueError('No clear passage of music could be removed. Check for a different mix or echo')
    return dict(offset_samples=offset, gain=round(gain, 6), matched_sections=matches,
                overlap_seconds=round(length / RATE, 3), listen_at=(first + int(np.argmax(power * reliable)) * step) / RATE)


def quieten(source, target, strength, workers=1):
    """The model's voice with the room `strength` decibels lower goes to `target`; the energy of the bare voice in each 10 ms comes back."""
    import onnxruntime
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1       # one small step at a time: more threads only wait
    options.log_severity_level = 3
    session = onnxruntime.InferenceSession(str(MODEL), options, providers=['CPUExecutionProvider'])
    meta = session.get_modelmeta().custom_metadata_map
    begin = np.zeros(int(meta['state_size']), dtype=np.float32)
    levels, bands = int(meta['erb_norm_state_size']), int(meta['spec_norm_state_size'])
    begin[:levels] = [float(v) for v in meta['erb_norm_init'].split(',')]
    begin[levels:levels + bands] = [float(v) for v in meta['spec_norm_init'].split(',')]
    room, total = 10 ** (-strength / 20), len(source)
    looks = total // HOP + LATE + 3
    voice = np.zeros(-(-total // HOP), dtype=np.float32)

    def stretch(first, last):
        """Looks `first` to `last`; the model hears RUN_IN looks before them, so a seam between two stretches is not heard."""
        state, tail = begin.copy(), np.zeros(HOP, dtype=np.float32)
        for n in range(max(0, first - RUN_IN), last):
            a = (n - 1) * HOP
            piece = np.zeros(SIZE, dtype=np.float32)
            lo, hi = max(0, a), min(total, a + SIZE)
            if lo < hi:
                piece[lo - a:hi - a] = source[lo:hi]
            spectrum = np.fft.rfft(piece * WINDOW)
            said, state = session.run(None, {'spec': np.stack([spectrum.real, spectrum.imag], -1).astype(np.float32)[None, None], 'state_in': state})
            heard = np.fft.irfft(said[0, 0, :, 0] + 1j * said[0, 0, :, 1], SIZE).astype(np.float32) * WINDOW
            ready, tail = tail + heard[:HOP], heard[HOP:]
            at = (n - 1 - LATE) * HOP
            lo, hi = max(0, at), min(total, at + HOP)
            if n >= first and lo < hi:
                target[lo:hi] = (1 - room) * ready[lo - at:hi - at] + room * source[lo:hi]
                voice[lo // HOP] = float(np.mean(ready[lo - at:hi - at] ** 2))
    share = 12000                       # two minutes, whatever the machine: the same recording always gives the same voice
    with ThreadPoolExecutor(workers) as pool:
        for done in [pool.submit(stretch, a, min(looks, a + share)) for a in range(0, looks, share)]:
            done.result()
    return voice


def energies(sound):
    whole = len(sound) // HOP
    out = np.zeros(-(-len(sound) // HOP), dtype=np.float32)
    for a in range(0, whole, 6000):
        out[a:min(whole, a + 6000)] = (np.asarray(sound[a * HOP:min(whole, a + 6000) * HOP]).reshape(-1, HOP) ** 2).mean(1)
    if whole < len(out):
        out[whole] = float(np.mean(np.asarray(sound[whole * HOP:]) ** 2))
    return out


def lines_of(voice):
    """Where somebody speaks: a mask of 10 ms looks and the lines [(first, last)] between pauses."""
    smooth = np.convolve(voice, np.ones(5) / 5, 'same')
    level = db(smooth)
    loud = np.percentile(level, 95)
    # A steady sound (no voice, only a hum) has no speech in it: nothing stands out by the usual rise and fall of a voice.
    if loud < -65 or loud - np.percentile(level, 5) < 8:
        return np.zeros(len(voice), bool), []
    speech = level > loud - SPEECH
    at = np.flatnonzero(speech)
    breaks = np.flatnonzero(np.diff(at) > BREATH * RATE / HOP)
    lines = list(zip(at[np.r_[0, breaks + 1]].tolist(), (at[np.r_[breaks, len(at) - 1]] + 1).tolist()))
    return speech, [(a, b) for a, b in lines if speech[a:b].sum() >= 15]


def filtered(sound, target, kernel):
    """A symmetric filter without delay, block by block."""
    half, block = len(kernel) // 2, 1 << 18
    size = block + len(kernel) - 1
    size = 1 << (size - 1).bit_length()
    shape = np.fft.rfft(kernel, size)
    padded = lambda a, b: np.concatenate([np.zeros(max(0, -a), np.float32), sound[max(0, a):min(len(sound), b)], np.zeros(max(0, b - max(a, len(sound))), np.float32)])
    for a in range(0, len(sound), block):
        b = min(len(sound), a + block)
        piece = padded(a - half, b + half)
        target[a:b] = np.fft.irfft(np.fft.rfft(piece, size) * shape, size)[2 * half:2 * half + b - a]


def kernel(points, taps=4801):
    """Filter from {frequency: decibels}, straight between the points on a scale of octaves."""
    f = np.fft.rfftfreq(taps, 1 / RATE)
    hz = sorted(points)
    gain = 10 ** (np.interp(np.log2(np.maximum(f, 1)), np.log2(hz), [points[h] for h in hz]) / 20)
    return (np.roll(np.fft.irfft(gain, taps), taps // 2) * np.hanning(taps)).astype(np.float32)


def tone_of(sound, speech):
    """The voice in thirds of an octave, in decibels, over at most ten minutes of its speech."""
    size = 4096
    at = np.flatnonzero(speech) * HOP + HOP // 2 - size // 2
    at = at[(at >= 0) & (at + size <= len(sound))]
    at = at[::max(1, len(at) // 12000)]
    if len(at) < 50:
        return None
    window, power = np.hanning(size), np.zeros(size // 2 + 1)
    for a in at:
        power += np.abs(np.fft.rfft(sound[a:a + size] * window)) ** 2
    f = np.fft.rfftfreq(size, 1 / RATE)
    return db(np.array([power[(f >= b * 2 ** (-1 / 6)) & (f < b * 2 ** (1 / 6))].sum() / len(at) for b in BANDS]))


def correction(tone):
    """Half of what lies beyond the usual spread of voices, at most 5 dB: takes out boom and dullness, leaves the person."""
    usual = np.array(USUAL)
    middle = [i for i, b in enumerate(BANDS) if 315 <= b <= 3150]
    off = (tone - tone[middle].mean()) - (usual - usual[middle].mean())
    off = np.convolve(np.pad(off, 1, 'edge'), [.25, .5, .25], 'valid')
    fix = -np.sign(off) * np.maximum(0, np.abs(off) - USUAL_SPREAD) * .5
    fix[off < -20] = 0                                                    # nothing was recorded there: raising it only raises hiss
    high = np.array(BANDS)
    # A high voice has nothing at 125 Hz, so the bottom is only ever lowered; the top is raised with care for its hiss.
    return np.clip(fix, -5, np.select([high <= 200, high > 5000], [0, 3], 5))


def softer_s(sound, target, voice_db, speech):
    """Lower only the band of s and sh, only while it is louder than the voice around it can carry."""
    high = np.memmap(f'{target.filename}.high', np.float32, 'w+', shape=sound.shape)
    filtered(sound, high, kernel({3000: -80, 4200: -12, 5200: 0, 24000: 0}, 1201))
    over = np.convolve(db(energies(high)), [.25, .5, .25], 'same') - (voice_db + SHARP)
    cut = np.where(speech, np.clip(over * .6, 0, 8), 0)
    cut = np.maximum(cut, np.maximum(np.r_[cut[1:], 0], np.r_[0, cut[:-1]]) * .7)
    ramp(sound, target, 10 ** (-cut / 20) - 1, high)
    return cut


def ramp(sound, target, gains, part=None):
    """target = sound * gain, or sound + part * gain; `gains` are given at the middle of each 10 ms."""
    middles = np.arange(len(gains)) * HOP + HOP / 2
    for a in range(0, len(sound), 1 << 20):
        b = min(len(sound), a + (1 << 20))
        g = np.interp(np.arange(a, b), middles, gains).astype(np.float32)
        target[a:b] = sound[a:b] * g if part is None else sound[a:b] + part[a:b] * g


def level_sections(voice, speech, lines):
    """Detect sustained changes of level inside a line, even when the speakers leave no pause."""
    width = 32  # two independent 320 ms measurements on either side of a possible handoff
    sections = []
    for a, b in lines:
        if b - a < 4 * width:
            sections.append((a, b))
            continue
        active = np.r_[0, np.cumsum(speech[a:b])]
        power = np.r_[0, np.cumsum(np.where(speech[a:b], voice[a:b], 0), dtype=float)]
        at = np.arange(2 * width, b - a - 2 * width + 1, 2)
        def measure(start):
            count = active[start + width] - active[start]
            return db((power[start + width] - power[start]) / np.maximum(count, 1)), count
        p, q, r, s = (measure(at + i * width) for i in (-2, -1, 0, 1))
        enough = (np.minimum.reduce([x[1] for x in (p, q, r, s)]) >= 8) & (np.minimum(p[1] + q[1], r[1] + s[1]) >= 24)
        change = np.maximum(np.minimum(p[0], q[0]) - np.maximum(r[0], s[0]),
                            np.minimum(r[0], s[0]) - np.maximum(p[0], q[0]))
        candidates = np.flatnonzero(enough & (change >= 9))
        taken = np.zeros(b - a, bool)
        edges = [a, b]
        for i in candidates[np.argsort(-change[candidates])]:
            t = int(at[i])
            if not taken[t]:
                edges.append(a + t)
                taken[t - 2 * width:t + 2 * width] = True
        # A single accent can dominate the power. Confirm on the typical
        # speech in each whole section, and leave steady room noise alone.
        if len(edges) > 2:
            edges.sort()
            stats = [db(np.percentile(voice[x:y][speech[x:y]], [10, 50, 90])) for x, y in zip(edges, edges[1:])]
            for boundary, left, right in zip(edges[1:-1], stats, stats[1:]):
                if abs(left[1] - right[1]) >= 8 and min(left[2] - left[0], right[2] - right[0]) >= 3:
                    sections.append((a, boundary))
                    a = boundary
        sections.append((a, b))
    return sections


def ride(voice, speech, lines, most):
    """One gain in dB per 10 ms, the sections used and their target level."""
    sections = level_sections(voice, speech, lines) if most else lines
    levels = np.array([db(voice[a:b][speech[a:b]].mean()) for a, b in sections])
    lengths = np.array([speech[a:b].sum() for a, b in sections])
    order = np.argsort(levels)
    usual = levels[order][np.searchsorted(np.cumsum(lengths[order]), lengths.sum() / 2)]
    if len(sections) > len(lines):
        # Share the allowed move across both voices, even if one speaks for longer.
        usual = np.mean(np.percentile(levels, [10, 90]))
    at, want = [], []
    for a, b in sections:
        # Three seconds around each moment, only this line and only its speech.
        width = 301
        heard = np.convolve(np.pad(np.where(speech[a:b], voice[a:b], 0), width // 2), np.ones(width), 'valid')
        count = np.convolve(np.pad(speech[a:b].astype(float), width // 2), np.ones(width), 'valid')
        near = db(heard / np.maximum(count, 1))
        steps = np.r_[np.arange(a, b, 10), b - 1]
        at += steps.tolist()
        want += np.clip(usual - near[steps - a], -most, most).tolist()
    gains = np.interp(np.arange(len(voice)), at, want)
    if len(sections) > len(lines):
        window = np.hanning(13)
        gains = np.convolve(np.pad(gains, 6, mode='edge'), window / window.sum(), 'valid')
    return gains, sections, float(usual)


def hold_peaks(sound, target, ceiling):
    """No sample over the ceiling: the gain falls before a peak and comes back after it."""
    peaks = np.array([np.abs(sound[a:a + HOP]).max() for a in range(0, len(sound), HOP)])
    gain = np.minimum(1, ceiling / np.maximum(peaks, 1e-9))
    near = np.lib.stride_tricks.sliding_window_view(np.pad(gain, 3, constant_values=1), 7).min(1)
    near = np.minimum(near, np.convolve(np.pad(near, 2, 'edge'), np.ones(5) / 5, 'valid'))
    ramp(sound, target, near)
    np.clip(target, -ceiling, ceiling, out=target)
    return int((gain < 1).sum())


def picture(energy, speech, lines):
    """What a meter shows: the voice, the room between the words, how far the lines lie apart."""
    if not lines:
        return {'voice_db': None, 'room_db': round(float(db(np.percentile(energy, 20))), 1), 'lines_apart_db': None}
    near = np.convolve(speech, np.ones(21), 'same') > 0                    # 100 ms around speech belong to the words
    rest = energy[~near] if (~near).sum() >= 20 else np.sort(energy)[:max(1, len(energy) // 20)]
    levels = [float(db(energy[a:b][speech[a:b]].mean())) for a, b in lines]
    return {'voice_db': round(float(db(energy[speech].mean())), 1), 'room_db': round(float(db(np.median(rest))), 1),
            'lines_apart_db': round(float(np.percentile(levels, 90) - np.percentile(levels, 10)), 1)}


def main(given, out, settings, report):
    told = json.loads(Path(settings).read_text())
    source = np.memmap(given, np.float32, 'r')
    size = source.shape
    work = [np.memmap(f'{out}.{n}', np.float32, 'w+', shape=size) for n in range(2)]
    result = np.memmap(out, np.float32, 'w+', shape=size)
    before = energies(source)
    input_sound, backing = source, None
    if 'backing' in told:
        music = np.memmap(told['backing'], np.float32, 'r')
        try:
            backing = remove_backing(source, music, work[1], told['backing_at'])
            # A real pan needs no delay. Reject nearly identical channels that would amplify small differences.
            if told.get('center') and (backing['offset_samples'] or not .95 <= abs(backing['gain']) <= 5):
                raise ValueError('No clear stereo pan')
        except ValueError as error:
            Path(report).write_text(json.dumps({'backing_error': str(error)}))
            return
        input_sound = work[1]
    if told['strength'] > 0:
        bare = quieten(input_sound, work[0], told['strength'], told.get('workers', 1))
    else:
        work[0][:], bare = input_sound[:], energies(input_sound) if backing else before
    speech, lines = lines_of(bare)
    notes, facts = [], {'seconds': round(len(source) / RATE, 2), 'lines': len(lines), 'speech_share': round(float(speech.mean()), 2), 'before': picture(before, speech, lines)}
    if backing:
        facts['backing'] = backing
    if not lines:
        result[:] = source[:]
        facts.update(after=facts['before'], notes=['no_speech'], tone={}, s_softened=0, level_moves_db=[0, 0], gain_db=0)
        Path(report).write_text(json.dumps(facts))
        return
    now = work[0]
    kept = energies(now)
    facts['taken_from_speech_db'] = round(float(db(before[speech].mean()) - db(kept[speech].mean())), 1)
    if facts['taken_from_speech_db'] > 3:
        notes.append('much_taken')
    elif told['strength'] and facts['before']['voice_db'] - facts['before']['room_db'] < 12:
        notes.append('loud_room')
    fix = np.zeros(len(BANDS))
    tone = tone_of(now, speech) if told['tone'] else None
    if tone is not None:
        fix = correction(tone)
    curve = {**{b: float(v) for b, v in zip(BANDS, fix)}, 20: -40.0, 50: -14.0, 80: float(fix[0]) - 1.5 if told['tone'] else -1.5, 24000: float(fix[-1])}
    filtered(now, work[1], kernel(curve))
    facts['tone'] = {str(b): round(float(v), 1) for b, v in zip(BANDS, fix) if abs(v) >= .5}
    now, spare = work[1], work[0]
    if told['tone']:
        cut = softer_s(now, spare, float(db(energies(now)[speech].mean())), speech)
        facts['s_softened'] = int(((cut[1:] >= 1.5) & (cut[:-1] < 1.5)).sum())
        now, spare = spare, now
    else:
        facts['s_softened'] = 0
    level = energies(now)
    gains, sections, _ = ride(level, speech, lines, told['level'])
    if len(sections) > len(lines):
        starts = {a for a, _ in lines}
        facts['level_changes_seconds'] = [round(a * HOP / RATE, 2) for a, _ in sections if a not in starts]
        facts['before'] = picture(before, speech, sections)
        lines = sections
    facts['level_moves_db'] = [round(float(gains.min()), 1), round(float(gains.max()), 1)]
    moved = level * 10 ** (gains / 10)
    make_up = LOUD - float(db(moved[speech].mean()))
    facts['gain_db'] = round(make_up, 1)
    ramp(now, spare, 10 ** ((gains + make_up) / 20))
    facts['peaks_held'] = hold_peaks(spare, result, 10 ** (-2 / 20))
    facts['after'] = picture(energies(result), speech, lines)
    flat = np.concatenate([np.abs(source[a:a + (1 << 22)]) >= .985 for a in range(0, len(source), 1 << 22)])
    clipped = int((flat[2:] & flat[1:-1] & flat[:-2]).sum())
    if clipped > 20:
        notes.append('clipped')
    # Two passages for the ear: the line that was hardest to follow, and the loudest.
    facts['listen_at'] = round(lines[int(np.argmin([db(before[a:b][speech[a:b]].mean()) for a, b in lines]))][0] * HOP / RATE, 2)
    if backing:
        facts['listen_at'] = max(0, backing.pop('listen_at') - 4.5)
    facts['notes'] = notes
    result.flush()
    Path(report).write_text(json.dumps(facts))


if __name__ == '__main__':
    main(*sys.argv[1:5])
