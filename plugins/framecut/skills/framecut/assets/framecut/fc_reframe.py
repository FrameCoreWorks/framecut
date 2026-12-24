"""Propose a crop per shot when one edit is delivered in another shape, and draw it on the picture so a person or model can correct it.

Where there are faces the crop is built around them; elsewhere it follows detail, colour that stands out and movement. It does not
know what a product is or who matters: the sheet is there to be looked at, and `fixed` puts right what the measurement got wrong."""
from __future__ import annotations

from array import array
import math
from concurrent.futures import ThreadPoolExecutor

from fc_core import number, ratio, require

SAMPLES = (.04, .27, .5, .73, .96)
MOVES = .12         # a subject has to travel this share of the picture before the crop follows it
FACE_ROOM = .35     # kept beside a face, in face widths
LEAD = .12          # the most a crop leans to where a turned head looks, as a share of the crop
TINY = .1           # a face shorter than this share of the picture is too small to act with
EYE_LINE = .38      # where the eyes sit in a crop that cuts the height
LOOKS = 2.0         # pictures a second when looking for faces, and the most of them for one shot
MOST_LOOKS = 60
THIN = .04          # a black line along an edge of the recording is at most this share of it; more is a bar somebody put there
BLACK = 14          # brightness (0 to 255) a black line stays under in every picture, however light the scene
STEP = 8            # how much brighter the picture is right beside such a line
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


def black_edges(Image, pictures):
    """Shares of the picture taken by black lines at its left, top, right and bottom edge, as old recordings and converted files have them.

    A line is black in every picture and ends at once: a dark scene that fades towards its edge is not one."""
    greys = [p.convert('L') for p in pictures]
    result = []
    T = Image.Transpose
    for turns in ((T.TRANSPOSE,), (), (T.FLIP_LEFT_RIGHT, T.TRANSPOSE), (T.FLIP_TOP_BOTTOM,)):       # each edge in turn becomes the top one
        rows = []
        for view in greys:
            for turn in turns:
                view = view.transpose(turn)
            deep = max(6, round(view.height * THIN) + 4)
            strip = view.crop((0, 0, view.width, min(deep, view.height))).resize((16, min(deep, view.height)), Image.Resampling.BOX)
            data = strip.tobytes()
            rows.append([data[i:i + 16] for i in range(0, len(data), 16)])
        depth = 0
        while depth < len(rows[0]) and all(max(row[depth]) <= BLACK for row in rows):
            depth += 1
        mean = lambda row, at: sum(row[at]) / 16
        jumps = [(mean(row, depth + 2) - mean(row, depth - 1), mean(row, depth + 3) - mean(row, depth + 2)) for row in rows] if depth and depth + 4 <= len(rows[0]) else []
        sharp = any(jump >= STEP and abs(after) < jump / 2 for jump, after in jumps)
        height = view.height
        result.append((depth + 2) / height if depth and depth <= THIN * height and sharp else 0.0)
    return result


