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
WRITTEN = 'captions and titles'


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
            drawn, around_it = [[sum(counts[i:i + 256 // BINS]) for i in range(0, 256, 256 // BINS)]
                                for counts in (here.histogram(mask.crop(part)) for mask in (ink, beside))]
            size = sum(drawn)
            if size < cell * cell * .02 or not sum(around_it):
                continue                                     # a few stray pixels, or the inside of a large shape
            measured += 1
            share, apart = _alike(drawn, around_it)
            if share > LOST_SHARE and 1 - _alike(drawn, drawn)[0] < OUTLINED:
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
    written = [(event_start(e, seq), e['duration']) for e in seq.get('overlays', []) + seq.get('texts', [])]
    written += [(g[0]['start'], g[-1]['end'] - g[0]['start']) for g in plan['captions']['groups']]
    for start, duration in written:
        # The quarter points catch a picture that moves under a title standing still.
        marks |= {start, start + duration // 4, start + 3 * duration // 4, start + duration}
    marks = sorted(m for m in marks if 0 <= m <= seq['duration'])
    spans = sorted(((b - a, a) for a, b in zip(marks, marks[1:]) if any(s <= (a + b) // 2 < s + d for s, d in written)), reverse=True)
    return sorted(start + length // 2 for length, start in spans[:MOST_FRAMES]), max(0, len(spans) - MOST_FRAMES)


def look(project, root, plan, frame, timeout):
    """The finished frame and the opacity of every layer written on it, by layer ID."""
    from PIL import Image, ImageChops
    from fc_picture import clip_frame
    from fc_board import composed_frame
    seq, d = plan['sequence'], plan['deliverable']
    layers = {}
    for event in seq.get('overlays', []):
        start = event_start(event, seq)
        if event.get('alpha') != 'straight' or not start <= frame < start + event['duration']:
            continue
        size = {'width': max(2, round(d['width'] * event['rect'][2] / 2) * 2), 'height': max(2, round(d['height'] * event['rect'][3] / 2) * 2)}
        layer = clip_frame(root, project['assets'][event['asset']], event, {**d, **size}, ratio(seq['fps']), frame - start, timeout, True)
        whole = Image.new('L', (d['width'], d['height']))
        whole.paste(layer.getchannel('A'), (round(d['width'] * event['rect'][0]), round(d['height'] * event['rect'][1])))
        layers[event['id']] = whole
    if ass_events(plan['ass']):
        on = [composed_frame(project, root, {**plan, 'sequence': {**seq, 'clips': [], 'overlays': [], 'background': c}}, frame, timeout).getchannel('G')
              for c in ('#000000', '#FFFFFF')]
        layers[WRITTEN] = ImageChops.invert(ImageChops.subtract(on[1], on[0]))
    return composed_frame(project, root, plan, frame, timeout), layers


def check_legibility(project, root, deliverable, sheet=None, timeout=600):
    from PIL import ImageChops
    from fc_render import compile_project
    plan = compile_project(project, root, deliverable)
    seq, d = plan['sequence'], plan['deliverable']
    fps = ratio(seq['fps'])
    frames, skipped = moments(seq, plan)
    require(frames, 'Nothing is written on this picture: no captions, titles or transparent overlays')
    seen, cells = [], 0

    def one(frame):
        picture, layers = look(project, root, plan, frame, timeout)
        result, count = [], 0
        for name, alpha in layers.items():
            above = list(layers.values())[list(layers).index(name) + 1:]
            covered = None                                   # what a later layer draws over this one is that layer's business
            for other in above:
                other = other.point([255 * (a > 25) for a in range(256)])
                covered = ImageChops.lighter(covered, other) if covered else other
            places, cells = weak_places(picture, alpha, covered)
            count += cells
            result += [(frame, name, place, picture.crop(around(place['box'], picture.size))) for place in places]
        return result, count

    with ThreadPoolExecutor(3) as pool:
        for found, count in pool.map(one, frames):
            seen, cells = seen + found, cells + count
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
    if sheet and views:
        draw(views, sheet)
    return {'schema': 'framecut-legibility/1', 'sequence': seq['id'], 'deliverable': deliverable, 'frames_measured': len(frames), 'frames_left_out': skipped,
            'places_measured': cells, 'findings': findings, 'sheet_drawn': bool(sheet and views),
            'reading': f'A place is reported when more than {round(LOST_SHARE * 100)}% of what is written there stands out by less than {WANTED:g}:1 from what is right beside it, shadow included; a letter with its own outline counts as readable. '
                       'Words on their own opaque plate are measured only at the edge of the plate. It does not know what is important or whether a face is covered: look at the frames.'}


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
        ImageDraw.Draw(cell).text((8, 10), f'{at:.2f} s   {name}   {piece["contrast"]}:1   {round(piece["lost"] * 100)}% lost', fill='#ffffff')
        cells.append(cell)
    columns = [cells[0::2], cells[1::2]]
    sheet = Image.new('RGB', (width * 2 + 12, max(sum(c.height + 12 for c in column) for column in columns)), '#000000')
    for x, column in zip((0, width + 12), columns):
        y = 0
        for cell in column:
            sheet.paste(cell, (x, y))
            y += cell.height + 12
    sheet.save(path, quality=90)
