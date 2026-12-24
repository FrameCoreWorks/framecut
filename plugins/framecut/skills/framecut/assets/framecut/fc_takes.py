"""Takes of one line compared by what the camera saw: is the face there, sharp, turned away, restless, are its eyes open where the take starts and ends, how much does it smile, and how does it look up close.

Numbers count; the close-ups on the sheet show what no number here knows: a smile that is not meant, a glance at the notes, energy."""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from statistics import median

from fc_core import FrameCutError, require

RATE, MOST = 4.0, 24            # pictures a second of each take, and at most this many
SIDE = 1280                     # large enough to tell a face in focus from one that is not
CLOSE = 8                       # close-ups a take, first and last picture included
SOFTER = .7                     # this share of the sharpest take's detail is visibly softer
AWAY = .2                       # nose this much further off the middle than usual in these takes: looking elsewhere
RESTLESS = 1.8                  # this many times the calmest take's movement
DARKER = 18                     # of 255 on the face


def _span(item, project, asset_id):
    """`s004`, `s004-s006`, `12.5-16` (seconds), each optionally after `asset:`."""
    from fc_speech import read_speech
    name, _, what = item.rpartition(':')
    name = name or asset_id
    asset = project['assets'].get(name)
    require(asset is not None and asset['kind'] == 'video', f'{item}: takes are compared on a video asset')
    first, _, last = what.partition('-')
    if first.startswith('s') and first[1:].isdigit():
        lines = {s['id']: s for s in read_speech(project['analyses'].get(name, {}))['sentences']}
        require(first in lines and (last or first) in lines, f'{item}: no such line in read-speech')
        start, end = lines[first]['start'], lines[last or first]['end']
    else:
        try:
            start, end = float(first), float(last)
        except ValueError:
            raise FrameCutError('invalid_input', f'{item}: use a line (s004), lines (s004-s006) or seconds (12.5-16)') from None
    require(0 <= start < end and math.isfinite(end), f'{item}: the end must come after the start')
    return {'take': item, 'asset': name, 'in': round(start, 3), 'out': round(end, 3)}


def _detail(picture, box):
    """How much fine detail the middle of a face holds, against its own contrast; one size for every face."""
    from PIL import ImageChops, ImageFilter, ImageStat
    x, y, w, h = box
    face = picture.crop((round((x + .15 * w) * picture.width), round((y + .2 * h) * picture.height), round((x + .85 * w) * picture.width), round((y + .9 * h) * picture.height))).convert('L')
    face = face.resize((96, 96))
    fine = ImageStat.Stat(ImageChops.difference(face, face.filter(ImageFilter.GaussianBlur(1.5)))).mean[0]
    whole = ImageStat.Stat(face)
    return fine / max(4.0, whole.stddev[0]), whole.mean[0]


def _measure(looks):
    """What one take shows: looks = [(seconds, picture, faces)]."""
    main = []
    for at, picture, faces in looks:
        if faces:
            last = main[-1][2]['eyes'] if main else None
            one = min(faces, key=lambda f: math.dist(f['eyes'], last)) if last else faces[0]
            main.append((at, picture, one))
    row = {'face_seen': round(len(main) / len(looks), 2)}
    if not main:
        return row, []
    measured = [_detail(p, f['box']) for _, p, f in main]
    steps = [math.dist(a[2]['eyes'], b[2]['eyes']) / b[2]['box'][2] for a, b in zip(main, main[1:])]
    row.update(detail=median(d for d, _ in measured), light=round(median(light for _, light in measured)), turned=[f['turned'] for _, _, f in main],
               smile=round(median(f['smile'] for _, _, f in main), 2), shut=[f['shut'] if faces else None for (_, _, faces), f in ((looks[0], main[0][2]), (looks[-1], main[-1][2]))],
               moves=round(sum(steps) / len(steps), 3) if steps else 0.0,
               cut_off=sum(f['box'][0] < .004 or f['box'][1] < .004 or f['box'][0] + f['box'][2] > .996 or f['box'][1] + f['box'][3] > .996 for _, _, f in main) / len(main) > .2)
    return row, main


