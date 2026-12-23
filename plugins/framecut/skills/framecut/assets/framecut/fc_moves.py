"""Camera-move transitions drawn by FrameCut itself, with motion blur: whip pans and zooms through the cut.

The storyboard still and the rendered frame come from the same function, so what was approved is what is rendered. The blur is
the average of the picture along the path the camera covers while the shutter is open, not a blur filter laid on top."""
from __future__ import annotations

MOVES = {'whip_left': (-1, 0), 'whip_right': (1, 0), 'whip_up': (0, -1), 'whip_down': (0, 1), 'zoom_in': 1, 'zoom_out': -1}
SHUTTER = .5            # part of a frame during which light is collected (a 180 degree shutter)
SAMPLES = 24            # most pictures averaged into one blurred frame
DEPTH = 2.6             # how far a zoom travels before the next shot takes over


def ease(p):
    """Slow start, fastest in the middle, slow end: a hand that whips the camera and lands it."""
    p = min(1.0, max(0.0, p))
    return 4 * p**3 if p < .5 else 1 - 4 * (1 - p)**3


def average(Image, pictures):
    result = None
    for n, picture in enumerate(pictures, 1):
        result = picture if result is None else Image.blend(result, picture, 1 / n)
    return result


def whip(Image, outgoing, incoming, start, end, direction):
    """Both shots side by side on one strip; the view slides from the first to the second."""
    w, h = outgoing.size
    dx, dy = direction
    size = w if dx else h
    count = max(1, min(SAMPLES, round(abs(end - start) * size / 6) + 1))

    def at(position):
        shift = round(position * size)
        view = Image.new('RGB', (w, h))
        view.paste(outgoing, (dx * shift, dy * shift))
        view.paste(incoming, (dx * (shift - size), dy * (shift - size)))
        return view
    blurred = average(Image, [at(start + (end - start) * (i + .5) / count) for i in range(count)])
    gap = abs(end - start) * size / count
    if gap > 2:         # too far between two samples to melt together: smooth that distance along the path only
        thin = (max(2, round(w / gap)), h) if dx else (w, max(2, round(h / gap)))
        blurred = blurred.resize(thin, Image.Resampling.BOX).resize((w, h), Image.Resampling.BILINEAR)
    return blurred


def scaled(Image, picture, scale):
    """The picture at a scale around its centre; below 1 its mirrored copies fill the edges, so no border shows."""
    w, h = picture.size
    if scale >= 1:
        cw, ch = w / scale, h / scale
        return picture.resize((w, h), Image.Resampling.BILINEAR, ((w - cw) / 2, (h - ch) / 2, (w + cw) / 2, (h + ch) / 2))
    sw, sh = max(2, round(w * scale)), max(2, round(h * scale))
    small = picture.resize((sw, sh), Image.Resampling.BILINEAR)
    turned = small.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    x0, y0 = (w - sw) // 2, (h - sh) // 2
    view = Image.new('RGB', (w, h))
    for row in range(-(-y0 // sh) * -1, (h - y0) // sh + 1):
        for column in range(-(-x0 // sw) * -1, (w - x0) // sw + 1):
            tile = turned if column % 2 else small
            view.paste(tile.transpose(Image.Transpose.FLIP_TOP_BOTTOM) if row % 2 else tile, (x0 + column * sw, y0 + row * sh))
    return view


def zoom(Image, outgoing, incoming, start, end, direction):
    """One push: the first shot grows past the frame, the next one arrives from inside the same movement."""
    count = max(1, min(SAMPLES, round(abs(end - start) * 80) + 1))

    def scales(position):
        first, second = DEPTH ** position, DEPTH ** (position - 1)
        return (first, second) if direction > 0 else (1 / first, 1 / second)

    def at(position):
        first, second = scales(position)
        mix = min(1.0, max(0.0, (position - .35) / .3))
        if mix <= 0:
            return scaled(Image, outgoing, first)
        if mix >= 1:
            return scaled(Image, incoming, second)
        return Image.blend(scaled(Image, outgoing, first), scaled(Image, incoming, second), mix)
    return average(Image, [at(start + (end - start) * (i + .5) / count) for i in range(count)])


def move(Image, outgoing, incoming, frame, overlap, style):
    """Frame `frame` of a transition of `overlap` frames; frame 0 is still the first shot, the frame after the last is the second."""
    half = SHUTTER / 2
    start, end = ease((frame - half) / overlap), ease((frame + half) / overlap)
    outgoing, incoming = outgoing.convert('RGB'), incoming.convert('RGB')
    return (whip if style.startswith('whip') else zoom)(Image, outgoing, incoming, start, end, MOVES[style])


def encode_move(before, first, after, overlap, style, width, height, fps, output, timeout):
    """The frames of the move as a clip of its own, from the two shots as already encoded for this delivery."""
    from fc_media import ffmpeg
    from fc_picture import pillow
    import tempfile
    from pathlib import Path
    Image = pillow()
    with tempfile.TemporaryDirectory(prefix='move-', dir=Path(output).parent) as tmp:
        folder = Path(tmp)
        for name, source, start in (('a', before, first), ('b', after, 0)):
            ffmpeg(['-i', str(source), '-an', '-vf', f'trim=start_frame={start}:end_frame={start + overlap},setpts=PTS-STARTPTS,scale=in_color_matrix=bt709:in_range=tv,format=rgb24',
                    '-fps_mode', 'passthrough', '-start_number', '0', str(folder / f'{name}%04d.png')], timeout)
        for frame in range(overlap):
            with Image.open(folder / f'a{frame:04d}.png') as one, Image.open(folder / f'b{frame:04d}.png') as two:
                move(Image, one, two, frame, overlap, style).save(folder / f'm{frame:04d}.png', compress_level=1)
        ffmpeg(['-framerate', str(fps), '-start_number', '0', '-i', str(folder / 'm%04d.png'), '-an', '-frames:v', str(overlap),
                '-vf', 'scale=out_color_matrix=bt709:out_range=tv', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '12', '-pix_fmt', 'yuv444p',
                '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', str(output)], timeout)
