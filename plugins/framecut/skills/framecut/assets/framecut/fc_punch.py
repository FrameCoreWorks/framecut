"""Cover the cuts inside one take: where a speaker jumps, the next piece comes closer, with the eyes where the viewer already looks.

Only the framing of one deliverable changes. The pieces, their timing and the master edit stay as they are."""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor

from fc_core import event_start, number, ratio, require, span_seconds

CLOSER = 1.22           # how much closer the second size is; under about 1.15 it reads as a mistake
LEAST = 1.15
SOFT = 1.3              # a picture enlarged beyond this against its own pixels looks soft next to the wide one
FULL = .8               # the widest a face may get, as a share of the frame
SIZE_ALIKE = 1.15       # faces within this ratio, and within PLACE_ALIKE face widths, are the same shot to a viewer
PLACE_ALIKE = .8
LOOKS, MOST_LOOKS = 4.0, 80


def _covered(seq, frame):
    """A picture laid over the whole frame hides the join under it."""
    for e in seq.get('overlays', []):
        start = event_start(e, seq)
        if e.get('alpha') != 'straight' and start < frame < start + e['duration'] and e['rect'][2] * e['rect'][3] > .9:
            return e['id']
    return None


def _inside(face, crop):
    """A face of the source seen through a crop: box and eyes as shares of the crop."""
    x, y, w, h = crop
    bx, by, bw, bh = face['box']
    return {'box': [(bx - x) / w, (by - y) / h, bw / w, bh / h], 'eyes': [(face['eyes'][0] - x) / w, (face['eyes'][1] - y) / h]}


def visible(picture_shape, crop, shape):
    """What of an authored crop a `cover` frame of this shape shows."""
    x, y, w, h = crop
    have = picture_shape * w / h
    if have > shape:
        kept = w * shape / have
        return [x + (w - kept) / 2, y, kept, h]
    kept = h * have / shape
    return [x, y + (h - kept) / 2, w, kept]


def closer(crop, track, factor, spot):
    """The crop made `factor` times closer, with the first eyes on `spot` (shares of the frame) and the head inside throughout."""
    w, h = crop[2] / factor, crop[3] / factor
    faces = [f for _, f in track]
    eyes = faces[0]['eyes']
    place = []
    for side, size, low, whole in ((0, w, crop[0], crop[2]), (1, h, crop[1], crop[3])):
        at = eyes[side] - spot[side] * size
        ends = [(f['box'][side], f['box'][side] + f['box'][side + 2]) for f in faces]
        above = .25 * faces[0]['box'][3] if side else .1 * faces[0]['box'][2]             # hair, ears
        first, last = min(a for a, _ in ends) - above, max(b for _, b in ends) + (0 if side else above)
        if last - first <= size:
            at = min(max(at, last - size), first)
        place.append(min(max(at, low), low + whole - size))
    return [round(v, 5) for v in (*place, w, h)]


