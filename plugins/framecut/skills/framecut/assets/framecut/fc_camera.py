"""What a camera recorded, turned into the picture people see: HDR and log footage to Rec.709.

Every conversion is one 3D table that FFmpeg's `lut3d` reads while it decodes, in 16 bits and before anything else touches the
picture. HDR says in its tags what it is and is converted by itself; log says nothing, so somebody has to name the camera's profile.
The curves are the makers' published ones; the way down to a normal screen follows ITU-R BT.2408 (white at 203 candela) and the
shoulder of BT.2390. No numpy: the core of FrameCut runs without it."""
from __future__ import annotations

import math
import os
import re
import tempfile
from pathlib import Path

from fc_core import confined, file_hash, keys, number, require

VERSION = 1                 # part of the table's name: raise it when a curve below changes
POINTS = 41
WHITE = 203.0               # candela of diffuse white
REC709 = ((.64, .33), (.30, .60), (.15, .06))
REC2020 = ((.708, .292), (.170, .797), (.131, .046))
D65 = (.3127, .3290)


def power(base, x):
    return base ** min(x, 60)


def slog3(x):
    c = x * 1023
    return power(10, (c - 420) / 261.5) * .19 - .01 if c >= 171.2102946929 else (c - 95) * .01125 / 76.2102946929


def vlog(x):
    return power(10, (x - .598206) / .241514) - .00873 if x >= .181 else (x - .125) / 5.6


def logc3(x):
    return (power(10, (x - .385537) / .247190) - .052272) / 5.555556 if x > 5.367655 * .010591 + .092809 else (x - .092809) / 5.367655


def logc4(x):
    a, b, c = (2 ** 18 - 16) / 117.45, 928 / 1023, 95 / 1023
    if x >= 0:
        return (2 ** (14 * (x - c) / b + 6) - 64) / a
    return x * 7 * math.log(2) * 2 ** (7 - 14 * c / b) / (a * b) + (2 ** (-14 * c / b + 6) - 64) / a


def clog2(x):
    return .9 * math.copysign(power(10, abs(x - .092864125) / .24136077) - 1, x - .092864125) / 87.099375


def clog3(x):
    if x < .097465473:
        return -.9 * (power(10, (.12783901 - x) / .36726845) - 1) / 14.98325
    return .9 * (x - .12512219) / 1.9754798 if x <= .15277891 else .9 * (power(10, (x - .12240537) / .36726845) - 1) / 14.98325


def flog(x):
    return (power(10, (x - .790453) / .344676) - .009468) / .555556 if x >= .100537775223865 else (x - .092864) / 8.735631


def flog2(x):
    return (power(10, (x - .384316) / .245281) - .064829) / 5.555556 if x >= .100686685370811 else (x - .092864) / 8.799461


def nlog(x):
    c = x * 1023
    return math.exp((c - 619) / 150) if c >= 452 else (c / 650) ** 3 - .0075


def dlog(x):
    return (power(10, 3.89616 * x - 2.27752) - .0108) / .9892 if x > .14 else (x - .0929) / 6.025


def applelog(x):
    low, c = -.05641088, 47.28711236
    if x >= c * (.01 - low) ** 2:
        return 2 ** ((x - .69336945) / .08550479) - .00964052
    return math.sqrt(max(0, x) / c) + low


def pq_light(x):
    p = max(0, x) ** (1 / 78.84375)
    return 10000 * (max(0, p - .8359375) / (18.8515625 - 18.6875 * p)) ** (1 / .1593017578125)


def pq_code(light):
    y = (max(0, light) / 10000) ** .1593017578125
    return ((.8359375 + 18.8515625 * y) / (1 + 18.6875 * y)) ** 78.84375


def hlg(x):
    return x * x / 3 if x <= .5 else (math.exp((x - .55991073) / .17883277) + .28466892) / 12