def compare_takes(project, asset_id, root, chosen=None, sheet=None, timeout=600, python=None):
    from fc_expression import look_closer
    from fc_faces import find_faces, source_pictures
    from fc_speech import read_speech
    if chosen:
        groups = [[_span(item, project, asset_id) for item in chosen]]
    else:
        reading = read_speech(project['analyses'].get(asset_id, {}))
        groups = [[_span(s, project, asset_id) for s in t['sentences']] for t in reading['takes']]
        require(groups, 'read-speech found no line said twice here: name the pieces to compare with --takes')
    rows = [r for g in groups for r in g]
    require(len(rows) <= 40, 'More than 40 takes: compare them in parts with --takes')

    def look(row):
        length = row['out'] - row['in']
        return source_pictures(root, project['assets'][row['asset']], row['in'], length, min(RATE, MOST / length) if length * RATE >= 2 else 2 / length, SIDE, timeout)
    with ThreadPoolExecutor(3) as pool:
        seen = list(pool.map(look, rows))
    require(all(seen), 'A take lies outside its recording')
    flat = [p for pictures in seen for _, p in pictures]
    found = find_faces(flat, python, timeout)
    for in_picture, read in zip(found, look_closer(flat, found, python, timeout)):
        for one, more in zip(in_picture, read):
            one.update(more)
    faces = iter(found)
    kept = {}
    for row, pictures in zip(rows, seen):
        measured, main = _measure([(at, p, next(faces)) for at, p in pictures])
        row.update(measured)
        kept[id(row)] = (pictures, main)
    for group in groups:
        with_face = [r for r in group if 'detail' in r]
        if not with_face:
            for r in group:
                r['notes'] = ['no face found']
            continue
        sharpest, usual = max(r['detail'] for r in with_face), median(t for r in with_face for t in r['turned'])
        calmest, light = min(r['moves'] for r in with_face), median(r['light'] for r in with_face)
        for r in group:
            r['notes'] = notes = []
            if 'detail' not in r:
                notes.append('no face found')
                continue
            r['sharpness'] = round(r.pop('detail') / sharpest, 2)
            turned = r.pop('turned')
            r['looks_away'] = round(sum(abs(t - usual) > AWAY for t in turned) / len(turned), 2)
            if r['face_seen'] < .9: notes.append(f"face missing in {round(100 * (1 - r['face_seen']))}% of the pictures")
            if r['sharpness'] < SOFTER: notes.append('the face is softer than in the sharpest take')
            if r['looks_away'] >= .2: notes.append(f"looks elsewhere in {round(100 * r['looks_away'])}% of the pictures")
            for end, shut in zip(('first', 'last'), r.pop('shut')):
                if shut: notes.append(f'the eyes are closed on the {end} picture')
            if len(with_face) > 1 and r['moves'] > max(.08, RESTLESS * calmest): notes.append('the head moves much more than in the calmest take')
            if abs(r['light'] - light) > DARKER: notes.append('the face is ' + ('darker' if r['light'] < light else 'brighter') + ' than in the others')
            if r.pop('cut_off'): notes.append('the face touches the edge of the frame')
    if sheet:
        draw(groups, kept, sheet)
    return {'schema': 'framecut-takes/1', 'groups': groups,
            'reading': 'Counted on pictures, compared only inside one group. An empty `notes` means nothing was found, not that the take is good. `smile` (0 to 1) is a shape of the mouth, not a mood. '
                       'Open the sheet: whether the expression fits the line, and its energy, are only visible there. Then listen; a warm take with a flaw usually beats a clean flat one.'}


def draw(groups, kept, path):
    """A row a take: the face up close from its first picture to its last."""
    from PIL import Image, ImageDraw
    cell, line = 168, 20
    rows = [r for g in groups for r in g]
    page = Image.new('RGB', (CLOSE * (cell + 2), len(rows) * (cell + line + 4) + 12 * len(groups)), '#1b1b1b')
    pen, top = ImageDraw.Draw(page), 0
    for group in groups:
        for row in group:
            pictures, main = kept[id(row)]
            by_time = {at: f for at, _, f in main}
            pen.text((4, top + 4), f"{row['take']}  {row['in']:.1f}-{row['out']:.1f} s   " + ('; '.join(row['notes']) or 'nothing found'), fill='#ff8a5a' if row['notes'] else '#dddddd')
            wide = median(max(f['box'][2] * p.width, f['box'][3] * p.height) for _, p, f in main) * 1.45 if main else None
            picks = sorted({round(i * (len(pictures) - 1) / (CLOSE - 1)) for i in range(CLOSE)})
            for k, n in enumerate(picks):
                at, picture = pictures[n]
                f = by_time.get(at)
                if f:
                    x, y = (f['box'][0] + f['box'][2] / 2) * picture.width, (f['box'][1] + f['box'][3] / 2) * picture.height
                    view = picture.crop(tuple(round(v) for v in (x - wide / 2, y - wide / 2, x + wide / 2, y + wide / 2))).resize((cell, cell))
                else:
                    view = Image.new('RGB', (cell, cell), '#333333')
                    small = picture.copy()
                    small.thumbnail((cell, cell))
                    view.paste(small, (0, (cell - small.height) // 2))
                page.paste(view, (k * (cell + 2), top + line))
                pen.text((k * (cell + 2) + 4, top + line + 3), f"{row['in'] + at:.2f}", fill='#ffffff', stroke_width=1, stroke_fill='#000000')
            top += cell + line + 4
        top += 12
    page.save(path, quality=90)
