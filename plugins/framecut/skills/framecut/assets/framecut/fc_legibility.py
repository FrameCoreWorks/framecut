"""How well what is written on the picture stands out from the picture behind it, measured on composed frames of the plan."""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor

from fc_core import confined_output, event_start, ratio, require
from fc_media import ass_events

INK = 185               # opacity from which a pixel counts as the drawn shape, not its shadow or a fading edge
WANTED = 3.0            # contrast ratio under which a letter and what is beside it look alike (WCAG's minimum for large text)
LOST_SHARE = .4         # share of a piece that may be lost before it is reported
OUTLINED = .2           # a letter with its own outline or two tones carries its contrast with it
BINS = 32
CELLS = 48              # the picture's height in grid cells: pieces of ink closer than a cell are read as one piece
MOST_FRAMES = 80
PICTURE_BYTES = 96 * 1024 ** 2   # target for the finished pictures, backgrounds and layer masks waiting for face detection
WRITTEN = 'captions and titles'
ON_FACE = .03           # share of a face, brows to lip, that writing may touch before the face is called covered
CHECKED_FACE = .06      # a face shorter than this share of the picture carries no expression to protect


def _scale():
    """Tone to 0..255 so that equal steps are equal contrast ratios; black to white is 21:1."""
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in (i / 255 for i in range(256))]
    return [round(255 * math.log((y + .05) / .05) / math.log(21)) for y in linear]


def _ratio(step):
    return round(21 ** (step / 255), 1)


def _alike(first, second):
    """Of all pairs of one tone from each side: the share that looks alike, and the pairs by distance."""
    apart, whole = [0] * BINS, sum(first) * sum(second)
    for a, m in enumerate(first):
        if m:
            for b, n in enumerate(second):
                apart[abs(a - b)] += m * n
    near = math.log(WANTED) / math.log(21) * BINS
    return sum(n for step, n in enumerate(apart) if step < near) / whole, apart