def around_faces(crowd, share, sideways):
    """(start, end, notes) of the crop's near edge for the people in a shot, or None without any."""
    if not crowd:
        return None
    axis = 0 if sideways else 1
    if not sideways:                    # the height is cut: the eyes keep their line and the head stays in
        person = crowd[0]
        place = lambda f: max(min(f['eyes'][1] - EYE_LINE * share, f['box'][1] - .25 * f['box'][3]), f['box'][1] + 1.05 * f['box'][3] - share)     # the chin before the hair
        notes = ['The face is taller than this crop: choose a wider shot, or keep it whole with `contain`.'] if person['tall'] > .85 * share else []
        spans = [(place(f), f['box'][1], f['box'][1] + f['box'][3]) for _, f in person['at']]
    else:
        def extent(person, at=None):
            faces = [f for _, f in person['at']]
            return min(f['box'][0] - FACE_ROOM * f['box'][2] for f in faces), max(f['box'][0] + (1 + FACE_ROOM) * f['box'][2] for f in faces)
        notes, held = [], [crowd[0]]
        for other in crowd[1:]:
            both = [extent(p) for p in (*held, other)]
            if max(b for _, b in both) - min(a for a, _ in both) <= share:
                held.append(other)
        if len(held) < len(crowd):
            notes.append(f'{len(crowd)} people do not fit into this shape together: the crop holds {("the one who talks" if crowd[0].get("talks") else "the one whose face is largest") if len(held) == 1 else str(len(held)) + " of them"}. '
                         'Choose who matters here with --fix, cut the shot where the other one speaks, or keep it whole with `contain`.')
        if len(held) > 1:
            low, high = min(extent(p)[0] for p in held), max(extent(p)[1] for p in held)
            return (low + high - share) / 2, (low + high - share) / 2, notes, len(held)
        person = held[0]
        if max(f['box'][2] for _, f in person['at']) > .9 * share:
            notes.append('The face is wider than this crop: choose a wider shot, or keep it whole with `contain`.')
        middle = lambda values: sorted(values)[len(person['at']) // 2]
        most = min(LEAD * share, max(0, share / 2 - (.5 + FACE_ROOM) * middle(f['box'][2] for _, f in person['at'])))      # the head never touches the edge
        lean = max(-most, min(most, .4 * share * middle(f['turned'] for _, f in person['at'])))
        spans = [(f['box'][0] + f['box'][2] / 2 + lean - share / 2, f['box'][0], f['box'][0] + f['box'][2]) for _, f in person['at']]
    if person['tall'] < TINY:
        notes.append(f"The face is only {round(person['tall'] * 100)}% of the picture's height: on a phone nobody reads the expression. Prefer a closer shot, or crop closer if the source has the pixels.")
    third = max(1, len(spans) // 5)
    average = lambda part: sum(p for p, _, _ in part) / len(part)
    first, last = average(spans[:third]), average(spans[-third:])
    rest = (min(p for p, _, _ in spans) + max(p for p, _, _ in spans)) / 2
    inside = lambda at, a, b: a >= at - .02 * share and b <= at + share * 1.02
    if all(inside(rest, a, b) for _, a, b in spans) and abs(last - first) < .3 * share:
        return rest, rest, notes, 1
    n = max(1, len(spans) - 1)
    eased = [first + (last - first) * (i / n) ** 2 * (3 - 2 * i / n) for i in range(len(spans))]
    if all(inside(at, a, b) for at, (_, a, b) in zip(eased, spans)):
        return first, last, notes, 1
    outside = sum(not inside(rest, a, b) for _, a, b in spans) / len(spans)
    notes.append(f'The person moves about and is partly outside a resting crop {round(outside * 100)}% of the time: split the shot where they move and run this again, or fix it by eye.')
    return rest, rest, notes, 1


def plan_reframe(project, deliverable_id, root, fixed=None, sheet=None, timeout=600, python=None):
    from fc_core import FrameCutError, span_seconds
    from fc_expression import lips, speaker
    from fc_faces import find_faces, people, source_pictures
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
    def for_faces(clip):
        start, length = span_seconds(project['assets'][clip['asset']], clip, fps)
        found = source_pictures(root, project['assets'][clip['asset']], start, length, min(LOOKS, MOST_LOOKS / max(.1, float(length))), timeout=timeout)
        return found[:1] if clip.get('freeze') else found
    def for_edges(clip):
        asset = project['assets'][clip['asset']]
        start, length = span_seconds(asset, clip, fps)
        full = source_pictures(root, asset, start, length, min(LOOKS, 3 / max(.1, float(length))), side=max(geometry(asset)), timeout=timeout)
        return black_edges(Image, [p for _, p in full]) if full else [0.0] * 4
    with ThreadPoolExecutor(3) as pool:
        seen = dict(zip((c['id'] for c in todo), pool.map(look, todo)))
        edges = dict(zip((c['id'] for c in todo), pool.map(for_edges, todo)))
        looked = list(pool.map(for_faces, [c for c in todo if c['id'] not in fixed]))
    crowds, limitations = {}, []
    try:
        faces = iter(find_faces([p for clip in looked for _, p in clip], python, timeout))
        for clip, pictures in zip((c for c in todo if c['id'] not in fixed), looked):
            crowd = crowds[clip['id']] = people([(at, next(faces)) for at, _ in pictures])
            asset = project['assets'][clip['asset']]
            if len(crowd) > 1 and asset['kind'] == 'video' and not clip.get('freeze'):
                start, length = map(float, span_seconds(asset, clip, fps))
                heard = lips(root, asset, start, length, python, timeout)
                one = speaker([p['moves'] for p in heard])
                if one is not None:             # the one who talks comes first, whoever is larger
                    eyes = heard[one]['at'][0][1]['eyes']
                    crowd.sort(key=lambda p: math.dist(p['at'][0][1]['eyes'], eyes))
                    crowd[0]['talks'] = True
    except FrameCutError as error:
        if error.code != 'missing_capability':
            raise
        limitations.append(f'Faces were not looked for, so a person may sit at the edge of a crop. {error}')
    for clip in todo:
        source, pictures = seen[clip['id']]
        sideways = source > shape           # the crop travels left and right; otherwise up and down
        turned = [p if sideways else p.transpose(Image.Transpose.TRANSPOSE) for p in pictures]
        length = turned[0].width
        share = shape / source if sideways else source / shape
        width = max(1, min(length, round(length * share)))
        rows = [interest(Image, p, turned[i - 1] if i else None) for i, p in enumerate(turned)]
        led = around_faces(crowds.get(clip['id']), share, sideways)
        if led:
            starts = [min(length - width, max(0, round(at * length))) for at in led[:2]]
            held = sum(windows(row, width)[starts[0]] for row in rows) / len(rows)
        elif clip['id'] in fixed:
            ends = [number(v, 'fixed centre', 0, 1) for v in fixed[clip['id']]]
            starts = [min(length - width, max(0, round(c * length - width / 2))) for c in (ends[0], ends[-1])]
            held = sum(windows(row, width)[starts[0]] for row in rows) / len(rows)
        else:
            *starts, held = choose(rows, width)
        first, last = (s / length for s in starts)
        centre = lambda at: at + share / 2
        clear = held / share
        entry = {'id': clip['id'], 'centre': round(centre(first), 3), 'holds': round(min(1, held), 2), 'by_chance': round(share, 2)}
        moving_line = None
        if first == last:
            at = round(min(1 - share, max(0, first)), 5)
            crop = [at, 0, round(share, 5), 1] if sideways else [0, at, 1, round(share, 5)]
            left, top, right, bottom = lines = edges[clip['id']]
            if (sideways and (top or bottom)) or (not sideways and (left or right)) or crop[0] < left or crop[1] < top or crop[0] + crop[2] > 1 - right or crop[1] + crop[3] > 1 - bottom:
                size = min((1 - left - right) / crop[2], (1 - top - bottom) / crop[3], 1)
                wide, high = crop[2] * size, crop[3] * size
                crop = [round(min(1 - right - wide, max(left, crop[0] + (crop[2] - wide) / 2)), 5), round(min(1 - bottom - high, max(top, crop[1] + (crop[3] - high) / 2)), 5), round(wide, 5), round(high, 5)]
                entry['black_edge_cut'] = [name for name, line in zip(('left', 'top', 'right', 'bottom'), lines) if line]
            framing[clip['id']] = {'fit': 'cover', 'crop': crop}
        else:
            # A travelling crop is the whole picture moved under the frame, in widths (or heights) of the delivery.
            entry['centre_at_end'] = round(centre(last), 3)
            if any(edges[clip['id']][1::2] if sideways else edges[clip['id']][::2]):
                moving_line = 'The recording has a thin black line along an edge and this moving crop shows it: scale the clip up a little (`scale` 1.02 to 1.05) and look at the edge.'
            at_x = lambda c: round(-(c - .5) / share, 5)
            end = clip['duration'] - 1
            framing[clip['id']] = {'fit': 'cover', 'crop': [0, 0, 1, 1], 'keyframes': {'x' if sideways else 'y': [
                {'frame': 0, 'value': at_x(centre(first)), 'easing': 'smooth'}, {'frame': end, 'value': at_x(centre(last))}]}}
        if led:
            entry['faces'] = led[3]
            if led[2]:
                entry['look'] = ' '.join(led[2])
        elif clip['id'] in fixed:
            entry['fixed'] = True
        elif clear < CLEAR:
            entry['look'] = 'Interest is spread over the whole picture: this shot may not survive the crop. Fix the centre by eye, choose another shot, or keep it whole with `contain`.'
        if moving_line:
            entry['look'] = ' '.join(filter(None, (entry.get('look'), moving_line)))
        shots.append(entry)
        cells.append((clip['id'], pictures, sideways, share, first, last, 'look' in entry))
    order = [c['id'] for c in seq['clips']]
    shots.sort(key=lambda s: order.index(s['id']))
    if sheet:
        draw(Image, sheet, cells)
    return {'schema': 'framecut-reframe/1', 'deliverable': deliverable_id, 'shots': shots,
            'operations': [{'op': 'set_framing', 'sequence': seq['id'], 'value': {'deliverable': deliverable_id, 'framing': framing}}] if cells else [],
            'limitations': limitations,
            'reading': 'A shot with `faces` is framed around that many people; the others are measured from detail, colour and movement, without knowing what the subject is. Look at every row of the sheet: is the person or thing the shot is about inside the bright part, with space where they look? Correct with --fix ID=CENTRE (0 to 1, or START:END), then apply.'}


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
        pen.text((left + 4, top + height + 6), f'{name}  centre {first + share / 2:.2f}' + (f' to {last + share / 2:.2f}' if last != first else '') + ('   LOOK' if doubt else ''), fill='#dddddd')
    page.save(path, quality=90)