# Name: curve, primaries, whether the maker counts the code values as they stand in the file (and not from black to white), what it is.
PROFILES = {
    'slog3': (slog3, ((.766, .275), (.225, .800), (.089, -.087)), True, 'Sony S-Log3, S-Gamut3.Cine'),
    'slog3-sgamut3': (slog3, ((.730, .280), (.140, .855), (.100, -.050)), True, 'Sony S-Log3, S-Gamut3'),
    'vlog': (vlog, ((.730, .280), (.165, .840), (.100, -.030)), True, 'Panasonic V-Log, V-Gamut'),
    'logc3': (logc3, ((.684, .313), (.221, .848), (.0861, -.1020)), False, 'ARRI LogC3 (EI 800), Wide Gamut 3'),
    'logc4': (logc4, ((.7347, .2653), (.1424, .8576), (.0991, -.0308)), False, 'ARRI LogC4, Wide Gamut 4'),
    'clog2': (clog2, ((.740, .270), (.170, 1.140), (.080, -.100)), True, 'Canon Log 2, Cinema Gamut'),
    'clog3': (clog3, ((.740, .270), (.170, 1.140), (.080, -.100)), True, 'Canon Log 3, Cinema Gamut'),
    'flog': (flog, REC2020, True, 'Fujifilm F-Log'),
    'flog2': (flog2, REC2020, True, 'Fujifilm F-Log2'),
    'nlog': (nlog, REC2020, True, 'Nikon N-Log'),
    'dlog': (dlog, ((.71, .31), (.21, .88), (.09, -.08)), True, 'DJI D-Log, D-Gamut'),
    'applelog': (applelog, REC2020, False, 'Apple Log'),
    'hlg': (hlg, REC2020, False, 'HDR, hybrid log-gamma (phones, broadcast)'),
    'pq': (pq_light, REC2020, False, 'HDR10 and other PQ video'),
}
TAGS = {'arib-std-b67': 'hlg', 'smpte2084': 'pq'}


def inverse(m):
    (a, b, c), (d, e, f), (g, h, i) = m
    whole = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    return [[(e * i - f * h) / whole, (c * h - b * i) / whole, (b * f - c * e) / whole],
            [(f * g - d * i) / whole, (a * i - c * g) / whole, (c * d - a * f) / whole],
            [(d * h - e * g) / whole, (b * g - a * h) / whole, (a * e - b * d) / whole]]


def times(m, v):
    return [sum(x * y for x, y in zip(row, v)) for row in m]


def to_xyz(primaries):
    columns = [(x / y, 1, (1 - x - y) / y) for x, y in primaries]
    m = [[c[row] for c in columns] for row in range(3)]
    white = times(inverse(m), (D65[0] / D65[1], 1, (1 - sum(D65)) / D65[1]))
    return [[m[row][n] * white[n] for n in range(3)] for row in range(3)]


def between(primaries, target=REC709):
    """Matrix from linear light in one set of primaries to another; both have the same white."""
    back, there = inverse(to_xyz(target)), to_xyz(primaries)
    return [[sum(back[r][k] * there[k][c] for k in range(3)) for c in range(3)] for r in range(3)]


def shoulder(peak):
    """BT.2390: light as it is up to a knee, then a smooth bend, so that `peak` still fits under the white of a normal screen."""
    top = pq_code(peak)
    most = pq_code(WHITE) / top
    knee = 1.5 * most - .5

    def bend(light):
        e = min(1, pq_code(light) / top)
        if e > knee:
            t = (e - knee) / (1 - knee)
            e = (2 * t ** 3 - 3 * t ** 2 + 1) * knee + (t ** 3 - 2 * t ** 2 + t) * (1 - knee) + (-2 * t ** 3 + 3 * t ** 2) * most
        return pq_light(e * top)
    return bend


