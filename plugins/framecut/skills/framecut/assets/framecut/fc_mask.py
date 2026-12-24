"""An effect in one part of the picture: a face or a number plate made unreadable, one person lit, the surroundings darkened.

A mask belongs to one effect of a clip. Its shape is given in shares of the recording's own picture, so it goes with the picture
through crop, zoom, turning, steadying and every delivery format. A moving mask names a measured file that knows its places by
their time in the source, as steadying does: the clip may be cut, trimmed or split, and a clip that shows other frames is refused
instead of showing what was to be hidden."""
from __future__ import annotations

import json
import math
import sys
import tempfile
from bisect import bisect_left
from fractions import Fraction
from pathlib import Path

from fc_core import FrameCutError, atomic_json, confined, file_hash, fingerprint, keys, number, ratio, read_json, require
from fc_steady import moments

SIDE, LOOKS = 640, 8            # frames are followed at this size; faces are looked for this often a second
HIDING = {'blur': 'amount', 'pixelate': 'block'}
HEAD = (.18, .32, 1.36, 1.5)    # a face box runs from the eyebrows to the chin; the head around it
PLAN = 'Following a thing needs numpy: after the user agrees, `pip install numpy` in a virtual environment and pass its Python with --python'


def validate_mask(mask):
    keys(mask, ('shape', 'rect', 'path', 'feather', 'outside'), ('shape',))
    require(mask['shape'] in ('ellipse', 'box'), 'A mask is an ellipse or a box')
    require(('rect' in mask) != ('path' in mask), 'A mask has either a rect or a followed path')
    if 'rect' in mask:
        require(isinstance(mask['rect'], list) and len(mask['rect']) == 4, 'A mask rect is [x, y, width, height] in shares of the picture')
        for value, low, high in zip(mask['rect'], (-1, -1, .001, .001), (1, 1, 3, 3)):
            number(value, 'mask rect', low, high)
    else:
        keys(mask['path'], ('path', 'sha256'), ('path', 'sha256'))
        require(all(isinstance(v, str) for v in mask['path'].values()), 'Invalid mask path')
    number(mask.get('feather', 0), 'mask feather', 0, 1)
    require(type(mask.get('outside', False)) is bool, 'Mask outside must be boolean')


def masks_of(event):
    return [e['mask'] for e in event.get('effects') or [] if e.get('mask') and e.get('enabled', True)]


def load(root, asset, event, fps, mask):
    """The shapes of a followed mask for every frame of the clip: [[x, y, w, h], ...] each."""
    path = confined(root, mask['path']['path'], True)
    require(file_hash(path) == mask['path']['sha256'], f"The mask of {event['id']} changed: run plan-mask again", 'stale_source')
    data = read_json(path)
    require(data.get('schema') == 'framecut-mask/1' and data['source_hash'] == asset['sha256'], f"The mask of {event['id']} belongs to another recording", 'stale_source')
    known, result = data['at'], []
    near = .75 * max(((b - a) for a, b in zip(known, known[1:])), default=.05)
    for at in moments(asset, event, fps):
        i = bisect_left(known, at)
        i = min((n for n in (i - 1, i) if 0 <= n < len(known)), key=lambda n: abs(known[n] - at))
        require(abs(known[i] - at) <= near, f"{event['id']} now shows frames its mask does not know (at {at:.2f} s of the recording): "
                'run plan-mask again for it, or take the effect off', 'stale_source')
        result.append(data['areas'][i])
    return result


def masked(root, asset, event, fps):
    """The event with the shapes of its followed masks at hand, for the one who draws it."""
    found = {mask['path']['sha256']: load(root, asset, event, fps, mask) for mask in masks_of(event) if 'path' in mask}
    return {**event, '_masks': found} if found else event


def shapes(mask, event, frame):
    return [mask['rect']] if 'rect' in mask else event['_masks'][mask['path']['sha256']][frame]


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


def follow_faces(root, asset, clip, fps, everyone, python, timeout=1800):
    """(shapes per frame, stretches without a sighting, people). The head around every face, or around the largest one."""
    from fc_core import span_seconds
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
    times = [t - begin for t in moments(asset, clip, fps)]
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
            areas[k].append([x - HEAD[0] * w, y - HEAD[1] * h, HEAD[2] * w, HEAD[3] * h])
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


