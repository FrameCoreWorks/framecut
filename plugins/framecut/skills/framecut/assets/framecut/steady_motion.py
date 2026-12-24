"""How the camera moved between the frames of a clip, and the calmer path to show instead. Needs numpy; knows nothing of FrameCut.

    python steady_motion.py clip.gray WIDTH HEIGHT RATE out.json calm|still [strength]

A picture is matched to the one before it whole, not by points: the shift, turn and size that make most of it agree, from coarse
to fine. Whatever moves by itself (a person, a car) disagrees and loses its weight. Positions are in picture heights from the centre."""
import json
import sys

import numpy as np

LEVELS, ROUNDS = 4, 12


def smooth(p):
    """A light blur before halving."""
    p = np.pad(p, 1, 'edge')
    p = (p[:-2] + 2 * p[1:-1] + p[2:]) / 4
    return (p[:, :-2] + 2 * p[:, 1:-1] + p[:, 2:]) / 4


def pyramid(p):
    out = [smooth(p.astype(np.float32))]
    while len(out) < LEVELS and min(out[-1].shape) >= 40:
        a = out[-1][:out[-1].shape[0] // 2 * 2, :out[-1].shape[1] // 2 * 2]
        out.append(smooth((a[::2, ::2] + a[1::2, ::2] + a[::2, 1::2] + a[1::2, 1::2]) / 4))
    return out


def grid(shape):
    h, w = shape
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    return (x + .5 - w / 2) / h, (y + .5 - h / 2) / h


def look(p, x, y):
    """The picture at (x, y), between pixels, and where that lies inside it."""
    h, w = p.shape
    px, py = x * h + w / 2 - .5, y * h + h / 2 - .5
    inside = (px >= 0) & (py >= 0) & (px < w - 1.001) & (py < h - 1.001)
    px, py = np.clip(px, 0, w - 1.002), np.clip(py, 0, h - 1.002)
    ix, iy = px.astype(np.int32), py.astype(np.int32)
    fx, fy = px - ix, py - iy
    at = iy * w + ix
    f = p.ravel()
    return (f[at] * (1 - fx) + f[at + 1] * fx) * (1 - fy) + (f[at + w] * (1 - fx) + f[at + w + 1] * fx) * fy, inside


def telling(power, cells=8):
    """The points worth asking: the clearest quarter of every part of the picture, so one strong outline cannot speak for all."""
    h, w = power.shape
    keep = np.zeros(power.shape, bool)
    for y in range(0, h, max(1, -(-h // cells))):
        for x in range(0, w, max(1, -(-w // cells))):
            part = power[y:y + -(-h // cells), x:x + -(-w // cells)]
            at = int(part.size * .75)
            keep[y:y + part.shape[0], x:x + part.shape[1]] = part > max(np.partition(part.ravel(), at)[at], 4.0)
    return keep


def around(shape):
    """How much each place says about the camera. People stand in the middle and reach the lower edge; the sides and the top show the
    room. The middle still counts a little, for a picture that has nothing at its sides."""
    x, y = grid(shape)
    side = np.clip((np.abs(x) * shape[0] / shape[1] - .22) / .06, 0, 1)
    top = np.clip((-.3 - y) / .06, 0, 1)
    return .04 + .96 * np.maximum(side, top)


def typical(values, trust):
    """The median where every value has a say of its own size."""
    order = np.argsort(values)
    told = np.cumsum(trust[order])
    return values[order[np.searchsorted(told, told[-1] / 2)]]


def match(still, moved, start=(0, 0, 0, 0)):
    """(a, b, tx, ty): the point (x, y) of `still` is at ((1+a)x - by + tx, bx + (1+a)y + ty) in `moved`; and the share that agrees."""
    m = np.array(start, float)
    agree = 0.0
    for level in range(len(still) - 1, -1, -1):
        s, p = still[level], moved[level]
        x, y = grid(s.shape)
        gy, gx = np.gradient(s)
        keep = telling(gx * gx + gy * gy)
        if keep.sum() < 40:
            continue
        s, x, y, gx, gy, trust = (v[keep] for v in (s, x, y, gx, gy, around(s.shape)))
        # Every point says how far it moved along its own slope, in pixels; a hard edge does not count more than a soft one.
        slope = np.sqrt(gx * gx + gy * gy + 9)
        gx, gy = gx / slope, gy / slope
        high = p.shape[0]
        steer = np.stack([gx * x + gy * y, gy * x - gx * y, gx, gy], 1) * high
        for _ in range(ROUNDS):
            seen, inside = look(p, (1 + m[0]) * x - m[1] * y + m[2], m[1] * x + (1 + m[0]) * y + m[3])
            off = seen - s
            if inside.sum() < 40:
                break
            off = (off - typical(off[inside], trust[inside])) / slope            # the light may change
            size = min(max(.08, 1.4826 * typical(np.abs(off[inside]), trust[inside])), .6)
            weight = trust * np.where(inside, np.maximum(0, 1 - (off / (4 * size)) ** 2) ** 2, 0)
            left = (steer * weight[:, None]).T @ steer
            step = np.linalg.solve(left + np.eye(4) * 1e-6 * np.trace(left), steer.T @ (weight * off))
            # What `still` lacks, undone in `moved`: inverse composition of two small turns.
            z, d = complex(1 + m[0], m[1]), complex(1 + step[0], step[1])
            z2 = z / d
            t = complex(m[2], m[3]) - z2 * complex(step[2], step[3])
            m = np.array([z2.real - 1, z2.imag, t.real, t.imag])
            if np.abs(step).max() * high < .004:
                break
        if inside.sum() >= 40:
            agree = float((trust * inside * (np.abs(off) < .25)).sum() / trust.sum())
    return m, agree


def path_of(frames):
    """The camera's place at every frame against the first, as two complex numbers: turn-and-size z, and shift t."""
    before, z, t = pyramid(frames[0]), [1 + 0j], [0j]
    agree, last = [1.0], np.zeros(4)
    for frame in frames[1:]:
        now = pyramid(frame)
        m, sure = match(before, now, last)
        if sure < .85:
            other, again = match(before, now)
            if again > sure:
                m, sure = other, again
        if sure < .4 or abs(complex(m[2], m[3])) > .35 or abs(complex(m[0], m[1])) > .25:
            m = np.zeros(4)                                      # a cut, a flash or black: do not invent a move
            sure = 0.0
        q = complex(1 + m[0], m[1])
        z.append(q * z[-1])
        t.append(q * t[-1] + complex(m[2], m[3]))
        agree.append(sure)
        before, last = now, m * .5
    return np.array(z), np.array(t), np.array(agree)


def anchored(frames, z, t):
    """The same way measured against one picture from the middle, so small errors cannot add up over a shot that stays in place."""
    middle = len(frames) // 2
    home, z, t = pyramid(frames[middle]), z.copy(), t.copy()
    first_z, first_t = z[middle], t[middle]
    for i, frame in enumerate(frames):
        rough = z[i] / first_z
        shift = t[i] - rough * first_t
        m, sure = match(home, pyramid(frame), (rough.real - 1, rough.imag, shift.real, shift.imag))
        if sure > .6 and abs(complex(m[2], m[3]) - shift) < .05:
            q = complex(1 + m[0], m[1])
            z[i], t[i] = q * first_z, q * first_t + complex(m[2], m[3])
    return z, t


def calmer(v, width):
    """A Gaussian mean over time; past the ends the path goes on mirrored through its last point, so a pan does not brake."""
    reach = min(len(v) - 1, int(3 * width) + 1)
    if reach < 1:
        return v.copy()
    k = np.exp(-.5 * (np.arange(-reach, reach + 1) / width) ** 2)
    k /= k.sum()
    long = np.concatenate([2 * v[0] - v[reach:0:-1], v, 2 * v[-1] - v[-2:-reach - 2:-1]])
    return np.convolve(long, k, 'valid')


def fits(z, t, zoom, wide):
    """Whether the four corners of the calm frame lie inside the picture."""
    ok = np.ones(len(z), bool)
    for x in (-wide / 2, wide / 2):
        for y in (-.5, .5):
            p = z * complex(x, y) / zoom + t
            ok &= (np.abs(p.real) <= wide / 2 + 1e-9) & (np.abs(p.imag) <= .5 + 1e-9)
    return ok


def shake(z, t, rate):
    """Trembling in picture heights: what is left of the path without its slow part, and the jump from frame to frame."""
    if len(t) < 3:
        return 0.0
    slow = calmer(t, .5 * rate)
    corner = np.abs(t - slow) + .5 * np.abs(np.unwrap(np.angle(z)) - calmer(np.unwrap(np.angle(z)), .5 * rate))
    return float(np.sqrt(np.mean(corner ** 2)))


def plan(z, t, rate, wide, still=False, seconds=.6, most=1.15):
    """Where each shown frame lies in its picture (z, t) and the zoom that hides the edges."""
    turn, size = np.unwrap(np.angle(z)), np.log(np.abs(z))
    if still:
        middle = len(t) // 2
        want = np.full(len(t), np.exp(np.median(size) + 1j * np.median(turn))), np.full(len(t), np.median(t.real) + 1j * np.median(t.imag))
    else:
        want = np.exp(calmer(size, seconds * rate) + 1j * calmer(turn, seconds * rate)), calmer(t.real, seconds * rate) + 1j * calmer(t.imag, seconds * rate)
    # The shown frame is the calm one; its point p is the scene point (p - want_t) / want_z, which the picture holds at z s + t.
    rz = z / want[0]
    rt = t - rz * want[1]
    log = np.log(rz)

    def part(k):
        return np.exp(k * log), k * rt
    zoom = 1.0
    while zoom < most and not fits(rz, rt, zoom, wide).all():
        zoom += .0025
    zoom = min(zoom, most)
    k = np.ones(len(t))
    if not fits(rz, rt, zoom, wide).all():
        low, high = np.zeros(len(t)), np.ones(len(t))
        for _ in range(20):
            mid = (low + high) / 2
            good = fits(*part(mid), zoom, wide)
            low, high = np.where(good, mid, low), np.where(good, high, mid)
        low = np.where(fits(rz, rt, zoom, wide), 1, low)
        # The weakest frame near by decides, softened, so the help fades in and out instead of switching.
        reach = max(1, int(rate * .4))
        near = np.lib.stride_tricks.sliding_window_view(np.pad(low, reach, 'edge'), 2 * reach + 1).min(1)
        soft = np.hanning(2 * reach + 3)[1:-1]
        k = np.minimum(low, np.convolve(np.pad(near, reach, 'edge'), soft / soft.sum(), 'valid'))
    pz, pt = part(k)
    return pz, pt, zoom, k


def main(raw, w, h, rate, out, mode='calm', seconds=.6, most=1.15):
    w, h, rate = int(w), int(h), float(rate)
    frames = np.memmap(raw, np.uint8, 'r').reshape(-1, h, w)
    z, t, agree = path_of(frames)
    if mode == 'still':
        z, t = anchored(frames, z, t)
    pz, pt, zoom, k = plan(z, t, rate, w / h, mode == 'still', float(seconds), float(most))
    # What the camera seems to do afterwards: the scene point 0 of the first frame, seen in the shown frame.
    after_z, after_t = z / pz, (t - pt) / pz
    result = {'zoom': round(zoom, 4), 'agree': round(float(np.median(agree)), 3), 'lost': int((agree == 0).sum()), 'help': round(float(k.min()), 3),
              'before': shake(z, t, rate), 'after': shake(after_z, after_t, rate),
              'path': [[round(float(v), 7) for v in (a.real / zoom, a.imag / zoom, b.real, b.imag)] for a, b in zip(pz, pt)]}
    with open(out, 'w', encoding='utf-8') as file:
        json.dump(result, file)


if __name__ == '__main__':
    main(*sys.argv[1:])