def converter(profile, exposure=0.0):
    """Function from three recorded values (0 to 1) to three of Rec.709."""
    curve, primaries, _, _ = PROFILES[profile]
    matrix, luma = between(primaries), to_xyz(primaries)[1]
    lift, bend = 2 ** exposure, shoulder(1000 if profile in ('hlg', 'pq') else 2500)
    weights = to_xyz(REC709)[1]

    def convert(rgb):
        light = [curve(v) * lift for v in rgb]
        y = max(0.0, sum(a * b for a, b in zip(luma, light)))
        if profile != 'pq':
            # From the light of the scene to that of a screen in a dim room; both ways put diffuse white at 203 candela.
            size, reach = (1000, 1) if profile == 'hlg' else (WHITE, .9)
            scale = size / reach * (y / reach) ** .2
            light, y = [v * scale for v in light], y * scale
        if y <= 0:
            return 0.0, 0.0, 0.0
        shown = bend(y) / WHITE
        r = [v * shown / y for v in times(matrix, light)]
        grey = min(1.0, sum(a * b for a, b in zip(weights, r)))
        # A colour the smaller set cannot hold loses strength, not its tone.
        keep = 1.0
        for v in r:
            if v > 1 and v > grey:
                keep = min(keep, (1 - grey) / (v - grey))
            elif v < 0:
                keep = min(keep, grey / (grey - v))
        return tuple(min(1.0, max(0.0, grey + (v - grey) * keep)) ** (1 / 2.4) for v in r)
    return convert


def table(root, profile, exposure):
    """The conversion as a .cube file in the project's own work folder, made once."""
    folder = confined(root, '.framecut/tables')
    path = folder / f'{profile}{exposure:+.2f}-v{VERSION}.cube'
    if not path.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        convert, steps = converter(profile, exposure), [n / (POINTS - 1) for n in range(POINTS)]
        lines = [f'LUT_3D_SIZE {POINTS}', *('%.6f %.6f %.6f' % convert((r, g, b)) for b in steps for g in steps for r in steps)]
        handle, name = tempfile.mkstemp(dir=folder, suffix='.part')
        with os.fdopen(handle, 'w') as file:
            file.write('\n'.join(lines) + '\n')
        os.replace(name, path)
    return path


def quoted(path):
    """A path as a filter's value: once for the filter's own list, once for the whole chain."""
    inner = re.sub(r"([\\':])", r'\\\1', Path(path).as_posix())
    return re.sub(r"([\\'\[\],;])", r'\\\1', inner)


def camera_of(asset):
    """The setting in force: what was chosen, else what an HDR file says about itself."""
    if asset.get('camera'):
        return None if asset['camera'].get('profile') == 'none' else asset['camera']
    name = TAGS.get(asset['probe'].get('color_transfer')) if asset['kind'] != 'audio' else None
    return {'profile': name} if name else None


def check_camera(name, value, root=None, verify=False):
    require(isinstance(value, dict) and ('profile' in value) != ('lut' in value), f'{name}: camera needs a profile or a lut')
    keys(value, ('profile', 'exposure', 'lut', 'range'))
    if 'profile' in value:
        require(value['profile'] in (*PROFILES, 'none'), f"{name}: unknown camera profile; known are {', '.join(PROFILES)} and none")
        require('range' not in value, f'{name}: range belongs to a lut')
        number(value.get('exposure', 0), 'camera exposure', -3, 3)
        return
    require('exposure' not in value, f'{name}: exposure belongs to a profile')
    require(value.get('range', 'video') in ('video', 'full'), f'{name}: range is video or full')
    keys(value['lut'], ('path', 'sha256'), ('path', 'sha256'))
    require(isinstance(value['lut']['path'], str) and value['lut']['path'].lower().endswith('.cube') and isinstance(value['lut']['sha256'], str)
            and re.fullmatch(r'[a-f0-9]{64}', value['lut']['sha256']), f'{name}: lut needs the path of a .cube file and its sha256')
    if root is not None:
        path = confined(root, value['lut']['path'], True)
        require(not verify or file_hash(path) == value['lut']['sha256'], f'{name}: the .cube file changed', 'stale_source')


