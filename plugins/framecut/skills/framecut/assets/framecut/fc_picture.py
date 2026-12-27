"""Shared native image transforms for clip encoding and composited storyboard stills."""
import copy
import math
import os
import re
import select
import signal
import subprocess
import tempfile
import time
from fractions import Fraction
from pathlib import Path
from fc_core import FrameCutError, confined, ratio, require, source_clock, span_seconds
from fc_time import parameters, retime_expression, source_offset
from fc_jobs import checkpoint


EDGE = 1e-6             # float noise is not a pixel
REDUCE_BELOW = .9    # a source shrunk more than this is reduced with a proper filter while decoding
SEEK_AFTER, SEEK_LEAD = 5, 2    # seconds into a source from which it is worth seeking, and how early the decoding starts
SEEKABLE = ('.mp4', '.mov', '.m4v', '.mkv', '.webm')    # these keep an index of keyframes; a transport stream lands after the wanted one


# FFmpeg's quick conversion to RGB darkens the whole picture by about one level of 255 and repeats colour in blocks of two
# pixels; these flags take the exact one (measured 2026-12-24 with FFmpeg 6.1).
TO_RGB = 'scale=flags=bicubic+full_chroma_int+full_chroma_inp+accurate_rnd'



def spread():
    """Filters that add a fixed 8x8 pattern of less than one 8-bit step to a picture of 16 bits per channel. Rounded to 8 bits after that,
    the mean of a small area keeps the tones in between: a smooth sky from a 10-bit camera no longer falls into bands (measured
    2026-12-24: 0.26 of a level off before, 0.01 after; scale's own sws_dither does nothing on this path)."""
    place = '+'.join(f'{part}*mod(floor(X/{bit})+floor(Y/{bit}),2)+{part//2}*mod(floor(Y/{bit}),2)' for bit, part in ((1, 32), (2, 8), (4, 2)))
    value = f'32640+4*({place})+2'          # 32768 is no change, 256 is one step
    return ['format=gbrp16le', f"split[deep][one];[one]trim=end_frame=1,geq=r='{value}':g='{value}':b='{value}'[pattern];"
            '[deep][pattern]blend=all_mode=grainmerge:repeatlast=1']


def deep(asset):
    """More than 8 bits per channel in the recording. Pictures with transparency keep the direct way."""
    return bool(re.search(r'(p0?1[0246]|1[0246])(le|be)$', asset['probe'].get('pix_fmt', ''))) and not asset['probe'].get('has_alpha')


# From FFmpeg 8 the frames decide the colour tags of a file and `-color_trc` alone leaves them unknown, so frames are marked too.
TAGGED = 'setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709'

# Inner copies between the source and the delivery. A master is encoded once more, so its copies are finer.
STAGE = ('-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16', '-pix_fmt', 'yuv444p')
MASTER_STAGE = ('-c:v', 'libx264', '-preset', 'veryfast', '-crf', '8', '-pix_fmt', 'yuv444p10le')


def pillow():
    try:
        from PIL import Image
        return Image
    except ImportError as error:
        raise FrameCutError('missing_capability', 'Pillow is required for native transforms and storyboard stills; install it in the selected Python environment') from error


def effective_event(event, delivery):
    result = copy.deepcopy(event)
    framing = delivery.get('framing', {}).get(event['id'], {})
    result.update({k: v for k,v in framing.items() if k != 'keyframes'})
    result['keyframes'] = {**event.get('keyframes', {}), **framing.get('keyframes', {})}
    return result


def geometry(asset):
    p = asset['probe']
    width, height = p['width'], p['height']
    sar = Fraction(p.get('sar', '1:1').replace(':', '/')) if p.get('sar') not in (None, 'N/A', '0:1') else Fraction(1)
    width = max(2, round(width * sar))
    if abs(p.get('rotation', 0)) % 180 == 90:
        width, height = height, width
    scale = min(1, 4096/max(width, height))
    return max(2, round(width*scale)), max(2, round(height*scale))


def working_size(asset, event, delivery):
    """The size to decode at. A picture that ends up smaller is reduced here by FFmpeg's filtered scaler: the affine step below reads
    only a few neighbouring pixels, so taking a 4K source straight to 1080 left false patterns and shimmer in fine detail. The largest
    scale the event reaches decides, so a zoom never runs out of pixels and the size never changes inside a shot."""
    width, height = geometry(asset)
    event = effective_event(event, delivery)
    _, _, w, h = event.get('crop', [0, 0, 1, 1])
    fit = max if event.get('fit', delivery.get('fit', 'contain')) == 'cover' else min
    scale = fit(delivery['width']/(w*width), delivery['height']/(h*height))
    for name in ('zoom', 'scale'):
        scale *= max((point['value'] for point in event['keyframes'].get(name, [])), default=1)
    if scale > REDUCE_BELOW:
        return width, height
    return max(2, round(width*scale/2)*2), max(2, round(height*scale/2)*2)


