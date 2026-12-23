"""Colour for the cut: one grade per shot as smooth curves, moving grain, and shots measured and matched to each other."""
from __future__ import annotations

import math
import random
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from fc_core import ratio, require

LUMA = (.2126, .7152, .0722)
GAMMA = 2.4
PIVOT = .42             # the tone a change of contrast leaves alone: middle grey as Rec.709 video stores it
SHOULDER = .75          # above this a brighter exposure rolls off instead of clipping


def gains(values):
    """Channel gains that keep the brightness of a grey."""
    level = sum(v * w for v, w in zip(values, LUMA))
    return [v / level for v in values]


def exposure(x, stops, channel):
    gain = 2 ** stops
    y = x ** GAMMA * gain
    knee = SHOULDER ** GAMMA
    if gain > 1 and y > knee:
        t = (y - knee) / (gain - knee)
        y = knee + (1 - knee) * (1 - (1 - t) ** ((gain - knee) / (1 - knee)))
    return min(1, y) ** (1 / GAMMA)


def balance(x, factor):
    return min(1, x ** GAMMA * factor) ** (1 / GAMMA)


def temperature(x, value, channel):
    t = value / 100
    return balance(x, gains((2 ** (.8 * t), 1, 2 ** (-.8 * t)))[channel])


def tint(x, value, channel):
    return balance(x, gains((1, 2 ** (-.7 * value / 100), 1))[channel])


def tone_contrast(x, value, channel):
    power = 2 ** (value / 100)
    return PIVOT * (x / PIVOT) ** power if x < PIVOT else 1 - (1 - PIVOT) * ((1 - x) / (1 - PIVOT)) ** power


def shadows(x, value, channel):
    return x + .8 * value / 100 * x * (1 - x) ** 2


def highlights(x, value, channel):
    return x + .8 * value / 100 * x ** 2 * (1 - x)


def fade(x, value, channel):
    return x + .16 * value / 100 * (1 - x) ** 3


def split_tone(x, value, channel):
    """Positive: cooler shadows and warmer lights; negative the other way round. Black, white and middle grey stay neutral."""
    side = (1, 0, -1)[channel] * .5 * value / 100
    return min(1, max(0, x + side * x * (1 - x) * (x - PIVOT)))


CURVES = {f.__name__: f for f in (exposure, temperature, tint, tone_contrast, shadows, highlights, fade, split_tone)}


@lru_cache(maxsize=64)
def table(curves):
    result = []
    for channel in range(3):
        for n in range(256):
            x = n / 255
            for name, value in curves:
                x = min(1, max(0, CURVES[name](x, value, channel)))
            result.append(round(x * 255))
    return result + list(range(256))


def apply_curves(image, curves):
    curves = tuple((name, value) for name, value in curves if value)
    return image.point(table(curves)) if curves else image


