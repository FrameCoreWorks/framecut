"""A shaky clip held calmer: the way of the camera is measured once, and every frame is moved back towards a smooth way.

The clip names the measured file (`set_steady`); the picture is moved while it is drawn, before crop, moves and effects, so any
FFmpeg will do and the recording stays as it is. The file knows its frames by their time in the source: a clip may be cut, trimmed
or split afterwards, and a clip whose frames it does not hold is refused instead of shown wrongly."""
from __future__ import annotations

import json
import sys
import tempfile
from bisect import bisect_left
from fractions import Fraction
from pathlib import Path

from fc_core import FrameCutError, confined, file_hash, fingerprint, ratio, read_json, atomic_json, require, source_clock, span_seconds
from fc_time import source_offset

SIDE, LONGEST, NEAR = 480, 18000, .0012
SHAKY = .0015        # of the picture height: below this a viewer sees a hand-held picture, not a shaking one
PLAN = 'Steadying needs numpy: after the user agrees, `pip install numpy` in a virtual environment and pass its Python with --python'
SAY = {
    'lost': 'The picture could not be followed at some frames (a cut, a flash, or nothing but moving things in view); there the camera keeps its own way',
    'weak': 'The shake is larger than the allowed zoom can hide, so part of it stays: a higher --most helps and crops more',
    'soft': 'The closer crop asks for more pixels than the recording has at this size; look at faces and fine lines',
    'long_shutter': 'A shaken frame is also blurred. Steadying leaves that blur, and a still picture makes it more visible: look at the strongest jolts',
}


def moments(asset, event, fps):
    """Where in the source each frame of the clip lies, in seconds."""
    start, _ = span_seconds(asset, event, fps)
    return [float(start + source_offset(event, frame, fps)) for frame in range(event['duration'])]


def load(root, asset, event, fps):
    """The correction of every frame of the clip, or None for a clip that has none."""
    chosen = event.get('steady')
    if not chosen:
        return None
    path = confined(root, chosen['path'], True)
    require(file_hash(path) == chosen['sha256'], f"The steady path of {event['id']} changed: run plan-steady again", 'stale_source')
    data = read_json(path)
    require(data.get('schema') == 'framecut-steady/1' and data['source_hash'] == asset['sha256'], f"The steady path of {event['id']} belongs to another recording", 'stale_source')
    known, result = data['at'], []
    for at in moments(asset, event, fps):
        i = bisect_left(known, at)
        i = min((n for n in (i - 1, i) if 0 <= n < len(known)), key=lambda n: abs(known[n] - at))
        require(abs(known[i] - at) < NEAR, f"{event['id']} now shows frames that were not steadied (at {at:.2f} s of the recording): "
                'run plan-steady again for it, or take it off with set_steady null', 'stale_source')
        result.append(data['path'][i])
    return result


def steadied(root, asset, event, fps):
    """The event with its corrections at hand, for the one who draws it."""
    path = load(root, asset, event, fps)
    return {**event, '_steady': path} if path else event


def hold(image, move):
    """The picture moved to where the calm camera would have it. `move`: turn and size (a, b), then shift, in picture heights."""
    from PIL import Image
    a, b, x, y = move
    w, h = image.size
    if abs(a - 1) < 1e-6 and max(abs(b), abs(x), abs(y)) < 1e-6:
        return image
    return image.transform((w, h), Image.Transform.AFFINE, (a, -b, w / 2 - a * w / 2 + b * h / 2 + x * h, b, a, h / 2 - b * w / 2 - a * h / 2 + y * h), Image.Resampling.BICUBIC)