def decode_command(root, asset, event, fps, frame=None, output=None, size=None, span=None):
    """FFmpeg's command for a clip's source pictures; `span` (first frame, frames) takes only a section of a long shot."""
    from fc_camera import camera_filters
    from fc_render import decimal
    from fc_shots import picture_input
    source = confined(root, asset['path'], True)
    args = ['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-threads', '2', '-filter_threads', '1', '-copyts']
    if asset['kind'] == 'image':
        args += ['-loop', '1', '-framerate', str(fps)]
    relative, length = span_seconds(asset, event, fps)
    tick, origin = source_clock(asset)
    first, count = span or (0, event['duration'])
    reached = relative + (source_offset(event, first, fps) if first else 0)
    if asset['kind'] != 'image' and reached > SEEK_AFTER and source.suffix.lower() in SEEKABLE:
        # Decode from a keyframe shortly before the clip, not from the start of a long recording. With -copyts the timestamps stay
        # the source's own, so the filters below pick exactly the same frames. FFmpeg counts -ss from the file's first stream, which is
        # never later than the picture's own start, so the seek can only be earlier.
        args += ['-ss', decimal(reached - SEEK_LEAD)]
    args += ['-protocol_whitelist', 'file,pipe', *picture_input(source, asset['probe'])]
    filters = []
    if asset['kind'] != 'image':
        if event.get('freeze'):
            filters += [f'trim=start={decimal(relative+origin)}', "select='eq(n,0)'", 'loop=loop=-1:size=1:start=0', f'setpts=N/({fps}*TB)']
        else:
            # AVI can have just one timestamp tick per picture. setpts truncates
            # 12.999999 to 12, dropping a picture before fps gets to sample it.
            coarse = tick * fps >= Fraction(1, 2)
            if coarse:
                filters.append('settb=intb/10000')
            filters += [f'trim=end={decimal(relative+origin+length)}',
                        retime_expression(event, fps, relative+origin, round_ticks=coarse)]
    else:
        filters += ['setpts=PTS-STARTPTS']
    width, height = size or geometry(asset)
    # fps rounds its starting point to the input clock. A fractional tick can tip a half-frame tie
    # the other way in a still or section. Begin on the preceding shared tick and discard the lead.
    skip = first % (tick * fps).numerator
    filters += [f'fps=fps={fps}:start_time={decimal(Fraction(first-skip)/fps)}',
                f'tpad=stop_mode=clone:stop_duration={decimal(Fraction(2)/fps)}', f'trim=start_frame={skip}:end_frame={skip+count}',
                *camera_filters(root, asset, (width, height)), 'setsar=1', TO_RGB,
                *([*spread(), TO_RGB] if deep(asset) else []), 'format=rgba']
    if frame is not None:
        # Every frame of a still is the same picture: take the first instead of decoding the file hundreds of times.
        filters += [f"select='eq(n,{0 if asset['kind'] == 'image' else frame})'"]
    args += ['-map', f'0:{asset["probe"]["video_index"]}', '-an', '-vf', ','.join(filters), '-fps_mode', 'passthrough',
             '-frames:v', str(count if frame is None else 1)]
    return args + (['-f', 'rawvideo', '-pix_fmt', 'rgba', 'pipe:1'] if output is None else ['-threads', '1', str(output)])


def transform(image, event, delivery, frame, alpha=False):
    event = effective_event(event, delivery)
    if event.get('_steady'):
        from fc_steady import hold
        image = hold(image, event['_steady'][frame])
    v = parameters(event, frame)
    return finish(place(image, event, delivery, frame, v), v['opacity'], alpha)


def still_frames(raw, size, event, delivery, alpha):
    """Frames of a source that does not change: only what differs from the frame before is computed again."""
    from fc_effects import moves
    source = pillow().frombytes('RGBA', size, raw)
    event = effective_event(event, delivery)
    moving = moves(event.get('effects', [])) or bool(event.get('_masks'))
    placed = done = place_key = done_key = None
    for frame in range(event['duration']):
        v = parameters(event, frame)
        key = (frame if moving else None, *(v[name] for name in sorted(v) if name not in ('opacity', 'gain_db')))
        if key != place_key:
            placed, place_key, done_key = place(source, event, delivery, frame, v), key, None
        if done_key != v['opacity']:
            done, done_key = finish(placed.copy(), v['opacity'], alpha).tobytes(), v['opacity']
        yield done