def plan_punch_in(project, deliverable_id, root, size=CLOSER, tight=None, sheet=None, timeout=600, python=None):
    from fc_craft import JUMP, View
    from fc_faces import find_faces, people, source_pictures
    from fc_picture import effective_event, geometry
    d = next((d for d in project['deliverables'] if d['id'] == deliverable_id), None)
    require(d is not None, 'Unknown deliverable')
    seq = next(s for s in project['sequences'] if s['id'] == d['sequence'])
    size = number(size, '--size', LEAST, 2)
    fps, assets = ratio(seq['fps']), project['assets']
    clips = sorted(seq['clips'], key=lambda c: c['start'])
    require(tight is None or set(tight) <= {c['id'] for c in clips}, 'Unknown clip ID in --tight')

    def look(clip):
        start, length = span_seconds(assets[clip['asset']], clip, fps)
        found = source_pictures(root, assets[clip['asset']], start, length, min(LOOKS, MOST_LOOKS / max(.1, float(length))), timeout=timeout)
        return found[:1] if clip.get('freeze') else found
    with ThreadPoolExecutor(3) as pool:
        seen = list(pool.map(look, clips))
    faces = iter(find_faces([p for pictures in seen for _, p in pictures], python, timeout))
    tracks, ends = {}, {}
    for clip, pictures in zip(clips, seen):
        ends[clip['id']] = pictures[0][1], pictures[-1][1]
        crowd = people([(at, next(faces)) for at, _ in pictures])
        tracks[clip['id']] = crowd[0]['at'] if crowd else None

    crops, fixed = {}, {}
    for clip in clips:
        event = effective_event(clip, d)
        moving = [k for k in ('x', 'y', 'scale', 'zoom', 'pan_x', 'pan_y', 'rotation') if event['keyframes'].get(k)]
        w, h = geometry(assets[clip['asset']])
        shown = event.get('fit', d.get('fit', 'contain')) == 'cover' or abs(w * event.get('crop', [0, 0, 1, 1])[2] / (h * event.get('crop', [0, 0, 1, 1])[3]) - d['width'] / d['height']) < .02
        if moving or not shown:
            fixed[clip['id']] = 'It already moves inside the frame.' if moving else 'It is kept whole inside the frame, with bars or a background.'
        crops[clip['id']] = visible(w / h, event.get('crop', [0, 0, 1, 1]), d['width'] / d['height'])

    framing, joins, near = dict(d.get('framing', {})), [], {}
    for before, after in zip(clips, clips[1:]):
        a, b, at = before['id'], after['id'], after['start']
        if after.get('transition') or before['start'] + before['duration'] != at or not tracks[a] or not tracks[b]:
            continue
        # Measured without this plan: two pieces of one size are one shot, whichever of them has come closer meanwhile.
        one, two = _inside(tracks[a][-1][1], crops[a]), _inside(tracks[b][0][1], crops[b])
        if not 1 / SIZE_ALIKE < two['box'][3] / one['box'][3] < SIZE_ALIKE or math.dist(one['eyes'], two['eyes']) > PLACE_ALIKE * one['box'][2]:
            continue
        if before['asset'] != after['asset'] and View(ends[a][1]).unlike(View(ends[b][0])) > JUMP:
            continue                                    # another person or another place, framed alike
        join = {'from': a, 'to': b, 'seconds': round(float(at / fps), 2)}
        joins.append(join)
        over = _covered(seq, at)
        if over:
            join['covered_by'] = over
            continue
        if (b in tight if tight is not None else a not in near) is False:
            if a in near:
                join['change'] = 'back to the wider size'
            else:
                join['look'] = 'Both sides are wide, so this cut still jumps: name one of them in --tight or lay a picture over it.'
            continue
        if b in fixed:
            join['look'] = f'{fixed[b]} Change its framing by hand, or lay a picture over the cut.'
            continue
        widest = max(f['box'][2] for _, f in tracks[b]) / crops[b][2]
        factor = min(size, FULL / widest)
        if factor < LEAST:
            join['look'] = 'The face already fills the frame: lay a picture over this cut, or make the jumps a style used throughout.'
            continue
        shown = _inside(tracks[a][-1][1], near.get(a, crops[a]))['eyes']
        crop = near[b] = closer(crops[b], tracks[b], factor, shown)
        framing[b] = {**framing.get(b, {}), 'fit': 'cover', 'crop': crop}
        join.update(change=f'{factor:.2f} times closer', eyes_move=round(math.dist(_inside(tracks[b][0][1], crop)['eyes'], shown), 3))
        enlarged = d['width'] / (crop[2] * geometry(assets[after['asset']])[0])
        if a in near:
            join['look'] = 'Both sides are close, so this cut still jumps: take one of them out of --tight.'
        elif enlarged > SOFT:
            join['look'] = f'The picture is enlarged {enlarged:.1f} times here: check on the sheet that it is not visibly softer than the shot before.'
    if sheet and joins:
        draw(project, root, seq, d, {**d, 'framing': framing}, joins, sheet, timeout)
    still = sum('change' not in j and 'covered_by' not in j for j in joins)
    return {'schema': 'framecut-punch-in/1', 'deliverable': deliverable_id, 'jumps': len(joins), 'still_open': still, 'joins': joins,
            'without_a_face': [name for name, track in tracks.items() if not track],
            'operations': [{'op': 'set_framing', 'sequence': seq['id'], 'value': {'deliverable': deliverable_id, 'framing': framing}}] if near else [],
            'reading': 'A cut where the same face stands on both sides at the same size and place. `eyes_move` is how far the eyes travel over the cut, in frame widths; under .05 the viewer keeps looking where they looked. '
                       'Coming closer is emphasis: put it on the line that matters, with --tight CLIP for each piece, rather than on every second one. A picture of what is being said covers a cut better than any crop.'}


def draw(project, root, seq, old, new, joins, path, timeout):
    """Each join twice: as it jumps now, and with the new size."""
    from PIL import Image, ImageDraw
    from fc_picture import clip_frame
    clips = {c['id']: c for c in seq['clips']}
    small = 300 / max(old['width'], old['height'])
    size = {'width': max(2, round(old['width'] * small)), 'height': max(2, round(old['height'] * small))}
    fps = ratio(seq['fps'])

    def one(job):
        delivery, clip, frame = job
        return clip_frame(root, project['assets'][clip['asset']], clip, {**delivery, **size}, fps, frame, timeout).convert('RGB')
    shown = joins[:40]
    jobs = [(delivery, clips[name], clips[name]['duration'] - 1 if name == j['from'] else 0) for j in shown for delivery in (old, new) for name in (j['from'], j['to'])]
    with ThreadPoolExecutor(3) as pool:
        pictures = list(pool.map(one, jobs))
    w, h = size['width'], size['height']
    cell, columns = 4 * w + 30, 1 if w > h else 2
    page = Image.new('RGB', (columns * cell, -(-len(shown) // columns) * (h + 28)), '#1b1b1b')
    pen = ImageDraw.Draw(page)
    for n, join in enumerate(shown):
        left, top = n % columns * cell, n // columns * (h + 28)
        for k, picture in enumerate(pictures[4 * n:4 * n + 4]):
            page.paste(picture, (left + k * (w + 2) + (12 if k > 1 else 0), top + 22))
        what = join.get('change') or ('covered' if 'covered_by' in join else 'STILL JUMPS')
        pen.text((left + 4, top + 6), f"{join['seconds']:.2f} s  {join['from']} > {join['to']}   now | planned: {what}" + ('  LOOK' if 'look' in join else ''), fill='#ff8a5a' if 'look' in join else '#dddddd')
    page.save(path, quality=90)
