"""Where a marked thing goes from frame to frame. Needs numpy; knows nothing of FrameCut.

    python mask_follow.py clip.gray WIDTH HEIGHT START X Y W H out.json      (the box in pixels of these frames)

The marked patch is looked for near its last place, at a few sizes, by how alike the patterns are whatever the light. The frame
before says where to look; the known looks of the thing (the marked one first) say whether it is there and where exactly, so the
place does not drift and a hand in front of it is not taken for it."""
import json
import sys

import numpy as np

COARSE, FINE = 20, 40       # points along the longer side of the patch, for the search and for the exact place
SURE, AGAIN, RENEW = .6, .7, .85


def halves(p):
    out = [p.astype(np.float32)]
    while min(out[-1].shape) > 24:
        a = out[-1][:out[-1].shape[0] // 2 * 2, :out[-1].shape[1] // 2 * 2]
        out.append((a[::2, ::2] + a[1::2, ::2] + a[::2, 1::2] + a[1::2, 1::2]) / 4)
    return out


def look(levels, x, y, step):
    """The picture at (x, y), taken from the copy whose pixels are about as large as the step between the points."""
    k = int(np.clip(np.floor(np.log2(max(step, 1)) + .3), 0, len(levels) - 1))
    p, f = levels[k], 2 ** k
    h, w = p.shape
    px, py = np.clip((x + .5) / f - .5, 0, w - 1.002), np.clip((y + .5) / f - .5, 0, h - 1.002)
    ix, iy = px.astype(np.int32), py.astype(np.int32)
    fx, fy = px - ix, py - iy
    at, flat = iy * w + ix, p.ravel()
    return (flat[at] * (1 - fx) + flat[at + 1] * fx) * (1 - fy) + (flat[at + w] * (1 - fx) + flat[at + w + 1] * fx) * fy


def points(box, n):
    w, h = box
    nx, ny = max(6, round(n * w / max(w, h))), max(6, round(n * h / max(w, h)))
    return np.meshgrid(((np.arange(nx) + .5) / nx - .5) * w, ((np.arange(ny) + .5) / ny - .5) * h), max(w, h) / n


def plain(v):
    v = v - v.mean()
    return v / (np.sqrt((v * v).sum()) + 1e-3 * v.size ** .5 + 1e-6)


def patch(levels, box, place, n):
    (gx, gy), step = points(box, n)
    x, y, s = place
    return look(levels, x + gx * s, y + gy * s, step * s)


def search(levels, box, pattern, place, reach):
    """The best place within `reach` boxes of the last one, on the coarse points."""
    (gx, gy), step = points(box, COARSE)
    ny, nx = gx.shape
    x, y, s0 = place
    best = (-1, place)
    for s in (s0 * .94, s0, s0 * 1.06):
        dx, dy = (gx[0, 1] - gx[0, 0]) * s, (gy[1, 0] - gy[0, 0]) * s
        rx, ry = max(2, int(np.ceil(reach * nx))), max(2, int(np.ceil(reach * ny)))
        wide, tall = (np.arange(nx + 2 * rx) - (nx - 1) / 2 - rx) * dx + x, (np.arange(ny + 2 * ry) - (ny - 1) / 2 - ry) * dy + y
        area = look(levels, *np.meshgrid(wide, tall), step * s)
        views = np.lib.stride_tricks.sliding_window_view(area, (ny, nx))
        middle = views.mean((2, 3), keepdims=True)
        size = np.sqrt(((views - middle) ** 2).sum((2, 3)))
        score = np.einsum('abcd,cd->ab', views, pattern) / (size + 1e-3 * pattern.size ** .5 + 1e-6)
        # Of two equally good places the nearer one, so a repeating pattern does not jump.
        far = np.hypot(*np.meshgrid(np.arange(-rx, rx + 1) / rx, np.arange(-ry, ry + 1) / ry))
        k = np.unravel_index(np.argmax(score - .04 * far), score.shape)
        if score[k] - (.01 if s != s0 else 0) > best[0]:
            best = (float(score[k]), (x + (k[1] - rx) * dx, y + (k[0] - ry) * dy, s))
    return best


def settle(levels, box, pattern, place):
    """The place to a fraction of a pixel: shift and size that bring the fine points together."""
    (gx, gy), step = points(box, FINE)
    x, y, s = place
    for _ in range(10):
        d = max(.5, step * s / 2)
        here = look(levels, x + gx * s, y + gy * s, step * s)
        sx = (look(levels, x + gx * s + d, y + gy * s, step * s) - look(levels, x + gx * s - d, y + gy * s, step * s)) / (2 * d)
        sy = (look(levels, x + gx * s, y + gy * s + d, step * s) - look(levels, x + gx * s, y + gy * s - d, step * s)) / (2 * d)
        size = np.sqrt(((here - here.mean()) ** 2).sum()) + 1e-6
        off = plain(here) - pattern
        a = np.stack([(g - g.mean()).ravel() / size for g in (sx, sy, sx * gx + sy * gy)], 1)
        move = np.linalg.lstsq(a.T @ a + np.diag([1e-9, 1e-9, 1e-7]), -a.T @ off.ravel(), rcond=None)[0]
        limit = max(box) * s * .1
        move[:2] = np.clip(move[:2], -limit, limit)
        x, y, s = x + move[0], y + move[1], s + float(np.clip(move[2], -.05, .05))
        if np.hypot(*move[:2]) < .01:
            break
    return float((plain(patch(levels, box, (x, y, s), FINE)) * pattern).sum()), (float(x), float(y), float(s))


def follow(frames, start, box):
    """[(x, y, size, sure)] for every frame; `sure` is 0 where the thing was not found."""
    x, y, w, h = box
    size, origin = (w, h), (x + w / 2, y + h / 2, 1.0)
    result = [None] * len(frames)
    result[start] = (*origin, 1.0)
    for way in (range(start + 1, len(frames)), range(start - 1, -1, -1)):
        def taken(levels, place):
            return [plain(patch(levels, size, place, n)) for n in (COARSE, FINE)]
        views = [taken(halves(frames[start]), origin)]          # how the thing has looked; the first one stays
        latest, place, speed, missing, history = views[0], origin, (0.0, 0.0), 0, []
        for n in way:
            levels = halves(frames[n])
            if missing:
                found = max((search(levels, size, v[0], place, min(2.0, .5 + .1 * missing)) for v in views), key=lambda r: r[0])[1]
            else:
                found = search(levels, size, latest[0], (place[0] + speed[0], place[1] + speed[1], place[2]), .5)[1]
            close, there = settle(levels, size, latest[1], found) if not missing else (0, found)
            # A known look decides: something that slides in front of the thing resembles the frame before, but no known look.
            sure, exact = max((settle(levels, size, v[1], there) for v in views), key=lambda r: r[0])
            inside = 0 <= exact[0] < frames.shape[2] and 0 <= exact[1] < frames.shape[1] and .1 < exact[2] < 10
            if not inside or sure < (AGAIN if missing else SURE) or not (.4 if missing else .8) < exact[2] / place[2] < (2.5 if missing else 1.25):
                missing += 1
                history = []
                result[n] = (*place, 0.0)
                continue
            speed = (0.0, 0.0) if missing else (exact[0] - place[0], exact[1] - place[1])
            place, missing, latest = exact, 0, taken(levels, exact)
            history = [*history[-9:], (close, sure)]
            # It turns or the light changes, slowly: from frame to frame nearly the same, and less and less like the known looks.
            if sure < RENEW and len(history) == 10 and min(c for c, _ in history[1:]) > .9 and max(a[1] - b[1] for a, b in zip(history, history[1:])) < .06:
                views = [views[0], *views[1:][-3:], latest]
                history = []
            result[n] = (*place, round(sure, 3))
    return result


def main(raw, width, height, start, x, y, w, h, out):
    frames = np.memmap(raw, np.uint8, 'r').reshape(-1, int(height), int(width))
    json.dump(follow(frames, int(start), tuple(float(v) for v in (x, y, w, h))), open(out, 'w'))


if __name__ == '__main__':
    main(*sys.argv[1:])