def place(image, event, delivery, frame, v):
    """The picture in the delivery frame. Only the pixels its visible part can reach are computed."""
    Image = pillow()
    from PIL import ImageOps
    from fc_effects import picture
    width, height = delivery['width'], delivery['height']
    # A guessed position can expose the subject in a preview or a review still.
    if event.get('_mask_gaps') and event['_mask_gaps'][frame]:
        return Image.new('RGBA', (width, height), (0, 0, 0, 255))
    if image.mode != 'RGBA':
        image = image.convert('RGBA')
    x,y,w,h = event.get('crop', [0,0,1,1])
    # A zoom/pan is local to the authored crop. No hidden subject tracking.
    cw, ch = w/v['zoom'], h/v['zoom']
    x += (w-cw)*v['pan_x']; y += (h-ch)*v['pan_y']
    iw, ih = image.size
    # The crop keeps its fractions of a pixel, or a slow push moves in steps. Drawing stops at its edge.
    left, top, cut_w, cut_h = x*iw, y*ih, cw*iw, ch*ih
    fit = event.get('fit', delivery.get('fit', 'contain'))
    scale = (max if fit == 'cover' else min)(width/cut_w, height/cut_h) * v['scale']
    center_x, center_y = width*(.5+v['x']), height*(.5+v['y'])
    middle_x, middle_y = left+cut_w/2, top+cut_h/2
    canvas = Image.new('RGBA', (width, height), (0,0,0,0))
    drawn = image.getchannel('A').getbbox()
    if drawn:
        drawn = (max(drawn[0], left), max(drawn[1], top), min(drawn[2], left+cut_w), min(drawn[3], top+cut_h))
    if drawn and drawn[2] > drawn[0] and drawn[3] > drawn[1]:
        angle = math.radians(v['rotation'])
        cos, sin = math.cos(angle), math.sin(angle)
        points = [((px-middle_x)*scale, (py-middle_y)*scale) for px in drawn[::2] for py in drawn[1::2]]
        xs = [center_x + px*cos - py*sin for px, py in points]
        ys = [center_y + px*sin + py*cos for px, py in points]
        region = (max(0, math.floor(min(xs)+EDGE)), max(0, math.floor(min(ys)+EDGE)),
                  min(width, math.ceil(max(xs)-EDGE)), min(height, math.ceil(max(ys)-EDGE)))
        size = (region[2]-region[0], region[3]-region[1])
        if min(size) > 0:
            if v['rotation'] % 360:
                a, b = cos/scale, sin/scale
                e, f = middle_x - a*center_x - b*center_y, middle_y + b*center_x - a*center_y
                part = trimmed(image, (left, top, left+cut_w, top+cut_h)).transform(size, Image.Transform.AFFINE,
                    (a, b, e+a*region[0]+b*region[1], -b, a, f-b*region[0]+a*region[1]), Image.Resampling.BICUBIC, fillcolor=(0,0,0,0))
            else:
                box = [middle_x + (region[0]-center_x)/scale, middle_y + (region[1]-center_y)/scale,
                       middle_x + (region[2]-center_x)/scale, middle_y + (region[3]-center_y)/scale]
                # An edge inside the frame: an empty border around the crop blends its last pixel instead of stopping hard.
                room = math.ceil(max(left-box[0], top-box[1], box[2]-left-cut_w, box[3]-top-cut_h, 0) - EDGE)
                source = image
                if room > 0:
                    x0, y0 = math.floor(left), math.floor(top)
                    source = image.crop((x0, y0, math.ceil(left+cut_w), math.ceil(top+cut_h)))
                    source = ImageOps.expand(source, room, (0,0,0,0))
                    box = [box[0]-x0+room, box[1]-y0+room, box[2]-x0+room, box[3]-y0+room]
                box = (max(0, box[0]), max(0, box[1]), min(source.width, box[2]), min(source.height, box[3]))
                part = source.resize(size, Image.Resampling.BICUBIC, box=box)
            if size == (width, height):
                canvas = part
            else:
                canvas.paste(part, region[:2])
    def area(mask):
        """A mask drawn where this frame shows its part of the recording."""
        from fc_mask import area as drawn_area, back, shapes
        angle = math.radians(v['rotation'])
        cos, sin = math.cos(angle), math.sin(angle)
        held = back(event['_steady'][frame], iw, ih) if event.get('_steady') else None
        def put(px, py):
            px, py = px*iw, py*ih
            if held:
                px, py = held(px, py)
            px, py = (px-middle_x)*scale, (py-middle_y)*scale
            return center_x + px*cos - py*sin, center_y + px*sin + py*cos
        return drawn_area(mask, shapes(mask, event, frame), (width, height), put, (iw*scale, ih*scale))
    return picture(canvas, event.get('effects', []), frame, area)