@lru_cache(maxsize=2)
def noise(width, height, seed):
    """Two uniform fields averaged (softer than raw noise), half size and scaled up so a grain is about two pixels at 1080p."""
    from PIL import Image
    size = max(1, round(min(width, height) / 720))
    w, h = -(-width // size), -(-height // size)
    source = random.Random(seed)
    field = Image.blend(*(Image.frombytes('L', (w, h), source.randbytes(w * h)) for _ in range(2)), .5)
    return field.resize((width, height), Image.Resampling.BICUBIC) if size > 1 else field


def grain(image, amount, frame):
    """New grain in every frame, the same on every render; strongest in the middle tones, none in black and white."""
    if not amount:
        return image
    from PIL import Image, ImageChops
    alpha = image.getchannel('A')
    colour = image.convert('RGB')
    field = noise(*image.size, 7919 * (frame + 1))
    strength = .45 * amount / 100
    field = field.point([round(128 + (n - 127.5) * strength) for n in range(256)])
    grey = Image.merge('RGB', (field,) * 3)
    noisy = ImageChops.add(colour, grey, 1, -128)
    mask = colour.convert('L').point([round(255 * min(1, 6 * (n / 255) * (1 - n / 255) + .12)) for n in range(256)])
    result = Image.composite(noisy, colour, mask).convert('RGBA')
    result.putalpha(alpha)
    return result


# --- measuring and matching shots -------------------------------------------------------------------------------------------------

SAMPLES = (.2, .5, .8)
CLOSE = {'exposure': .35, 'cast': 5.0, 'saturation': .3}       # what the eye notices from one shot to the next; working limits
GREYISH = .35           # a pixel more colourful than this says nothing about the balance of the light
NEAR = 3                # up to this many times the limit two shots look meant to match; beyond it the change reads as another place or time


def measure(pictures):
    """Tone and balance of a shot from small RGB pictures: percentiles of brightness and the colour of what is nearly grey."""
    lumas, reds, blues, greens, spread, count = [], 0, 0, 0, 0.0, 0
    near = []
    for picture in pictures:
        for r, g, b in zip(*(channel.tobytes() for channel in picture.convert('RGB').split())):
            y = .2126 * r + .7152 * g + .0722 * b
            lumas.append(y)
            top, low = max(r, g, b), min(r, g, b)
            spread += (top - low) / max(top, 16)
            if 40 < y < 225 and top - low < GREYISH * top:
                near.append(((top - low) / top, r - y, g - y, b - y))
    lumas.sort()
    near.sort()
    grey = near[:max(1, len(near) * 3 // 5)] if len(near) > len(lumas) // 20 else []
    at = lambda share: lumas[min(len(lumas) - 1, int(share * len(lumas)))]
    mean = lambda k: sum(n[k] for n in grey) / len(grey) if grey else 0.0
    return {'black': round(at(.02), 1), 'middle': round(at(.5), 1), 'white': round(at(.98), 1),
            'light': round(sum((v / 255) ** GAMMA for v in lumas) / len(lumas), 4),
            'warm': round((mean(1) - mean(3)) / 2, 1), 'green': round(mean(2), 1), 'neutral_share': round(len(grey) / len(lumas), 2),
            'saturation': round(spread / len(lumas), 3)}


def distance(a, b):
    """How far two shots are apart, 1 being the limit at which it is worth a look."""
    stops = math.log2((a['light'] + .002) / (b['light'] + .002))
    judged = a['neutral_share'] and b['neutral_share']      # without anything near grey in both, the balance is not comparable
    return {'exposure': round(stops, 2), 'warm': round(a['warm'] - b['warm'], 1) if judged else 0.0, 'green': round(a['green'] - b['green'], 1) if judged else 0.0,
            'saturation': round(math.log2((a['saturation'] + .02) / (b['saturation'] + .02)), 2)}


def apart(gap):
    parts = {'exposure': abs(gap['exposure']) / CLOSE['exposure'], 'temperature': abs(gap['warm']) / CLOSE['cast'],
             'tint': abs(gap['green']) / CLOSE['cast'], 'saturation': abs(gap['saturation']) / CLOSE['saturation']}
    return {name: round(v, 2) for name, v in parts.items() if v > 1}


def match(pictures, goal, steps=8):
    """Grade values that bring small pictures of one shot to the goal's exposure, balance and saturation, within limits that
    correct a shot without repainting it. Solved by trying: every step applies the real effect and measures again."""
    from fc_effects import picture
    values = {'exposure': 0.0, 'temperature': 0.0, 'tint': 0.0, 'saturation': 1.0}
    best, now = None, measure(pictures)
    for _ in range(steps):
        gap = distance(goal, now)
        score = sum(abs(v) for v in (gap['exposure'] / CLOSE['exposure'], gap['warm'] / CLOSE['cast'], gap['green'] / CLOSE['cast'], gap['saturation'] / CLOSE['saturation']))
        if best is None or score < best[0] - .01:
            best = score, dict(values), now
        values['exposure'] = min(1.5, max(-1.5, values['exposure'] + .9 * gap['exposure']))
        values['temperature'] = min(60, max(-60, values['temperature'] + gap['warm']))
        values['tint'] = min(40, max(-40, values['tint'] - 1.2 * gap['green']))
        values['saturation'] = min(1.25, max(.75, values['saturation'] * 2 ** (.35 * gap['saturation'])))
        effect = [{'id': 'grade', 'version': 1, 'params': {k: round(v, 3) for k, v in values.items()}}]
        now = measure([picture(p.convert('RGBA'), effect) for p in pictures])
    return {'exposure': round(best[1]['exposure'], 2), 'temperature': round(best[1]['temperature']), 'tint': round(best[1]['tint']),
            'saturation': round(best[1]['saturation'], 2)}, best[2]


def check_colour(project, sequence_id, root, hero=None, shots=None, sheet=None, timeout=600):
    """Measure every base shot as delivered and name neighbours that almost match; with `hero` also the grade that matches the others to it."""
    from fc_picture import clip_frame, pillow
    Image = pillow()
    seq = next((s for s in project['sequences'] if s['id'] == sequence_id), None)
    require(seq is not None, 'Unknown sequence')
    require(seq['clips'], 'The sequence has no picture clips')
    d = next((d for d in project['deliverables'] if d['sequence'] == sequence_id), None) or {'width': 1920, 'height': 1080}
    share = 192 / max(d['width'], d['height'])
    small = {**d, 'width': max(2, round(d['width'] * share / 2) * 2), 'height': max(2, round(d['height'] * share / 2) * 2)}
    fps = ratio(seq['fps'])
    ids = [c['id'] for c in seq['clips']]
    wanted = shots or ids
    require(all(s in ids for s in wanted) and (hero is None or hero in ids), 'Unknown clip ID in --shots or --match')
    pictures, facts = {}, []

    def stills(clip):
        frames = sorted({min(clip['duration'] - 1, int(s * clip['duration'])) for s in SAMPLES})
        plain = {**clip, 'effects': [e for e in clip.get('effects', []) if e['id'] != 'grain'], 'keyframes': {k: v for k, v in clip.get('keyframes', {}).items() if k != 'opacity'}}
        return [cropped(clip_frame(root, project['assets'][clip['asset']], plain, small, fps, f, timeout, True)) for f in frames]

    with ThreadPoolExecutor(3) as pool:
        for clip, found in zip(seq['clips'], pool.map(stills, seq['clips'])):
            pictures[clip['id']] = found
    for clip in seq['clips']:
        facts.append({'id': clip['id'], 'at_seconds': round(float(clip['start'] / fps), 2), **measure(pictures[clip['id']])})
    jumps, changes = [], 0
    for a, b in zip(facts, facts[1:]):
        reasons = apart(distance(b, a))
        if reasons and max(reasons.values()) > NEAR:
            changes += 1
        elif reasons:
            jumps.append({'from': a['id'], 'to': b['id'], 'at_seconds': b['at_seconds'], 'times_the_limit': reasons})
    result = {'schema': 'framecut-colour/1', 'sequence': sequence_id, 'shots': facts, 'near_misses': jumps, 'clear_changes': changes,
              'reading': 'A near miss is a join whose two sides almost match, which reads as a mistake inside one scene; look at the sheet. A clear change (day beside night, another place) is only counted.'}
    after = {}
    if hero:
        goal = next(f for f in facts if f['id'] == hero)
        ops, matched = [], []
        for clip in seq['clips']:
            if clip['id'] == hero or clip['id'] not in wanted:
                continue
            measured = next(f for f in facts if f['id'] == clip['id'])
            was = apart(distance(goal, measured))
            if max(was.values(), default=0) > 2 * NEAR:
                matched.append({'id': clip['id'], 'skipped': 'This looks like another place or time of day; matching it would repaint it.', 'was_apart': was})
                continue
            values, end = match(pictures[clip['id']], goal)
            grade = {'id': 'grade', 'version': 1, 'params': values}
            own = clip.get('effects', [])
            left = apart(distance(goal, end))
            matched.append({'id': clip['id'], 'grade': values, 'was_apart': was, 'still_apart': left,
                            **({} if goal['neutral_share'] and measured['neutral_share'] else {'note': 'Nothing near grey in one of the two shots: the colour balance was left alone; set it by eye.'})})
            if values != {'exposure': 0, 'temperature': 0, 'tint': 0, 'saturation': 1}:
                # After the shot's own corrections and before its grain, so what was measured is what the grade changes.
                place = next((i for i, e in enumerate(own) if e['id'] == 'grain'), len(own))
                ops.append({'op': 'set_effects', 'sequence': sequence_id, 'id': clip['id'], 'value': own[:place] + [grade] + own[place:]})
            after[clip['id']] = grade
        result.update(match_to=hero, matched=matched, operations=ops)
    if sheet:
        if hero:
            facts = [f for f in facts if f['id'] == hero or f['id'] in after]
        draw(Image, sheet, facts, pictures, after, hero)
    return result


def cropped(image):
    """Only the picture, without the empty bars around a shot that does not fill the frame."""
    box = image.getchannel('A').getbbox()
    return (image.crop(box) if box else image).convert('RGB')


def draw(Image, path, facts, pictures, after, hero):
    """One middle frame of every shot in order; under it the matched version where there is one. Look at it, the numbers only point."""
    from PIL import ImageDraw
    from fc_effects import picture
    columns = min(6, len(facts))
    cell_w = 1800 // columns
    tallest = max(p[len(p) // 2].height / p[len(p) // 2].width for p in pictures.values())
    cell_h = min(round(cell_w * tallest), 420)
    row_h = (cell_h + 22) * (2 if after else 1) + 10
    page = Image.new('RGB', (columns * cell_w, -(-len(facts) // columns) * row_h), '#1b1b1b')
    pen = ImageDraw.Draw(page)
    for n, fact in enumerate(facts):
        x, y = n % columns * cell_w, n // columns * row_h
        middle = pictures[fact['id']][len(pictures[fact['id']]) // 2]
        versions = [(middle, f"{fact['id']}{' = match' if fact['id'] == hero else ''}  {fact['at_seconds']}s")]
        if after:
            grade = after.get(fact['id'])
            versions.append((picture(middle.convert('RGBA'), [grade]).convert('RGB') if grade else middle, 'matched' if grade else 'unchanged'))
        for image, label in versions:
            scale = min((cell_w - 4) / image.width, cell_h / image.height)
            page.paste(image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.Resampling.LANCZOS), (x + 2, y))
            pen.text((x + 4, y + cell_h + 4), label[:cell_w // 7], fill='#dddddd')
            y += cell_h + 22
    page.save(path, quality=90)