def camera_filters(root, asset, size):
    """Filters that give the picture at `size` in Rec.709 RGB; just the scaling for ordinary footage."""
    chosen, scale = camera_of(asset), f'scale={size[0]}:{size[1]}'
    if not chosen:
        return [scale]
    if 'lut' in chosen:
        path, as_stored = confined(root, chosen['lut']['path'], True), chosen.get('range') == 'full'
    else:
        path, as_stored = table(root, chosen['profile'], float(chosen.get('exposure', 0))), PROFILES[chosen['profile']][2]
    if as_stored:
        scale += ':in_range=pc'         # the maker's curve counts from code 0, and light above white is kept
    if chosen.get('profile') in ('hlg', 'pq') and asset['probe'].get('color_space', 'unknown') in ('unknown', 'unspecified', ''):
        scale += ':in_color_matrix=bt2020'
    return [scale + ':out_range=pc', 'format=gbrp16le', f'lut3d=file={quoted(path)}:interp=tetrahedral']


def lights(picture):
    """Mean and the 1st and 99th part of the brightness, 0 to 255, and the mean strength of the colour."""
    grey = picture.convert('L').histogram()
    whole, seen, ends = sum(grey), 0, []
    for level, count in enumerate(grey):
        seen += count
        while len(ends) < 2 and seen >= whole * (.01, .99)[len(ends)]:
            ends.append(level)
    strength = picture.convert('HSV').getchannel('S').histogram()
    return {'mean': round(sum(i * n for i, n in enumerate(grey)) / whole), 'dark': ends[0], 'bright': ends[1], 'colour': round(sum(i * n for i, n in enumerate(strength)) / whole)}


def plan_colour(project, names, root, sheet, profile=None, exposure=0.0, lut=None, values='video'):
    """The setting for some recordings, and a sheet that shows each of them as stored and as converted."""
    from PIL import Image, ImageDraw, ImageFont
    from fc_faces import source_pictures
    require(names and (profile is None) != (lut is None), 'Name the --profile of the camera or a --lut, not both')
    value = {'profile': profile, **({'exposure': exposure} if exposure else {})} if profile else {'lut': {'path': lut, 'sha256': file_hash(confined(root, lut, True))}, **({'range': values} if values != 'video' else {})}
    require(not (lut and exposure), '--exposure belongs to a profile')
    rows, seen, operations = [], {}, []
    for name in names:
        require(name in project['assets'] and project['assets'][name]['kind'] != 'audio', f'{name}: no such recording with a picture')
        check_camera(name, value, root)
        asset = project['assets'][name]
        length = 0 if asset['kind'] == 'image' else max(0, float(asset['probe']['duration']) - .3)
        for share in ((0,) if asset['kind'] == 'image' else (.15, .5, .85)):
            pair = [source_pictures(root, {**asset, 'camera': chosen}, share * length, .1, 10, 640)[0][1] for chosen in ({'profile': 'none'}, value)]
            rows.append((f'{name}  {share * length:.1f} s', pair))
            seen.setdefault(name, []).append({'seconds': round(share * length, 1), 'stored': lights(pair[0]), 'converted': lights(pair[1])})
        operations.append({'op': 'set_camera', 'id': name, 'value': value})
    wide, gap, bar = 480, 8, 22
    tall = [round(wide * pair[0].height / pair[0].width) for _, pair in rows[:24]]
    page = Image.new('RGB', (2 * wide + 3 * gap, gap + sum(h + bar + gap for h in tall)), (24, 24, 26))
    draw, y = ImageDraw.Draw(page), gap
    try:
        font = ImageFont.load_default(15)
    except TypeError:
        font = ImageFont.load_default()
    for (label, pair), h in zip(rows, tall):
        for n, (picture, state) in enumerate(zip(pair, ('as stored', 'converted'))):
            draw.text((gap + n * (wide + gap), y), f'{label}  {state}', fill=(255, 214, 90), font=font)
            page.paste(picture.resize((wide, h)), (gap + n * (wide + gap), y + bar))
        y += h + bar + gap
    sheet.parent.mkdir(parents=True, exist_ok=True)
    page.save(sheet, quality=90)
    return {'schema': 'framecut-camera/1', 'camera': value, 'what': PROFILES[profile][3] if profile in PROFILES else None, 'pictures': seen, 'operations': operations}