def trimmed(image, box):
    """The same picture with nothing outside the crop, for the rotated case."""
    box = tuple(round(value) for value in box)
    if box == (0, 0, *image.size):
        return image
    result = pillow().new('RGBA', image.size, (0,0,0,0))
    result.paste(image.crop(box), box[:2])
    return result


def finish(image, opacity, alpha):
    if opacity != 1:
        image.putalpha(image.getchannel('A').point([round(n*opacity) for n in range(256)]))
    if not alpha and image.getchannel('A').getextrema()[0] < 255:
        background = pillow().new('RGBA', image.size, (0,0,0,255))
        background.alpha_composite(image)
        image = background
    return image


def kill(process):
    if process.poll() is None:
        try:
            if os.name == 'posix': os.killpg(process.pid, signal.SIGKILL)
            else: process.kill()
        except ProcessLookupError:
            pass
    process.wait()


def transfer(fd, data_or_size, deadline, writing=False):
    """Bounded pipe I/O with cancellation and timeout on POSIX render workers."""
    remaining = len(data_or_size) if writing else data_or_size
    data, offset = bytearray(), 0
    while remaining:
        checkpoint()
        require(time.monotonic() < deadline, 'Native picture stage timed out', 'resource_limit')
        ready = select.select([] if writing else [fd], [fd] if writing else [], [], .2)
        if not ready[1 if writing else 0]:
            continue
        try:
            if writing:
                count = os.write(fd, memoryview(data_or_size)[offset:offset+min(65536,remaining)])
            else:
                block = os.read(fd, min(1048576, remaining))
                if not block:
                    break
                data.extend(block); count = len(block)
        except BlockingIOError:
            continue
        remaining -= count; offset += count
    return offset if writing else bytes(data)


