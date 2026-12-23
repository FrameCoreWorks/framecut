"""Propose a crop per shot when one edit is delivered in another shape, and draw it on the picture so a person or model can correct it.

The proposal follows detail, colour that stands out and movement. It does not know what a face or a product is: the sheet is there
to be looked at, and `fixed` puts right what the measurement got wrong."""
from __future__ import annotations

from array import array
from concurrent.futures import ThreadPoolExecutor

from fc_core import number, ratio, require

SAMPLES = (.04, .27, .5, .73, .96)
MOVES = .12         # a subject has to travel this share of the picture before the crop follows it
CLEAR = 1.2         # the crop must hold this many times more of the interest than any crop would by chance


def interest(Image, image, before):
    """How much there is to see in every column, summing to one."""
    from PIL import ImageChops, ImageFilter, ImageStat
    grey = image.convert('L')
    edges = grey.filter(ImageFilter.FIND_EDGES)
    edges.paste(0, (0, 0, image.width, 2)); edges.paste(0, (0, image.height - 2, image.width, image.height))
    edges.paste(0, (0, 0, 2, image.height)); edges.paste(0, (image.width - 2, 0, image.width, image.height))
    common = tuple(round(v) for v in ImageStat.Stat(image).median)
    colour = ImageChops.difference(image, Image.new('RGB', image.size, common)).convert('L')
    parts = [(edges, .45), (colour, .35)]
    if before is not None:
        parts.append((ImageChops.difference(grey, before.convert('L')), .2))
    total = [0.0] * image.width
    for part, weight in parts:
        column = array('f', part.convert('F').resize((image.width, 1), Image.Resampling.BOX).tobytes())
        quiet = sorted(column)[len(column) // 4]       # what every column has is background
        column = [max(0.0, v - quiet) for v in column]
        whole = sum(column)
        if whole > 0:
            total = [t + weight * v / whole for t, v in zip(total, column)]
    middle = (image.width - 1) / 2
    total = [t * (1 - .15 * abs(i - middle) / middle) for i, t in enumerate(total)]
    whole = sum(total)
    return [t / whole for t in total] if whole > 0 else [1 / image.width] * image.width


def windows(columns, width):
    """Interest inside a crop of `width` columns for every start, and the crop's centre of interest."""
    run, result = sum(columns[:width]), []
    for start in range(len(columns) - width + 1):
        if start:
            run += columns[start + width - 1] - columns[start - 1]
        result.append(run)
    return result


def choose(rows, width):
    """One resting crop, or a move from one place to another when the interest really travels in one direction."""
    every = [windows(row, width) for row in rows]
    span = len(every[0])

    def best(scores):
        top = max(scores)
        good = [i for i, s in enumerate(scores) if s >= top - .02 * top]        # the middle of equally good places
        return good[len(good) // 2]
    together = [sum(scores[i] for scores in every) / len(every) for i in range(span)]
    rest = best(together)
    places = [best(scores) for scores in every]
    length = len(rows[0])
    steps = [b - a for a, b in zip(places, places[1:])]
    travel = places[-1] - places[0]
    one_way = all(s * travel >= -.02 * length * abs(travel) for s in steps) if travel else False
    gain = sum(scores[p] for scores, p in zip(every, places)) / len(every)
    if len(rows) > 2 and one_way and abs(travel) > MOVES * length and max(abs(s) for s in steps) < .7 * abs(travel) and gain > 1.1 * together[rest]:
        return places[0], places[-1], gain
    return rest, rest, together[rest]


def plan_reframe(project, deliverable_id, root, fixed=None, sheet=None, timeout=600):
    from fc_picture import clip_frame, geometry, pillow
    Image = pillow()
    d = next((d for d in project['deliverables'] if d['id'] == deliverable_id), None)
    require(d is not None, 'Unknown deliverable')
    seq = next(s for s in project['sequences'] if s['id'] == d['sequence'])
    fixed, fps = fixed or {}, ratio(seq['fps'])
    require(set(fixed) <= {c['id'] for c in seq['clips']}, 'Unknown clip ID in --fix')
    shape = d['width'] / d['height']
    shots, framing, cells = [], dict(d.get('framing', {})), []

    def look(clip):
        w, h = geometry(project['assets'][clip['asset']])
        small = {'width': 240, 'height': max(2, round(240 * h / w)), 'fit': 'cover'} if w >= h else {'height': 240, 'width': max(2, round(240 * w / h)), 'fit': 'cover'}
        plain = {k: v for k, v in clip.items() if k not in ('crop', 'keyframes', 'effects', 'fit')}
        frames = sorted({min(clip['duration'] - 1, int(s * clip['duration'])) for s in SAMPLES})
        return w / h, [clip_frame(root, project['assets'][clip['asset']], plain, small, fps, f, timeout).convert('RGB') for f in frames]

    todo = []
    for clip in seq['clips']:
        w, h = geometry(project['assets'][clip['asset']])
        own = clip.get('crop') or set(clip.get('keyframes', {})) & {'x', 'y', 'scale', 'zoom', 'pan_x', 'pan_y', 'rotation'}
        if clip['id'] not in fixed and (own or clip['id'] in framing):
            shots.append({'id': clip['id'], 'kept': 'It already has its own framing.'})
        elif abs(w / h - shape) < .01 * shape:
            shots.append({'id': clip['id'], 'kept': 'The picture already has this shape.'})
        else:
            todo.append(clip)
    with ThreadPoolExecutor(3) as pool:
        seen = dict(zip((c['id'] for c in todo), pool.map(look, todo)))
    for clip in todo:
        source, pictures = seen[clip['id']]
        sideways = source > shape           # the crop travels left and right; otherwise up and down
        turned = [p if sideways else p.transpose(Image.Transpose.TRANSPOSE) for p in pictures]
        length = turned[0].width
        share = shape / source if sideways else source / shape
        width = max(1, min(length, round(length * share)))
        rows = [interest(Image, p, turned[i - 1] if i else None) for i, p in enumerate(turned)]
        if clip['id'] in fixed:
            ends = [number(v, 'fixed centre', 0, 1) for v in fixed[clip['id']]]
            starts = [min(length - width, max(0, round(c * length - width / 2))) for c in (ends[0], ends[-1])]
            held = sum(windows(row, width)[starts[0]] for row in rows) / len(rows)
        else:
            *starts, held = choose(rows, width)
        first, last = (s / length for s in starts)
        centre = lambda at: at + share / 2
        clear = held / share
        entry = {'id': clip['id'], 'centre': round(centre(first), 3), 'holds': round(min(1, held), 2), 'by_chance': round(share, 2)}
        if first == last:
            at = round(min(1 - share, max(0, first)), 5)
            framing[clip['id']] = {'fit': 'cover', 'crop': [at, 0, round(share, 5), 1] if sideways else [0, at, 1, round(share, 5)]}
        else:
            # A travelling crop is the whole picture moved under the frame, in widths (or heights) of the delivery.
            entry['centre_at_end'] = round(centre(last), 3)
            at_x = lambda c: round(-(c - .5) / share, 5)
            end = clip['duration'] - 1
            framing[clip['id']] = {'fit': 'cover', 'crop': [0, 0, 1, 1], 'keyframes': {'x' if sideways else 'y': [
                {'frame': 0, 'value': at_x(centre(first)), 'easing': 'smooth'}, {'frame': end, 'value': at_x(centre(last))}]}}
        if clip['id'] in fixed:
            entry['fixed'] = True
        elif clear < CLEAR:
            entry['look'] = 'Interest is spread over the whole picture: this shot may not survive the crop. Fix the centre by eye, choose another shot, or keep it whole with `contain`.'
        shots.append(entry)
        cells.append((clip['id'], pictures, sideways, share, first, last, 'look' in entry))
    order = [c['id'] for c in seq['clips']]
    shots.sort(key=lambda s: order.index(s['id']))
    if sheet:
        draw(Image, sheet, cells)
    return {'schema': 'framecut-reframe/1', 'deliverable': deliverable_id, 'shots': shots,
            'operations': [{'op': 'set_framing', 'sequence': seq['id'], 'value': {'deliverable': deliverable_id, 'framing': framing}}] if cells else [],
            'reading': 'Measured from detail, colour and movement, without knowing what the subject is. Look at every row of the sheet: is the person or thing the shot is about inside the bright part, with space where they look? Correct with --fix ID=CENTRE (0 to 1, or START:END), then apply.'}


def draw(Image, path, cells):
    """First, middle and last picture of every shot; what the crop drops is dark."""
    from PIL import ImageDraw, ImageEnhance
    if not cells:
        return
    width, gap = 300, 26
    height = max(round(width * p[0].height / p[0].width) for _, p, *_ in cells)
    height = min(height, 420)
    across = 2 if len(cells) > 3 else 1
    page = Image.new('RGB', (across * (3 * (width + 6) + 14), -(-len(cells) // across) * (height + gap)), '#1b1b1b')
    pen = ImageDraw.Draw(page)
    for n, (name, pictures, sideways, share, first, last, doubt) in enumerate(cells):
        left, top = n % across * (3 * (width + 6) + 14), n // across * (height + gap)
        for k, at in enumerate((0, .5, 1)):
            picture = pictures[round(at * (len(pictures) - 1))]
            scale = min(width / picture.width, height / picture.height)
            picture = picture.resize((round(picture.width * scale), round(picture.height * scale)), Image.Resampling.LANCZOS)
            start = first + (last - first) * at * at * (3 - 2 * at)
            box = (round(start * picture.width), 0, round((start + share) * picture.width), picture.height) if sideways else (0, round(start * picture.height), picture.width, round((start + share) * picture.height))
            shown = ImageEnhance.Brightness(picture).enhance(.3)
            shown.paste(picture.crop(box), box[:2])
            ImageDraw.Draw(shown).rectangle((box[0], box[1], box[2] - 1, box[3] - 1), outline='#ff5a3c' if doubt else '#ffffff', width=2)
            page.paste(shown, (left + k * (width + 6), top))
        pen.text((left + 4, top + height + 6), f'{name}  centre {first + share / 2:.2f}' + (f' to {last + share / 2:.2f}' if last != first else '') + ('   LOOK: spread out' if doubt else ''), fill='#dddddd')
    page.save(path, quality=90)