def _tones(picture, mask):
    counts = picture.histogram(mask)
    return [sum(counts[i:i + 256 // BINS]) for i in range(0, 256, 256 // BINS)]


def _across_edge(tone, ink, part, reach):
    """A dark outline can fall in the next cell. Follow only connected ink across the edge."""
    from PIL import Image, ImageChops, ImageFilter
    x, y, r, b = part
    area = (x - reach, y - reach, r + reach, b + reach)
    nearby, shades = ink.crop(area), tone.crop(area)
    possible = _tones(shades, nearby)
    if _alike(possible, possible)[0] == 1:
        return False
    joined = Image.new('L', nearby.size)
    joined.paste(ink.crop(part), (reach, reach))
    for _ in range(reach):
        joined = ImageChops.darker(nearby, joined.filter(ImageFilter.MaxFilter(3)))
    drawn = _tones(shades, joined)
    return 1 - _alike(drawn, drawn)[0] >= OUTLINED


def weak_places(picture, alpha, covered=None):
    """Where what is written looks like what is right beside it: box in pixels, middle contrast and the share that is lost. Second value: cells measured."""
    from PIL import Image, ImageChops, ImageFilter
    width, height = picture.size
    ink = alpha.point([255 * (a >= INK) for a in range(256)])
    if covered:
        ink = ImageChops.subtract(ink, covered)
    box = ink.getbbox()
    if not box:
        return [], 0
    reach = max(3, round(min(width, height) * .006))
    box = (max(0, box[0] - 2 * reach), max(0, box[1] - 2 * reach), min(width, box[2] + 2 * reach), min(height, box[3] + 2 * reach))
    ink = ink.crop(box)
    tone = picture.crop(box).convert('RGB').convert('L', (.2126, .7152, .0722, 0)).point(_scale())
    wide = close = ink.filter(ImageFilter.MaxFilter(3))      # the softened rim of a letter belongs to neither side
    for _ in range(reach):
        wide = wide.filter(ImageFilter.MaxFilter(3))
    beside = ImageChops.subtract(wide, close)
    if covered:
        beside = ImageChops.subtract(beside, covered.crop(box))
    cell = max(4, round(height / CELLS))
    weak, measured = {}, 0
    for y in range(0, tone.height, cell):
        for x in range(0, tone.width, cell):
            part = (x, y, min(tone.width, x + cell), min(tone.height, y + cell))
            here = tone.crop(part)
            drawn, around_it = (_tones(here, mask.crop(part)) for mask in (ink, beside))
            size = sum(drawn)
            if size < cell * cell * .02 or not sum(around_it):
                continue                                     # a few stray pixels, or the inside of a large shape
            measured += 1
            share, apart = _alike(drawn, around_it)
            if share > LOST_SHARE and 1 - _alike(drawn, drawn)[0] < OUTLINED and not _across_edge(tone, ink, part, reach):
                weak[x // cell, y // cell] = (size, share, [n * size / sum(apart) for n in apart])
    found = []
    while weak:
        todo, group = [weak.popitem()], []
        while todo:
            (x, y), value = todo.pop()
            group.append((x, y, value))
            near = [(x + i, y + j) for i in (-1, 0, 1) for j in (-1, 0, 1) if (x + i, y + j) in weak]
            todo += [(place, weak.pop(place)) for place in near]
        if len(group) < 2:
            continue                                         # one letter over a bright spot is still read from its neighbours
        amount = sum(v[0] for _, _, v in group)
        spread = [sum(v[2][n] for _, _, v in group) for n in range(BINS)]
        middle = next(n for n in range(BINS) if sum(spread[:n + 1]) * 2 >= amount * .999)
        area = (min(x for x, _, _ in group) * cell, min(y for _, y, _ in group) * cell, (max(x for x, _, _ in group) + 1) * cell, (max(y for _, y, _ in group) + 1) * cell)
        inner = ink.crop(area).getbbox()
        found.append({'box': (box[0] + area[0] + inner[0], box[1] + area[1] + inner[1], box[0] + area[0] + inner[2], box[1] + area[1] + inner[3]),
                      'contrast': _ratio((middle + .5) * 256 / BINS), 'lost': round(sum(v[0] * v[1] for _, _, v in group) / amount, 2)})
    return found, measured


def moments(seq, plan):
    """One frame inside every stretch in which neither the shot nor anything written on it changes; the longest stretches first when there are too many."""
    marks = {0, seq['duration']}
    for clip in seq['clips']:
        marks |= {clip['start'], clip['start'] + clip.get('transition', 0), clip['start'] + clip['duration']}
    written = [(event_start(e, seq), e['duration']) for e in seq.get('texts', [])]
    if seq.get('captions', {}).get('enabled') and plan['deliverable'].get('captions', True):
        from fc_captions import cue_end
        written += [(g[0]['start'], cue_end(g) - g[0]['start']) for g in plan['captions']['groups']]
    backgrounds = []
    for overlay in seq.get('overlays', []):
        # Opaque inserts change the picture under the letters. Only straight alpha provides a mask to measure.
        spans = written if overlay.get('alpha') == 'straight' else backgrounds
        spans.append((event_start(overlay, seq), overlay['duration']))
    for start, duration in written + backgrounds:
        # The quarter points catch a picture that moves under a title standing still.
        marks |= {start, start + duration // 4, start + 3 * duration // 4, start + duration}
    marks = sorted(m for m in marks if 0 <= m <= seq['duration'])
    spans = sorted(((b - a, a) for a, b in zip(marks, marks[1:]) if any(s <= (a + b) // 2 < s + d for s, d in written)), reverse=True)
    return sorted(start + length // 2 for length, start in spans[:MOST_FRAMES]), max(0, len(spans) - MOST_FRAMES)


def look(project, root, plan, frame, timeout):
    """The finished frame, the opacity of each written layer, and the picture without writing for face detection."""
    from PIL import Image, ImageChops
    from fc_board import add_writing, picture_layers
    picture, layers, bare = picture_layers(project, root, plan, frame, timeout, measure=True)
    if ass_events(plan['ass']):
        tests = [picture, Image.new('RGB', picture.size, 'black'), Image.new('RGB', picture.size, 'white')]
        picture, black, white = add_writing(root, plan, frame, timeout, tests)
        layers[WRITTEN] = ImageChops.invert(ImageChops.subtract(white.getchannel('G'), black.getchannel('G')))
    return picture, layers, bare


def on_faces(alpha, faces):
    """What a layer covers of each face under it, from the brows to the lower lip: (box of the face in pixels, share of that part)."""
    ink = alpha.point([255 * (a >= INK // 2) for a in range(256)])
    size, found = alpha.size * 2, []
    for face in faces:
        x, y, w, h = face['box']
        part = x, min(face['eyes'][1], face['mouth'][1]) - .12 * h, x + w, max(face['eyes'][1], face['mouth'][1]) + .1 * h
        part = [max(0, min(side, round(v * side))) for v, side in zip(part, size)]
        if h < CHECKED_FACE or part[2] <= part[0] or part[3] <= part[1]:
            continue
        share = ink.crop(part).histogram()[255] / ((part[2] - part[0]) * (part[3] - part[1]))
        if share > ON_FACE:
            found.append((tuple(round(v * side) for v, side in zip((x, y, x + w, y + h), size)), round(share, 2)))
    return found


def check_legibility(project, root, deliverable, sheet=None, timeout=600, python=None):
    from fc_core import FrameCutError
    from fc_faces import find_faces
    from PIL import ImageChops
    from fc_render import compile_project
    plan = compile_project(project, root, deliverable)
    seq, d = plan['sequence'], plan['deliverable']
    fps = ratio(seq['fps'])
    frames, skipped = moments(seq, plan)
    require(frames, 'Nothing is written on this picture: no captions, titles or transparent overlays')
    seen, cells, limitations, covered = [], 0, [], []

    def sample(picture, box):
        if sheet:
            view = picture.crop(around(box, picture.size))
            view.thumbnail((640, 360))
            return view

    def one(frame):
        picture, layers, bare = look(project, root, plan, frame, timeout)
        result, count = [], 0
        for name, alpha in layers.items():
            above = list(layers.values())[list(layers).index(name) + 1:]
            covered = None                                   # what a later layer draws over this one is that layer's business
            for other in above:
                other = other.point([255 * (a > 25) for a in range(256)])
                covered = ImageChops.lighter(covered, other) if covered else other
            places, cells = weak_places(picture, alpha, covered)
            count += cells
            result += [(frame, name, place, sample(picture, place['box'])) for place in places]
        return result, count, (frame, picture, layers, bare)

    def check_faces(composed):
        if limitations:
            return
        try:
            detected = find_faces([c[3] for c in composed], python, timeout)
        except FrameCutError as error:
            if error.code != 'missing_capability':
                raise
            limitations.append(f'Whether writing covers a face was not checked. {error}')
            return
        for (frame, picture, layers, _), faces in zip(composed, detected):
            for name, alpha in layers.items():
                for box, share in on_faces(alpha, faces):
                    covered.append((frame, name, box, share, sample(picture, box)))

    # Pillow stores RGB in four bytes per pixel. Limit the submitted work too, since pool.map can queue all results.
    transparent = [(event_start(e, seq), e['duration']) for e in seq.get('overlays', []) if e.get('alpha') == 'straight']
    masks = int(ass_events(plan['ass'])) + max(sum(start <= f < start + duration for start, duration in transparent) for f in frames)
    batch = max(1, PICTURE_BYTES // (d['width'] * d['height'] * (8 + masks)))
    with ThreadPoolExecutor(min(3, batch)) as pool:
        for start in range(0, len(frames), batch):
            composed = []
            for found, count, parts in pool.map(one, frames[start:start + batch]):
                seen.extend(found)
                cells += count
                composed.append(parts)
            check_faces(composed)
            del parts, composed
    findings, views = [], []
    for frame, name, piece, view in seen:
        box = [round(v / s, 3) for v, s in zip(piece['box'], (d['width'], d['height']) * 2)]
        same = next((f for f in findings if f['layer'] == name and near(f['box'], box)), None)
        at = round(float(frame / fps), 2)
        if same:
            same['at_seconds'] = sorted({*same['at_seconds'], at})
            if piece['lost'] <= same['share_lost']:
                continue
            same.update(box=box, contrast=piece['contrast'], share_lost=piece['lost'])
            views[findings.index(same)] = (at, name, piece, view)
            continue
        findings.append({'layer': name, 'at_seconds': [at], 'box': box, 'contrast': piece['contrast'], 'share_lost': piece['lost']})
        views.append((at, name, piece, view))
    for frame, name, box, share, crop in covered:
        at = round(float(frame / fps), 2)
        same = next((f for f in findings if f.get('covers') and f['layer'] == name), None)
        if same:
            same['at_seconds'].append(at)
            if share <= same['share_covered']:
                continue
            same['share_covered'] = share
        else:
            findings.append({'layer': name, 'at_seconds': [at], 'covers': 'a face', 'share_covered': share, 'box': [round(v / s, 3) for v, s in zip(box, (d['width'], d['height']) * 2)]})
        view = (at, name, {'covers': 'a face'}, crop)
        if same:
            views[findings.index(same)] = view
        else:
            views.append(view)
    if sheet and views:
        draw(views, sheet)
    return {'schema': 'framecut-legibility/1', 'sequence': seq['id'], 'deliverable': deliverable, 'frames_measured': len(frames), 'frames_left_out': skipped,
            'places_measured': cells, 'findings': findings, 'sheet_drawn': bool(sheet and views), 'limitations': limitations,
            'reading': f'A place is reported when more than {round(LOST_SHARE * 100)}% of what is written there stands out by less than {WANTED:g}:1 from what is right beside it, shadow included; a letter with its own outline counts as readable. '
                       'Words on their own opaque plate are measured only at the edge of the plate. A finding with `covers` is writing across somebody\'s eyes, nose or mouth: move it, make it smaller or change the crop. It does not know what else is important in the picture: look at the frames.'}


def near(a, b):
    """The same place, or one that touches it: a reader fixes them together."""
    return a[0] < b[2] + .02 and b[0] < a[2] + .02 and a[1] < b[3] + .02 and b[1] < a[3] + .02


def around(box, size):
    margin = max(size[0] // 8, (box[3] - box[1]) // 2)
    return max(0, box[0] - margin), max(0, box[1] - margin), min(size[0], box[2] + margin), min(size[1], box[3] + margin)


def draw(views, path, width=640):
    from PIL import Image, ImageDraw
    from fc_picture import pillow
    pillow()
    cells = []
    for at, name, piece, view in views[:24]:
        view = view.convert('RGB')
        view.thumbnail((width, 360))
        cell = Image.new('RGB', (width, view.height + 34), '#202020')
        cell.paste(view, (0, 34))
        ImageDraw.Draw(cell).text((8, 10), f'{at:.2f} s   {name}   ' + (f'covers {piece["covers"]}' if 'covers' in piece else f'{piece["contrast"]}:1   {round(piece["lost"] * 100)}% lost'), fill='#ffffff')
        cells.append(cell)
    columns = [cells[0::2], cells[1::2]]
    sheet = Image.new('RGB', (width * 2 + 12, max(sum(c.height + 12 for c in column) for column in columns)), '#000000')
    for x, column in zip((0, width + 12), columns):
        y = 0
        for cell in column:
            sheet.paste(cell, (x, y))
            y += cell.height + 12
    sheet.save(path, quality=90)
