"""An effect in one part of the picture: a face or a number plate made unreadable, one person lit, the surroundings darkened.

A mask belongs to one effect of a clip. Its shape is given in shares of the recording's own picture, so it goes with the picture
through crop, zoom, turning, steadying and every delivery format. A moving mask names a measured file that knows its places by
their time in the source, as steadying does: the clip may be cut, trimmed or split, and a clip that shows other frames is refused
instead of showing what was to be hidden."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import sys
import tempfile
from bisect import bisect_left
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

from fc_core import (FrameCutError, atomic_json, canonical, confined, file_hash, fingerprint, identifier, integer, keys,
                     number, ratio, read_json, require, span_seconds)
from fc_steady import moments

SIDE, LOOKS = 640, 8            # tracking size and samples per second for creative face effects
FACE_BATCH = 48                # limit decoded pictures in memory when hiding faces
HIDING = {'blur': 'amount', 'pixelate': 'block'}
HEAD = (.18, .32, 1.36, 1.5)    # a face box runs from the eyebrows to the chin; the head around it
PLAN = 'Following a thing needs numpy: after the user agrees, `pip install numpy` in a virtual environment and pass its Python with --python'


def validate_mask(mask):
    keys(mask, ('shape', 'rect', 'path', 'feather', 'outside', 'target_id', 'revision', 'retained'), ('shape',))
    if 'target_id' in mask or 'revision' in mask:
        identifier(mask.get('target_id'))
        integer(mask.get('revision'), 'mask revision', 1)
    require(mask['shape'] in ('ellipse', 'box'), 'A mask is an ellipse or a box')
    require(('rect' in mask) != ('path' in mask), 'A mask has either a rect or a followed path')
    if 'retained' in mask:
        require('rect' in mask and not mask.get('outside') and isinstance(mask['retained'], list)
                and 1 <= len(mask['retained']) <= 15, 'Only a fixed inside mask can retain up to 15 earlier outlines')
    if 'path' in mask:
        keys(mask['path'], ('path', 'sha256'), ('path', 'sha256'))
        require(all(isinstance(v, str) for v in mask['path'].values()), 'Invalid mask path')
    else:
        for rect in [mask['rect'], *mask.get('retained', [])]:
            require(isinstance(rect, list) and len(rect) == 4, 'A mask rect is [x, y, width, height] in shares of the picture')
            for value, low, high in zip(rect, (-1, -1, .001, .001), (1, 1, 3, 3)):
                number(value, 'mask rect', low, high)
    number(mask.get('feather', 0), 'mask feather', 0, 1)
    require(type(mask.get('outside', False)) is bool, 'Mask outside must be boolean')


def hiding(effect):
    return (effect.get('enabled', True) and effect['id'] in HIDING and 'mask' in effect
            and not effect['mask'].get('outside'))


def protected_effects(project, op):
    """Old set_effects plans and other whole-list writes must not silently erase a hiding effect."""
    from collections import Counter
    sequence = next((s for s in project['sequences'] if s['id'] == op.get('sequence')), {})
    return Counter((lane, event['id'], event['asset'], fingerprint(effect))
                   for lane in ('clips', 'overlays') for event in sequence.get(lane, [])
                   if op['op'] in ('set_sequence', 'set_overlays') or event['id'] == op.get('id')
                   for effect in event.get('effects', []) if hiding(effect))


def unmasked_reuse(project, seq, fps):
    """Find an unprotected second use of protected source time, including in an overlay."""
    uses = {}
    for event in [*seq['clips'], *seq.get('overlays', [])]:
        asset = project['assets'][event['asset']]
        protected = any(hiding(e) for e in event.get('effects', []))
        uses.setdefault(asset['sha256'], []).append((event, asset, protected))
    for group in uses.values():
        if len({protected for _, _, protected in group}) < 2:
            continue
        intervals = []
        for event, asset, protected in group:
            start, length = span_seconds(asset, event, fps) if asset['kind'] == 'video' else (0, 0)
            # A freeze occupies one point. Other ends are exclusive.
            intervals.append((start, (start + length, length == 0), protected, event['id']))
        furthest = {}
        for start, end, protected, name in sorted(intervals):
            other = furthest.get(not protected)
            if other and other[0] > (start, False):
                yield {'code': 'mask_reuse', 'clip': other[1] if protected else name,
                       'protected_clip': name if protected else other[1],
                       'message': 'The same source frames also appear without a hiding mask. Check every use before delivery.'}
            if protected not in furthest or end > furthest[protected][0]:
                furthest[protected] = end, name


def load(root, asset, event, fps, mask, gaps=None, warnings=None):
    """The shapes of a followed mask for every frame of the clip: [[x, y, w, h], ...] each."""
    path = confined(root, mask['path']['path'], True)
    require(file_hash(path) == mask['path']['sha256'], f"The mask of {event['id']} changed: run plan-mask again", 'stale_source')
    data = read_json(path)
    require(data.get('schema') == 'framecut-mask/1' and data['source_hash'] == asset['sha256'], f"The mask of {event['id']} belongs to another recording", 'stale_source')
    known, result = data['at'], []
    require(known and len(data['areas']) == len(known), 'Incomplete mask path. Run plan-mask again.', 'stale_source')
    near = max(.000001, .75 * max(((b - a) for a, b in zip(known, known[1:])), default=.05))
    times = moments(asset, event, fps)
    times.append(float(sum(span_seconds(asset, event, fps))))
    # Losing sight of a subject is different from confirming that it left the frame.
    # Project the uncertainty through trims and splits. A different sampling interval needs a fresh track.
    lost = iter(data.get('lost', []))
    gap = next(lost, None)
    for frame in range(event['duration']):
        at = times[frame]
        i = bisect_left(known, at)
        i = min((n for n in (i - 1, i) if 0 <= n < len(known)), key=lambda n: abs(known[n] - at))
        require(abs(known[i] - at) <= near, f"{event['id']} now shows frames its mask does not know (at {at:.2f} s of the recording): "
                'run plan-mask again for it', 'stale_source')
        result.append(data['areas'][i])
        if gaps is not None:
            while gap and gap[1] < i:
                gap = next(lost, None)
            end = known[i + 1] if i + 1 < len(known) else data.get('end')
            if ('lost' not in data or not result[-1] or (gap and gap[0] <= i)
                    or round(at, 6) != known[i] or round(times[frame + 1], 6) != end):
                gaps[frame] = 1
                if warnings is not None:
                    warnings.append({'code': 'mask_gap', 'clip': event['id'], 'target_id': mask.get('target_id'),
                                     'local_frame': frame, 'message': 'Tracking gap or changed timing. Preview frames blacked out. Split and mark the gap or track again.'})
                    warnings = None  # First unresolved frame per target is enough to stop a final.
    return result


def masked(root, asset, event, fps, warnings=None):
    """The event with the shapes of its followed masks at hand, for the one who draws it."""
    found, gaps = {}, None
    for effect in event.get('effects', []):
        mask = effect.get('mask')
        if mask and effect.get('enabled', True) and 'path' in mask:
            hide = hiding(effect)
            if hide and gaps is None:
                gaps = bytearray(event['duration'])
            found[mask['path']['sha256']] = load(root, asset, event, fps, mask, gaps if hide else None, warnings)
    return {**event, '_masks': found, '_mask_gaps': bytes(gaps or b'')} if found else event


def fixed_rects(mask):
    return [mask['rect'], *mask.get('retained', [])]


def shapes(mask, event, frame):
    return fixed_rects(mask) if 'rect' in mask else event['_masks'][mask['path']['sha256']][frame]


def back(move, w, h):
    """Where steadying puts a point of the recording (pixels)."""
    a, b, x, y = move
    size = a * a + b * b
    def put(px, py):
        u, v = px - w / 2 - x * h, py - h / 2 - y * h
        return (a * u + b * v) / size + w / 2, (a * v - b * u) / size + h / 2
    return put


def area(mask, rects, size, put, scale):
    """The mask in the finished frame: full inside the shape, fading over the feather outside it. `put` takes shares of the
    recording to pixels of the frame, `scale` says how many pixels of the frame one share of its width and height is."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
    width, height = size
    whole = Image.new('L', size, 0)
    for x, y, w, h in rects:
        soft = mask.get('feather', 0) * min(w * scale[0], h * scale[1])
        gx, gy = soft / scale[0], soft / scale[1]
        x, y, w, h = x - gx, y - gy, w + 2 * gx, h + 2 * gy
        if mask['shape'] == 'box':
            outline = [put(px, py) for px, py in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]
        else:
            outline = [put(x + w / 2 + w / 2 * math.cos(t * math.pi / 60), y + h / 2 + h / 2 * math.sin(t * math.pi / 60)) for t in range(120)]
        room = math.ceil(2 * soft) + 2
        left, top = max(0, math.floor(min(p[0] for p in outline)) - room), max(0, math.floor(min(p[1] for p in outline)) - room)
        right, bottom = min(width, math.ceil(max(p[0] for p in outline)) + room), min(height, math.ceil(max(p[1] for p in outline)) + room)
        if right <= left or bottom <= top:
            continue
        # Drawn with a border, so a shape cut by the frame's edge does not fade there.
        part = Image.new('L', (2 * (right - left + 2 * room), 2 * (bottom - top + 2 * room)), 0)
        ImageDraw.Draw(part).polygon([(2 * (px - left + room), 2 * (py - top + room)) for px, py in outline], fill=255)
        part = part.resize((part.width // 2, part.height // 2), Image.Resampling.BOX)
        if soft > .3:
            part = part.filter(ImageFilter.GaussianBlur(soft / 2))
        part = part.crop((room, room, room + right - left, room + bottom - top))
        whole.paste(ImageChops.lighter(part, whole.crop((left, top, right, bottom))), (left, top))
    return ImageChops.invert(whole) if mask.get('outside') else whole


def follow_box(root, asset, clip, fps, rect, at, python, timeout=3600):
    """(shapes per frame, [(first, last frame) not found])."""
    from fc_media import run
    from fc_picture import decode_command, geometry
    w, h = geometry(asset)
    size = max(2, round(w * min(1, SIDE / max(w, h)) / 2) * 2), max(2, round(h * min(1, SIDE / max(w, h)) / 2) * 2)
    with tempfile.TemporaryDirectory(prefix='framecut-mask-') as temp:
        raw, told = Path(temp) / 'clip.gray', Path(temp) / 'way.json'
        run([*decode_command(root, asset, clip, fps, size=size)[:-3], '-pix_fmt', 'gray', str(raw)], timeout)
        require(raw.stat().st_size == size[0] * size[1] * clip['duration'], 'Not every frame could be read', 'render_failed')
        box = [rect[0] * size[0], rect[1] * size[1], rect[2] * size[0], rect[3] * size[1]]
        require(min(box[2:]) >= 6, 'The marked thing is too small to follow; mark a larger part around it')
        try:
            run([str(Path(python or sys.executable).absolute()), str(Path(__file__).resolve().with_name('mask_follow.py')), str(raw), *map(str, size), str(at), *map(str, box), str(told)], timeout)
        except FrameCutError as error:
            if 'No module named' in str(error):
                raise FrameCutError('missing_capability', PLAN) from error
            raise
        way = json.loads(told.read_text())
    lost = spans([n for n, row in enumerate(way) if not row[3]])
    for first, last in lost:
        before, after = way[first - 1] if first else None, way[last + 1] if last + 1 < len(way) else None
        for n in range(first, last + 1):
            u = (n - first + 1) / (last - first + 2)
            a, b = before or after, after or before
            way[n] = [p + (q - p) * u for p, q in zip(a, b)]
            way[n][2] *= 1.25           # between two sightings the thing may be a little beside the straight way
    areas = [[[(x - rect[2] * size[0] * s / 2) / size[0], (y - rect[3] * size[1] * s / 2) / size[1], rect[2] * s, rect[3] * s]] for x, y, s, _ in way]
    return areas, lost


def spans(numbers):
    result = []
    for n in numbers:
        if result and n == result[-1][1] + 1:
            result[-1][1] = n
        else:
            result.append([n, n])
    return [tuple(s) for s in result]


def head(x, y, w, h):
    return [x - HEAD[0] * w, y - HEAD[1] * h, HEAD[2] * w, HEAD[3] * h]


def hide_faces(root, asset, clip, fps, everyone, python, timeout=1800):
    """A face can appear and disappear between two samples. Inspect the actual retimed frames in batches."""
    from PIL import Image
    from fc_faces import find_faces, people
    from fc_media import run
    from fc_picture import decode_command, geometry
    width, height = geometry(asset)
    scale = min(1, SIDE / max(width, height))
    size = max(2, round(width * scale)), max(2, round(height * scale))
    n, seen = clip['duration'], []
    with tempfile.TemporaryDirectory(prefix='framecut-mask-') as temp:
        raw = Path(temp) / 'frames.rgba'
        for first in range(0, n, FACE_BATCH):
            count = min(FACE_BATCH, n - first)
            command = decode_command(root, asset, clip, fps, size=size, span=(first, count))
            run([*command[:-1], str(raw)], timeout)
            frame_bytes = size[0] * size[1] * 4
            require(raw.stat().st_size == count * frame_bytes, 'Incomplete face tracking frames', 'render_failed')
            with raw.open('rb') as stream:
                frames = [Image.frombytes('RGBA', size, stream.read(frame_bytes)) for _ in range(count)]
            raw.unlink()
            detections = find_faces(frames, python, timeout, small=0 if everyone else None)
            require(len(detections) == count, 'Incomplete face tracking', 'render_failed')
            seen.extend(detections)
            del frames
    expected = max(map(len, seen))
    require(expected, f"No face was found in {clip['id']}: mark the place yourself with --on x,y,width,height")
    if not everyone:
        lead = people(list(enumerate(seen)), needed=0)[0]
        seen = [[] for _ in range(n)]
        for frame, face in lead['at']:
            seen[frame].append(face)
        expected = 1
    # Seeing another face does not confirm the missing subject left. Split on real entrances/exits.
    lost = spans(i for i, faces in enumerate(seen) if len(faces) < expected)
    return [[head(*face['box']) for face in faces] for faces in seen], lost, expected


def follow_faces(root, asset, clip, fps, everyone, python, timeout=1800):
    """(shapes per frame, stretches without a sighting, people). The head around every face, or around the largest one."""
    from fc_faces import find_faces, people, source_pictures
    n = clip['duration']
    start, length = span_seconds(asset, clip, fps)
    length = max(float(length), .05)
    rate = min(LOOKS, 1600 / length)
    looked = source_pictures(root, asset, start, length, rate, side=1280, timeout=timeout) if asset['kind'] == 'video' and not clip.get('freeze') else source_pictures(root, asset, start, .05, 20, side=1280, timeout=timeout)[:1]
    seen = list(zip([t for t, _ in looked], find_faces([p for _, p in looked], python, timeout, small=.05 if everyone else None)))
    tracks = people(seen, needed=0)
    require(tracks, f"No face was found in {clip['id']}: mark the place yourself with --on x,y,width,height")
    tracks = tracks if everyone else tracks[:1]
    begin = float(start)
    times = [0.0] * n if asset['kind'] == 'image' else [t - begin for t in moments(asset, clip, fps)]
    areas, unsure = [[] for _ in range(n)], set()
    for track in tracks:
        at = [t for t, _ in track['at']]
        boxes = [f['box'] for _, f in track['at']]
        for k, t in enumerate(times):
            if everyone and not at[0] - .6 <= t <= at[-1] + .6:
                continue
            i = min(max(bisect_left(at, t), 1), len(at) - 1) if len(at) > 1 else 0
            a, b = max(0, i - 1), i
            u = min(1, max(0, (t - at[a]) / (at[b] - at[a]))) if at[b] > at[a] else 0
            x, y, w, h = (p + (q - p) * u for p, q in zip(boxes[a], boxes[b]))
            if len(looked) > 1 and min(abs(t - at[a]), abs(t - at[b])) > .7:
                unsure.add(k)
                x, y, w, h = x - .15 * w, y - .15 * h, 1.3 * w, 1.3 * h
            areas[k].append(head(x, y, w, h))
    if everyone:
        unsure |= {k for k in range(n) if not areas[k]}
    return areas, spans(sorted(unsure)), len(tracks)


def size_in_film(project, seq, asset, clip, rect):
    """The smaller side of the shape in pixels of the largest delivery, at the clip's closest zoom."""
    from fc_picture import geometry
    wide, tall = geometry(asset)
    _, _, w, h = clip.get('crop', [0, 0, 1, 1])
    zoom = max((p['value'] for p in clip.get('keyframes', {}).get('zoom', [])), default=1)
    scales = [(max if clip.get('fit', d.get('fit', 'contain')) == 'cover' else min)(d['width'] / (w * wide), d['height'] / (h * tall)) for d in project['deliverables'] if d['sequence'] == seq['id']]
    return min(rect[2] * wide, rect[3] * tall) * max(scales, default=1) * zoom


def mask_targets(project, sequence_id, clip):
    """Stable IDs are local to an event. Old projects get provisional handles until the first edit of that target."""
    effects = clip.get('effects', [])
    scope = [project['id'], sequence_id, clip['id'], clip['asset'], project['assets'][clip['asset']]['sha256']]
    targets = []
    for index, effect in enumerate(effects):
        if 'mask' not in effect:
            continue
        target = effect['mask'].get('target_id')
        if target is None:
            # Even two identical legacy masks need different handles. Invalidate them on any list change.
            target = 'legacy-' + fingerprint([scope, effects, index])[:32]
        targets.append({'index': index, 'target_id': target, 'target_revision': fingerprint([scope, target, effect])})
    require(len({t['target_id'] for t in targets}) == len(targets), 'Duplicate mask target ID', 'edit_conflict')
    return targets


def same_kind(old, new):
    return old['id'] == new['id'] and old['mask'].get('outside', False) == new['mask'].get('outside', False)


def retryable(old, new):
    """An unchanged path or a small fixed adjustment. Never discard the old edge on an inferred retry."""
    before, after = old['mask'], new['mask']
    if not old.get('enabled', True) or not same_kind(old, new):
        return False
    if before['shape'] != after['shape'] or before.get('feather', 0) != after.get('feather', 0):
        return False
    if old['id'] in HIDING and old.get('params', {}) != new['params']:
        return False
    if 'path' in before or 'path' in after:
        return before.get('path') == after.get('path')
    if before.get('outside'):
        return before['rect'] == after['rect']
    x, y, w, h = after['rect']
    return all((a, b) == (w, h) and abs(u - x) <= w / 8 and abs(v - y) <= h / 8
               for u, v, a, b in fixed_rects(before))


def automatic(clip, targets, new):
    effects = clip.get('effects', [])
    matches = [t for t in targets if same_kind(effects[t['index']], new)]
    if len(matches) == 1 and retryable(effects[matches[0]['index']], new):
        return 'retry', matches[0]['target_id'], matches[0]['target_revision']
    # Disjoint boxes can safely be added. Never select a person by distance, order or face size.
    def disjoint(mask):
        if mask.get('outside') or 'rect' not in mask or 'rect' not in new['mask']:
            return False
        x, y, w, h = new['mask']['rect']
        return all(x + w <= u or u + a <= x or y + h <= v or v + b <= y for u, v, a, b in fixed_rects(mask))
    if all(disjoint(effects[t['index']]['mask']) for t in matches):
        return 'add', None, None
    raise FrameCutError('edit_conflict', 'Check the masks in timeline-read and compare the protected pictures. '
                        'Use --add for another target, or --retry ID or --replace ID with --target-revision from mask_targets.')


def current_index(targets, target, revision):
    current = next((t for t in targets if t['target_id'] == target), None)
    require(current is not None, 'Unknown mask target. Read the current timeline.', 'edit_conflict')
    require(revision == current['target_revision'], 'Mask changed. Read the current timeline.', 'stale_revision')
    return current['index']


def edit_mask(project, sequence_id, clip, value):
    """Apply one guarded edit, including when saved operations are replayed with a newer --base-revision."""
    fields = ('base_hash', 'action', 'target_id', 'target_revision', 'effect')
    keys(value, fields, fields)
    require(value['base_hash'] == fingerprint(project), 'Project changed since plan-mask. Plan again.', 'stale_revision')
    action, target, revision = value['action'], identifier(value['target_id']), value['target_revision']
    require(action in ('add', 'retry', 'replace'), 'Unknown mask action')
    new = copy.deepcopy(value['effect'])
    keys(new, ('id', 'version', 'mask', 'params'), ('id', 'version', 'mask', 'params'))
    from fc_effects import validate_effects
    validate_effects([new], 'picture')
    mask = new['mask']
    require(not {'target_id', 'revision', 'retained'}.intersection(mask), 'Mask identity and retained outlines are managed by edit_mask')
    if new['id'] in HIDING and not mask.get('outside'):
        key = HIDING[new['id']]
        require(new['params'].get(key, 0) >= (1 if key == 'amount' else 2), 'The hiding effect is too weak')
    targets = mask_targets(project, sequence_id, clip)
    effects = clip.setdefault('effects', [])
    if action == 'add':
        require(revision is None and all(t['target_id'] != target for t in targets), 'Adding needs a fresh mask target', 'edit_conflict')
        mask.update(target_id=target, revision=1)
        effects.append(new)
        return
    index = current_index(targets, target, revision)
    old = effects[index]
    require(same_kind(old, new), 'Effect or inside/outside differs from the selected target', 'edit_conflict')
    if action == 'retry':
        require(retryable(old, new), 'This would change the protected area. Check --add or --replace.', 'edit_conflict')
        if new['id'] in HIDING and not mask.get('outside') and 'rect' in mask:
            retained = [r for r in fixed_rects(old['mask']) if r != mask['rect']]
            if retained:
                mask['retained'] = retained
    mask.update(target_id=target, revision=old['mask'].get('revision', 0) + 1)
    effects[index] = new


def plan_mask(project, sequence_id, clip_id, root, folder, on, effect, params=None, at=0.0, shape='ellipse', feather=None,
              outside=False, follow=True, python=None, sheet=None, *, action='auto', target_id=None, target_revision=None):
    """`on`: 'face' (the largest), 'faces' (everybody) or [x, y, w, h] in shares of the recording as seen `at` seconds into the clip."""
    from fc_effects import catalogue
    seq = next((s for s in project['sequences'] if s['id'] == sequence_id), None)
    require(seq is not None, 'Unknown sequence')
    clip = next((c for lane in ('clips', 'overlays') for c in seq.get(lane, []) if c['id'] == clip_id), None)
    require(clip is not None, f'No clip or overlay {clip_id} in this sequence')
    targets = mask_targets(project, sequence_id, clip)
    require(action in ('auto', 'add', 'retry', 'replace'), 'Unknown mask action')
    if action in ('auto', 'add'):
        require(target_id is None and target_revision is None, 'Choose --retry or --replace to specify a target')
    else:
        identifier(target_id)
        require(isinstance(target_revision, str) and target_revision, 'Supply --target-revision from timeline-read or the last plan')
        current_index(targets, target_id, target_revision)
    require((effect, 1) in catalogue() and catalogue()[(effect, 1)]['domain'] == 'picture', f'Unknown picture effect {effect}: see `effects`')
    asset, fps = project['assets'][clip['asset']], ratio(seq['fps'])
    bare = {k: v for k, v in clip.items() if k not in ('steady', 'effects')}
    hides = effect in HIDING and not outside
    moving = asset['kind'] == 'video' and not clip.get('freeze')
    lost, people, notes = [], None, []
    if on in ('face', 'faces'):
        require(follow or not moving, 'Use --stay only with a marked rectangle. Faces must be followed on video.')
        track = hide_faces if hides and moving else follow_faces
        areas, lost, people = track(root, asset, bare, fps, on == 'faces', python)
        if on == 'faces':
            notes.append('A small, covered or turned-away head can be missed: look at every part of the film where a person may not be recognised')
    else:
        validate_mask({'shape': shape, 'rect': list(on)})
        if hides:
            require(0 <= on[0] < 1 and 0 <= on[1] < 1 and on[0] + on[2] <= 1 and on[1] + on[3] <= 1,
                    'Mark the area to hide inside the recording')
        frame = min(clip['duration'] - 1, max(0, round(at * float(fps))))
        if follow and moving:
            areas, lost = follow_box(root, asset, bare, fps, list(on), frame, python)
        else:
            areas = [[list(on)]] * clip['duration']
    if hides:
        areas = [[[x - .05 * w, y - .05 * h, 1.1 * w, 1.1 * h] for x, y, w, h in rects] for rects in areas]
    feather = (.08 if hides else .35) if feather is None else feather
    mask = {'shape': shape, 'feather': feather, **({'outside': True} if outside else {})}
    # A held video frame can be unfrozen later. Bind its hiding mask to that source moment too.
    tracked = asset['kind'] == 'video' and (follow or on in ('face', 'faces')) and (moving or hides)
    if not tracked and len(areas[0]) == 1 and not lost:
        mask['rect'] = [round(v, 5) for v in areas[0][0]]
    else:
        data = {'schema': 'framecut-mask/1', 'source_hash': asset['sha256'], 'clip': clip_id, 'on': on if isinstance(on, str) else 'marked',
                'lost': lost, 'end': round(float(sum(span_seconds(asset, bare, fps))), 6),
                'at': [round(v, 6) for v in moments(asset, bare, fps)], 'areas': [[[round(v, 5) for v in r] for r in rects] for rects in areas]}
        target = Path(folder).resolve() / f'{clip_id}-{fingerprint(data)[:32]}.json'
        # Bind to the measured bytes, never to whatever happens to be at the cache path.
        digest = hashlib.sha256(canonical(data) + b'\n').hexdigest()
        mask['path'] = {'path': target.relative_to(Path(root).resolve()).as_posix(), 'sha256': digest}
        target = confined(root, mask['path']['path'])
    params = dict(params or {})
    if effect in HIDING and HIDING[effect] not in params:
        largest = max((size_in_film(project, seq, asset, clip, r) for rects in areas for r in rects), default=100)
        limits = catalogue()[(effect, 1)]['parameters'][HIDING[effect]]
        params[HIDING[effect]] = round(min(limits['max'], max(8, largest * (.16 if effect == 'blur' else .2))), 1)
    new = {'id': effect, 'version': 1, 'params': params, 'mask': mask}
    if action == 'auto':
        action, target_id, target_revision = automatic(clip, targets, new)
    if action == 'add':
        target_id = uuid4().hex
    operation = {'op': 'edit_mask', 'sequence': sequence_id, 'id': clip_id,
                 'value': {'base_hash': fingerprint(project), 'action': action, 'target_id': target_id,
                           'target_revision': target_revision, 'effect': new}}
    from fc_core import apply_operations
    candidate, _ = apply_operations(project, [operation])
    if 'path' in mask:
        if not target.exists():
            atomic_json(target, data)
        require(file_hash(target) == digest, 'Existing mask path changed. Use a new folder.', 'stale_source')
    changed = next(s for s in candidate['sequences'] if s['id'] == sequence_id)
    edited = next(c for lane in ('clips', 'overlays') for c in changed.get(lane, []) if c['id'] == clip_id)
    selected = next(t for t in mask_targets(candidate, sequence_id, edited) if t['target_id'] == target_id)
    new = edited['effects'][selected['index']]
    if new['mask'].get('retained'):
        notes.append('Retry keeps the earlier outline too. Use --add for a separate target or --replace to discard earlier coverage.')
    if action == 'replace' and hides:
        notes.append('Replacement releases the previous outline of this target. Check both areas throughout every delivery.')
    seconds = lambda n: round(float(Fraction(n) / fps), 2)
    result = {'schema': 'framecut-mask-plan/1', 'sequence': sequence_id, 'clip': clip_id, 'on': on, 'effect': new,
              'base_revision': project['revision'], 'action': action, **selected,
              'lost': [{'from': seconds(a), 'to': seconds(b + 1)} for a, b in lost], 'notes': notes, 'operations': [operation]}
    if people is not None:
        result['people'] = people
    if lost:
        notes.append('Between "from" and "to" (seconds into the clip) the target was not seen reliably. ' +
                     ('The preview blacks out those frames and final output stops. Split the clip and mark or track again.'
                      if hides else 'Check the guessed positions and split the clip or mark again if needed.'))
    if sheet:
        draw_sheet(project, root, seq, edited, asset, fps, lost, sheet)
    return result


def draw_sheet(project, root, seq, clip, asset, fps, lost, target):
    """Twelve frames of the clip with the effect on, the ones where the thing was not seen first in mind."""
    from PIL import Image, ImageDraw
    from fc_picture import clip_frame
    n = clip['duration']
    chosen = sorted({0, n - 1, *(round((a + b) / 2) for a, b in lost[:5])})
    for k in range(1, 12):
        if len(chosen) < 12 and round(k * (n - 1) / 12) not in chosen:
            chosen.append(round(k * (n - 1) / 12))
    d = next(d for d in project['deliverables'] if d['sequence'] == seq['id'])
    tiles = []
    for frame in sorted(chosen):
        picture = clip_frame(root, asset, clip, d, fps, frame, 120).convert('RGB')
        picture.thumbnail((480, 480))
        ImageDraw.Draw(picture).text((6, 4), f'{float(Fraction(frame) / fps):.2f} s', fill='white', stroke_width=2, stroke_fill='black')
        tiles.append(picture)
    columns = 4 if tiles[0].width < tiles[0].height else 3
    w, h = tiles[0].size
    board = Image.new('RGB', (columns * w, -(-len(tiles) // columns) * h))
    for k, tile in enumerate(tiles):
        board.paste(tile, (k % columns * w, k // columns * h))
    target.parent.mkdir(parents=True, exist_ok=True)
    board.save(target)