def encode_clip(root, asset, event, delivery, fps, output, timeout, alpha=False, span=None):
    """A clip as a finished picture file; with `span` (first frame, frames) only that section of it."""
    Image = pillow()
    from fc_media import run
    from fc_mask import masked
    from fc_steady import steadied
    event = masked(root, asset, steadied(root, asset, event, fps), fps)
    if os.name != 'posix':
        # File-backed fallback avoids unsupported select() on Windows pipes.
        return encode_files(root, asset, event, delivery, fps, output, timeout, alpha, span)
    width,height = size = working_size(asset, event, delivery)
    still = asset['kind'] == 'image' or event.get('freeze')
    first, count = span or (0, event['duration'])
    deadline = time.monotonic()+timeout
    encoder_args = ['ffmpeg','-hide_banner','-nostdin','-v','error','-threads','2','-filter_threads','1',
                    '-f','rawvideo','-pix_fmt','rgba','-s',f'{delivery["width"]}x{delivery["height"]}', '-r',str(fps),'-i','pipe:0','-an']
    encoder_args += ['-c:v','qtrle','-pix_fmt','argb'] if alpha else ['-vf','scale=out_color_matrix=bt709:out_range=tv,'+TAGGED,*(MASTER_STAGE if delivery.get('master') else STAGE),'-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709']
    processes = []
    with tempfile.TemporaryFile() as decoder_log, tempfile.TemporaryFile() as encoder_log:
        try:
            decoder = subprocess.Popen(decode_command(root,asset,event,fps,0 if still else None,size=size,span=None if still else span), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=decoder_log, start_new_session=True)
            processes.append(decoder)
            encoder = subprocess.Popen([*encoder_args,str(output)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=encoder_log, start_new_session=True)
            processes.append(encoder)
            os.set_blocking(decoder.stdout.fileno(), False)
            os.set_blocking(encoder.stdin.fileno(), False)
            checkpoint('picture:'+event['id'], frame=first, total=event['duration'])
            def read():
                raw = transfer(decoder.stdout.fileno(), width*height*4, deadline)
                require(len(raw) == width*height*4, 'Source decoder returned an incomplete frame', 'render_failed')
                return raw
            frames = still_frames(read(), size, event, delivery, alpha) if still else (
                transform(Image.frombytes('RGBA', size, read()), event, delivery, frame, alpha).tobytes() for frame in range(first, first+count))
            for frame, data in enumerate(frames, first):
                transfer(encoder.stdin.fileno(), data, deadline, True)
                checkpoint(frame=frame+1, total=event['duration'])
            encoder.stdin.close()
            decoder.stdout.close()
            for process in processes:
                process.wait(timeout=max(.1,deadline-time.monotonic()))
            if decoder.returncode or encoder.returncode:
                decoder_log.seek(0); encoder_log.seek(0)
                raise FrameCutError('render_failed', (decoder_log.read()+encoder_log.read()).decode('utf-8','replace')[-2000:])
        except (OSError, subprocess.TimeoutExpired) as error:
            raise FrameCutError('render_failed', str(error)) from error
        finally:
            for process in processes:
                kill(process)


def encode_files(root, asset, event, delivery, fps, output, timeout, alpha, span=None):
    from fc_media import run, ffmpeg
    Image = pillow()
    with tempfile.TemporaryDirectory(prefix='frames-', dir=Path(output).parent) as tmp:
        directory = Path(tmp)
        size = working_size(asset, event, delivery)
        first, count = span or (0, event['duration'])
        require(count*(delivery['width']*delivery['height']+math.prod(size))*4 < 512*1024**2,
                'File-backed transform exceeds 512 MiB; split the requested interval', 'resource_limit')
        run(decode_command(root, asset, event, fps, output=directory/'source-%08d.png', size=size, span=span), timeout)
        for frame in range(first, first+count):
            checkpoint('picture:'+event['id'], frame=frame, total=event['duration'])
            with Image.open(directory/f'source-{frame-first+1:08d}.png') as image:
                transformed = transform(image, event, delivery, frame, alpha)
            transformed.save(directory/f'render-{frame-first+1:08d}.png')
        encoding = ['-c:v','qtrle','-pix_fmt','argb'] if alpha else ['-vf','scale=out_color_matrix=bt709:out_range=tv,'+TAGGED,*(MASTER_STAGE if delivery.get('master') else STAGE),'-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709']
        ffmpeg(['-framerate',str(fps),'-i',str(directory/'render-%08d.png'),'-frames:v',str(count),*encoding,str(output)], timeout)


def clip_frame(root, asset, event, delivery, fps, frame, timeout, alpha=False, still_cache=None, *, decoded=None):
    from fc_media import run
    from fc_mask import masked
    from fc_steady import steadied
    event = masked(root, asset, steadied(root, asset, event, fps), fps)
    Image = pillow()
    # decode_command already ends in RGBA. One frame at the 4096 working limit fits run's 64 MiB cap.
    still = asset['kind'] == 'image' or event.get('freeze')
    size = working_size(asset, event, delivery)
    raw = decoded
    if raw is None:
        command = decode_command(root, asset, event, fps, 0 if still else None, size=size, span=None if still else (frame, 1))
        # The same hold can have many structural moments. Reuse only the last source picture in this board.
        if still and still_cache is not None:
            key = tuple(command)
            if key not in still_cache:
                still_cache.clear()
                still_cache[key] = run(command, timeout, binary=True)[0]
            raw = still_cache[key]
        else:
            raw, _ = run(command, timeout, binary=True)
    require(len(raw) == size[0] * size[1] * 4, 'Requested frame could not be decoded', 'render_failed')
    return transform(Image.frombytes('RGBA', size, raw), event, delivery, frame, alpha)


def clip_samples(root, asset, event, delivery, fps, frames, timeout, alpha=False):
    """Review moments in order. Decode neighbours together, transform each on its own animation clock."""
    from bisect import bisect_left
    from fc_media import run
    size = working_size(asset, event, delivery)
    one = size[0] * size[1] * 4
    # A short burst saves a seek at each side of a cut. Keep large views and distant samples independent.
    burst = min(1 + round(fps * .15), (8 * 1024 * 1024) // one)
    if asset['kind'] == 'image' or event.get('freeze'):
        burst = 1
    hold, i = {}, 0
    while i < len(frames):
        first = frames[i]
        stop = bisect_left(frames, first + burst, i + 1)
        count = frames[stop - 1] - first + 1
        raw = None
        if count > 1:
            command = decode_command(root, asset, event, fps, size=size, span=(first, count))
            raw, _ = run(command, timeout, binary=True)
            if len(raw) != count * one:
                raw = None   # Retry incomplete spans as individual frames.
        for frame in frames[i:stop]:
            offset = (frame - first) * one
            decoded = raw[offset:offset + one] if raw is not None else None
            yield clip_frame(root, asset, event, delivery, fps, frame, timeout, alpha, still_cache=hold, decoded=decoded)
        i = stop