def measure(root, asset, event, fps, mode, seconds, most, python=None, timeout=3600):
    from fc_media import run
    from fc_picture import decode_command, geometry
    w, h = geometry(asset)
    size = max(2, round(w * SIDE / max(w, h) / 2) * 2), max(2, round(h * SIDE / max(w, h) / 2) * 2)
    with tempfile.TemporaryDirectory(prefix='framecut-steady-') as temp:
        raw, told = Path(temp) / 'clip.gray', Path(temp) / 'way.json'
        command = decode_command(root, asset, event, fps, size=size)
        run([*command[:-3], '-pix_fmt', 'gray', str(raw)], timeout)
        require(raw.stat().st_size == size[0] * size[1] * event['duration'], f"{event['id']}: not every frame could be read", 'render_failed')
        try:
            run([str(Path(python or sys.executable).absolute()), str(Path(__file__).resolve().with_name('steady_motion.py')), str(raw), str(size[0]), str(size[1]),
                 str(float(fps)), str(told), mode, str(seconds), str(most)], timeout)
        except FrameCutError as error:
            if 'No module named' in str(error):
                raise FrameCutError('missing_capability', PLAN) from error
            raise
        return json.loads(told.read_text())


def plan_steady(project, sequence_id, root, folder, clips=None, mode='calm', seconds=.6, most=1.15, python=None):
    """Measure the shake of the named clips (default: every filmed clip) and write a steady path for those that shake."""
    seq = next((s for s in project['sequences'] if s['id'] == sequence_id), None)
    require(seq is not None, 'Unknown sequence')
    require(mode in ('calm', 'still'), '--mode is calm or still')
    require(.1 <= seconds <= 3, '--seconds is 0.1 to 3')
    require(1.02 <= most <= 1.5, '--most is 1.02 to 1.5')
    fps = ratio(seq['fps'])
    filmed = {c['id']: c for c in seq['clips'] if project['assets'][c['asset']]['kind'] == 'video' and not c.get('freeze') and c['duration'] >= 5}
    unknown = [c for c in clips or [] if c not in filmed]
    require(not unknown, f"Not a filmed clip of this sequence: {', '.join(unknown)}")
    deliveries = [d for d in project['deliverables'] if d['sequence'] == sequence_id]
    report, operations = [], []
    for name in clips or filmed:
        clip = {k: v for k, v in filmed[name].items() if k != 'steady'}
        asset = project['assets'][clip['asset']]
        require(clip['duration'] <= LONGEST, f'{name} is longer than {LONGEST} frames: split it first', 'resource_limit')
        found = measure(root, asset, clip, fps, mode, seconds, most, python)
        row = {'clip': name, 'shake': round(found['before'] * 1080, 1), 'left': round(found['after'] * 1080, 1), 'zoom': found['zoom'], 'warnings': []}
        report.append(row)
        if not clips and found['before'] < SHAKY:
            row.update(left=row['shake'], zoom=1, steady=False, why='calm enough: hand-held life is not a fault')
            continue
        if found['after'] > .8 * found['before']:
            row.update(steady=False, why='steadying would not help here')
            row['warnings'] = [{'code': 'lost', 'message': SAY['lost']}] if found['lost'] else []
            continue
        from fc_picture import geometry
        wide, tall = geometry(asset)
        _, _, w, h = clip.get('crop', [0, 0, 1, 1])
        short = any(min(d['width'] / (w * wide), d['height'] / (h * tall)) * found['zoom'] > 1.1 for d in deliveries)
        codes = [c for c, on in (('lost', found['lost']), ('weak', found['help'] < .8), ('soft', short), ('long_shutter', found['before'] > .008)) if on]
        row.update(steady=True, warnings=[{'code': c, 'message': SAY[c]} for c in codes])
        data = {'schema': 'framecut-steady/1', 'source_hash': asset['sha256'], 'clip': name, 'mode': mode, 'seconds': seconds, 'zoom': found['zoom'],
                'at': [round(v, 6) for v in moments(asset, clip, fps)], 'path': found['path']}
        target = folder / f"{name}-{fingerprint(data)[:8]}.json"
        folder.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            atomic_json(target, data)
        value = {'path': target.resolve().relative_to(Path(root).resolve()).as_posix(), 'sha256': file_hash(target)}
        operations.append({'op': 'set_steady', 'sequence': sequence_id, 'id': name, 'value': value})
    return {'schema': 'framecut-steady-plan/1', 'sequence': sequence_id, 'mode': mode, 'unit': 'shake and left: typical trembling in pixels of a 1080-pixel-high picture',
            'clips': report, 'operations': operations}