def plan_mask(project, sequence_id, clip_id, root, folder, on, effect, params=None, at=0.0, shape='ellipse', feather=None, outside=False, follow=True, python=None, sheet=None):
    """`on`: 'face' (the largest), 'faces' (everybody) or [x, y, w, h] in shares of the recording as seen `at` seconds into the clip."""
    from fc_effects import catalogue
    seq = next((s for s in project['sequences'] if s['id'] == sequence_id), None)
    require(seq is not None, 'Unknown sequence')
    clip = next((c for lane in ('clips', 'overlays') for c in seq.get(lane, []) if c['id'] == clip_id), None)
    require(clip is not None, f'No clip or overlay {clip_id} in this sequence')
    require((effect, 1) in catalogue() and catalogue()[(effect, 1)]['domain'] == 'picture', f'Unknown picture effect {effect}: see `effects`')
    asset, fps = project['assets'][clip['asset']], ratio(seq['fps'])
    bare = {k: v for k, v in clip.items() if k not in ('steady', 'effects')}
    hides = effect in HIDING and not outside
    moving = asset['kind'] == 'video' and not clip.get('freeze')
    lost, people, notes = [], None, []
    if on in ('face', 'faces'):
        areas, lost, people = follow_faces(root, asset, bare, fps, on == 'faces', python)
        if on == 'faces':
            notes.append('A small, covered or turned-away head can be missed: look at every part of the film where a person may not be recognised')
    else:
        validate_mask({'shape': shape, 'rect': list(on)})
        frame = min(clip['duration'] - 1, max(0, round(at * float(fps))))
        if follow and moving:
            areas, lost = follow_box(root, asset, bare, fps, list(on), frame, python)
        else:
            areas = [[list(on)]] * clip['duration']
    if hides:
        areas = [[[x - .05 * w, y - .05 * h, 1.1 * w, 1.1 * h] for x, y, w, h in rects] for rects in areas]
    feather = (.08 if hides else .35) if feather is None else feather
    mask = {'shape': shape, 'feather': feather, **({'outside': True} if outside else {})}
    if not (follow and moving) and len(areas[0]) == 1:
        mask['rect'] = [round(v, 5) for v in areas[0][0]]
    else:
        data = {'schema': 'framecut-mask/1', 'source_hash': asset['sha256'], 'clip': clip_id, 'on': on if isinstance(on, str) else 'marked',
                'at': [round(v, 6) for v in moments(asset, bare, fps)], 'areas': [[[round(v, 5) for v in r] for r in rects] for rects in areas]}
        target = folder / f'{clip_id}-{fingerprint(data)[:8]}.json'
        folder.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            atomic_json(target, data)
        mask['path'] = {'path': target.resolve().relative_to(Path(root).resolve()).as_posix(), 'sha256': file_hash(target)}
    params = dict(params or {})
    if effect in HIDING and HIDING[effect] not in params:
        largest = max((size_in_film(project, seq, asset, clip, r) for rects in areas for r in rects), default=100)
        limits = catalogue()[(effect, 1)]['parameters'][HIDING[effect]]
        params[HIDING[effect]] = round(min(limits['max'], max(8, largest * (.16 if effect == 'blur' else .2))), 1)
    new = {'id': effect, 'version': 1, 'params': params, 'mask': mask}
    # The same effect with a mask of the same kind (inside or outside) is the earlier try.
    kept = [e for e in clip.get('effects', []) if not (e.get('mask') and e['id'] == effect and bool(e['mask'].get('outside')) == outside)]
    operation = {'op': 'set_effects', 'sequence': sequence_id, 'id': clip_id, 'value': [*kept, new]}
    from fc_core import apply_operations
    apply_operations(project, [operation])
    seconds = lambda n: round(float(Fraction(n) / fps), 2)
    result = {'schema': 'framecut-mask-plan/1', 'sequence': sequence_id, 'clip': clip_id, 'on': on, 'effect': new, 'lost': [{'from': seconds(a), 'to': seconds(b + 1)} for a, b in lost], 'notes': notes, 'operations': [operation]}
    if people is not None:
        result['people'] = people
    if lost:
        notes.append('Between "from" and "to" (seconds into the clip) the thing was not seen and its place is a guess: look there, and split the clip or mark it again if it is wrong')
    if sheet:
        draw_sheet(project, root, seq, {**clip, 'effects': operation['value']}, asset, fps, lost, sheet)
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
    small = {k: v for k, v in d.items() if k != 'framing'}
    tiles = []
    for frame in sorted(chosen):
        picture = clip_frame(root, asset, clip, small, fps, frame, 120).convert('RGB')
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
