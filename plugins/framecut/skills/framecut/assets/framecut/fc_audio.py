"""Bounded stereo varispeed using FrameCut's shared source-time map."""
import array
import math
import sys
import wave
from bisect import bisect_left
from fractions import Fraction
from fc_core import ratio, require, round_boundary, source_clock, span_seconds
from fc_jobs import checkpoint
from fc_time import source_offset, speed_points


def gain_expression(event, fps):
    points = event.get('keyframes', {}).get('gain_db', [])
    if not points:
        return None
    t = f'(t*{float(fps):.16g}+{event.get("keyframe_offset",0)})'
    expr = str(points[-1]['value'])
    for a,b in reversed(list(zip(points,points[1:]))):
        u = f'(({t}-{a["frame"]})/{b["frame"]-a["frame"]})'
        easing = a.get('easing','linear')
        shaped = '0' if easing == 'hold' else f'({u}*{u}*(3-2*{u}))' if easing == 'smooth' else u
        value = f'({a["value"]}+({b["value"]-a["value"]})*{shaped})'
        expr = f'if(lt({t},{b["frame"]}),{value},{expr})'
    expr = f'if(lte({t},{points[0]["frame"]}),{points[0]["value"]},{expr})'
    return f"volume='pow(10,({expr})/20)':eval=frame"


def audio_window(start, length, rate):
    """Keep the source clock through the cut. Fill late starts and timestamp gaps once, before retiming."""
    return [f'atrim=start={float(start):.9f}:end={float(start + length):.9f}',
            f'asetpts=PTS-({float(start):.9f})/TB', f'aresample={rate}:async=1:first_pts=0']


SOUND_SEEKABLE = (".mp4", ".mov", ".m4v", ".m4a", ".wav")   # these know the place of every sample; the rest is decoded from its start


def audio_input(root, asset, relative, length, rate, *, seek_pcm_only=False):
    """Open the chosen stream on the picture clock, identically for mixing and listening to an excerpt."""
    from fc_voice import sound_of
    from fc_picture import SEEK_AFTER, SEEK_LEAD
    sound, stream, onto_clock = sound_of(root, asset)
    _, origin = source_clock(asset)
    start_seconds = origin + relative
    track = next((s for s in asset["probe"].get("streams", []) if s["index"] == asset["probe"]["audio_index"]), {})
    late = float(track.get("start_time") or 0)
    seek = float(relative) - SEEK_LEAD - max(0.0, late - float(origin))
    # As for pictures: decode from shortly before the sound, not from the start of a long recording for every cut.
    seekable = bool(track) and sound.suffix.lower() in SOUND_SEEKABLE
    if seek_pcm_only:
        # Seeking changes some decoded AAC samples. A replacement voice has no codec in the original probe.
        seekable = sound.suffix.lower() == ".wav" and not asset.get("voice") and str(track.get("codec_name")).startswith("pcm_")
    early = ["-ss", f"{seek:.6f}"] if seek > SEEK_AFTER - SEEK_LEAD and seekable else []
    opened = ["-copyts", *early, "-protocol_whitelist", "file,pipe", "-i", str(sound)]
    return opened, stream, [*onto_clock, *audio_window(start_seconds, length, rate)]


def _blend(raw, indexes, first, np):
    """Linear interpolation between stereo samples, rounded to nearest even in each channel."""
    if np is not None and indexes[0] >= first and math.floor(indexes[-1]) + 1 < first + len(raw) // 8:
        # Subtract in double precision. A jump between opposite peaks will overflow a 32-bit integer.
        stereo = np.frombuffer(raw, dtype='<i4').reshape(-1, 2).astype(np.float64)
        position = np.floor(indexes).astype(np.int64)
        blend = (indexes - position)[:, None]
        position -= first
        a = stereo[position]
        return np.rint(a + (stereo[position + 1] - a) * blend).astype('<i4').tobytes()

    stereo = array.array('i', raw)
    if sys.byteorder != 'little':
        stereo.byteswap()
    values = array.array('i')
    for index in indexes:
        position = math.floor(index)
        blend = index - position
        for channel in range(2):
            i = 2 * (position - first) + channel
            a = stereo[i] if 0 <= i < len(stereo) else 0
            b = stereo[i+2] if 0 <= i+2 < len(stereo) else a
            values.append(round(a + (b - a) * blend))
    if sys.byteorder != 'little':
        values.byteswap()
    return values.tobytes()


def _retime(reader, writer, event, fps, samples, source_frames):
    np = None
    if samples >= 4 * 48000:  # Avoid paying for an import on a short transition.
        try:
            import numpy as np
        except (ImportError, OSError):
            pass
    points = speed_points(event)
    factor = float(fps) / 48000
    begin = 0
    for a, b in zip(points, points[1:]):
        start = a['frame']
        base = float(source_offset(event, start, fps) * 48000)
        speed = float(ratio(a['speed']))
        quadratic = float(ratio(b['speed']) - ratio(a['speed'])) / (2 * (b['frame'] - start))

        def position(u):
            return base + (speed * u + quadratic * u * u) / factor

        # Split blocks at speed keys on the original floating-point clock, including fractional frame rates.
        end = bisect_left(range(samples), b['frame'], lo=begin, key=lambda i: i * factor)
        for offset in range(begin, end, 4096):
            checkpoint('varispeed:' + event['id'], frame=offset, total=samples, unit='samples')
            stop = min(offset + 4096, end)
            if np is None:
                indexes = [position(i * factor - start) for i in range(offset, stop)]
            else:
                indexes = position(np.arange(offset, stop, dtype=np.float64) * factor - start)
            first = max(0, math.floor(indexes[0]))
            last = min(source_frames, math.floor(indexes[-1]) + 2)
            reader.seek(min(first, source_frames) * 8)
            raw = reader.read(max(0, last - first) * 8)
            writer.writeframesraw(_blend(raw, indexes, first, np))
        begin = end


def varispeed(root, asset, event, fps, cache):
    from fc_media import ffmpeg
    settings = {'source': asset['sha256'], 'probe': asset['probe'], **({'voice': asset['voice']['sha256']} if asset.get('voice') else {}), 'event': {k:event[k] for k in ('source_in','source_remainder','duration','speed_curve') if k in event}, 'fps':str(fps), 'audio_policy':'continuous-varispeed-pitch-follows-speed'}
    def build(out):
        relative, length = span_seconds(asset,event,fps)
        samples = round_boundary(Fraction(event['duration'])/fps*48000)
        source = out.with_name('source.pcm')
        n_source = math.ceil(length*48000)+2
        opened, stream, filters = audio_input(root, asset, relative, length, 48000, seek_pcm_only=True)
        filters.append('aformat=channel_layouts=stereo')
        filters += [f'apad=whole_len={n_source}',f'atrim=end_sample={n_source}']
        ffmpeg([*opened, '-map', f'0:{stream}', '-af', ','.join(filters),
                '-c:a', 'pcm_s32le', '-f', 's32le', str(source)], cache.timeout)
        with source.open('rb') as reader, wave.open(str(out),'wb') as writer:
            writer.setnchannels(2)
            writer.setsampwidth(4)
            writer.setframerate(48000)
            writer.setnframes(samples)
            _retime(reader, writer, event, fps, samples, source.stat().st_size // 8)
    return cache.stage('varispeed',settings,'.wav',build)
