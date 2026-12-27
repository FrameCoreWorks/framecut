"""Where the faces are: YuNet, a small open model that ships with FrameCut, run on this machine by a Python that has onnxruntime.

It finds faces and five points on each (eyes, nose, corners of the mouth). It does not know whose face it is, what it expresses
or whether the eyes are open: for that there are the close-ups on the sheets. No picture leaves the machine."""
from __future__ import annotations

import json
import math
import sys
import tempfile
from pathlib import Path

SIDE = 640                      # the model reads squares of this size
SIZES = (640, 224)              # each picture twice: a face that fills the frame is only found when it is made smaller
SURE = .8                       # real faces came out at .88 and more, a badge and a microphone at .75
SAME = .35                      # overlap from which two boxes are one face
SMALL = .22                     # a face under this share of the largest one is somebody in the background
TURNED = .22                    # nose this far (in eye distances) off the middle of the eyes: the head is turned
MODEL = Path(__file__).resolve().parents[1] / 'face/face_detection_yunet_2023mar.onnx'
PLAN = 'Finding faces needs onnxruntime (about 25 MB with numpy): after the user agrees, `pip install onnxruntime==1.29.0 numpy` in a virtual environment and pass its Python with --python'


def find_faces(pictures, python=None, timeout=600, small=None):
    """For each picture the faces in it, largest first; every position is a share of the picture's width or height.
    Faces under `small` of the largest one are left out as people in the background."""
    from PIL import Image
    from fc_core import FrameCutError, require
    from fc_media import run
    if not pictures:
        return []
    require(MODEL.is_file(), 'The face model is missing from this copy of FrameCut', 'missing_capability')
    with tempfile.TemporaryDirectory(prefix='framecut-faces-') as temp:
        raw, out = Path(temp) / 'squares.rgb', Path(temp) / 'faces.json'
        scales = []
        with raw.open('wb') as file:
            for picture in pictures:
                for size in SIZES:
                    scale = size / max(picture.size)
                    fitted = picture.convert('RGB').resize((max(1, round(picture.width * scale)), max(1, round(picture.height * scale))), Image.Resampling.BILINEAR)
                    square = Image.new('RGB', (SIDE, SIDE), (114, 114, 114))
                    square.paste(fitted, (0, 0))
                    file.write(square.tobytes())
                    scales.append(fitted.size)
        try:
            run([str(Path(python or sys.executable).absolute()), str(Path(__file__).resolve()), str(raw), str(MODEL), str(out)], timeout)
        except FrameCutError as error:
            if 'No module named' in str(error):
                raise FrameCutError('missing_capability', PLAN) from error
            raise
        found = json.loads(out.read_text())
    result = []
    for n in range(len(pictures)):
        faces = []
        for (w, h), rows in zip(scales[n * len(SIZES):], found[n * len(SIZES):(n + 1) * len(SIZES)]):
            faces += [face(row, w, h) for row in rows]
        kept = []
        for one in sorted(faces, key=lambda f: -f['score']):
            if all(overlap(one['box'], other['box']) < SAME for other in kept):
                kept.append(one)
        kept.sort(key=lambda f: -f['box'][3])
        result.append([f for f in kept if f['box'][3] > (SMALL if small is None else small) * kept[0]['box'][3]])
    return result


def source_pictures(root, asset, start, length, rate=2.0, side=SIDE, timeout=600):
    """[(seconds into the stretch, picture)] of a source, `rate` a second, decoded in one go; a still gives one picture."""
    from PIL import Image
    from fc_camera import camera_filters
    from fc_core import confined, source_clock
    from fc_media import run
    from fc_picture import geometry
    from fc_shots import picture_input
    path = confined(root, asset['path'], True)
    w, h = geometry(asset)
    size = max(2, round(w * side / max(w, h))), max(2, round(h * side / max(w, h)))
    if asset['kind'] == 'image':
        from PIL import ImageOps
        with Image.open(path) as image:
            return [(0.0, ImageOps.exif_transpose(image).convert('RGB').resize(size))]
    # -ss counts from the file's first stream, the times of an edit from the picture's own first frame.
    ahead = max(0.0, float(source_clock(asset)[1]) - float(asset['probe'].get('format_start') or 0))
    with tempfile.TemporaryDirectory(prefix='framecut-look-') as temp:
        raw = Path(temp) / 'pictures.rgb'
        run(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-threads', '2', '-ss', f'{max(0.0, float(start) + ahead):.4f}', '-t', f'{max(.05, float(length)):.4f}', '-protocol_whitelist', 'file,pipe',
             *picture_input(path, asset['probe']), '-map', f"0:{asset['probe']['video_index']}", '-an', '-vf', f'fps={rate:.4f}:round=up:start_time=0,{",".join(camera_filters(root, asset, size))},format=rgb24', '-frames:v', str(max(1, math.ceil(float(length) * rate - .01))), '-f', 'rawvideo', str(raw)], timeout)
        data = raw.read_bytes()
    one = size[0] * size[1] * 3
    return [(i / rate, Image.frombytes('RGB', size, data[i * one:(i + 1) * one])) for i in range(len(data) // one)]


def people(seen, needed=.3):
    """The faces of consecutive pictures joined into people, the most present first: [{'share', 'at': [(seconds, face)]}]."""
    tracks = []
    for at, faces in seen:
        free = list(tracks)
        for one in faces:
            wide = one['box'][2]
            near = min(free, key=lambda t: math.dist(t['at'][-1][1]['eyes'], one['eyes']), default=None)
            # The same person moves less than about two faces between two looks, and does not change size at once.
            if near and math.dist(near['at'][-1][1]['eyes'], one['eyes']) < 2 * wide and .5 < near['at'][-1][1]['box'][2] / wide < 2:
                near['at'].append((at, one))
                free.remove(near)
            else:
                tracks.append({'at': [(at, one)]})
    for track in tracks:
        track['share'] = round(len(track['at']) / len(seen), 2)
        track['tall'] = sorted(f['box'][3] for _, f in track['at'])[len(track['at']) // 2]
    return sorted((t for t in tracks if t['share'] >= needed), key=lambda t: -t['tall'] * t['share'])


def face(row, w, h):
    score, x, y, wide, tall, *points = row
    points = [(points[i] / w, points[i + 1] / h) for i in range(0, 10, 2)]
    one, two, nose = points[0], points[1], points[2]
    apart = math.hypot((two[0] - one[0]) * w, (two[1] - one[1]) * h)
    middle = (one[0] + two[0]) / 2, (one[1] + two[1]) / 2
    # A head in profile brings the eyes together, so the distance is never taken as less than a third of the face.
    turned = (nose[0] - middle[0]) * w / max(apart, wide / 3)
    return {'box': [round(v, 4) for v in (x / w, y / h, wide / w, tall / h)], 'eyes': [round(v, 4) for v in middle],
            'mouth': [round((points[3][0] + points[4][0]) / 2, 4), round((points[3][1] + points[4][1]) / 2, 4)],
            'turned': round(turned, 2), 'score': round(score, 2)}


def overlap(a, b):
    """The shared part of two boxes against the smaller one."""
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h / min(a[2] * a[3], b[2] * b[3]) if w > 0 and h > 0 else 0


def worker(raw, model, out):
    """Runs in the Python that has onnxruntime; knows nothing of FrameCut."""
    import numpy as np
    import onnxruntime
    options = onnxruntime.SessionOptions()
    # One small square per inference. Waking a full thread pool for each costs more than the work.
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    options.log_severity_level = 3
    session = onnxruntime.InferenceSession(model, options, providers=['CPUExecutionProvider'])
    names = [o.name for o in session.get_outputs()]
    squares = np.memmap(raw, np.uint8, 'r').reshape(-1, SIDE, SIDE, 3)
    result = []
    for square in squares:
        given = np.asarray(square[:, :, ::-1], np.float32).transpose(2, 0, 1)[None]
        parts = dict(zip(names, (v[0] for v in session.run(None, {'input': given}))))
        rows = []
        for stride in (8, 16, 32):
            score = np.sqrt(np.clip(parts[f'cls_{stride}'][:, 0], 0, 1) * np.clip(parts[f'obj_{stride}'][:, 0], 0, 1))
            for i in np.flatnonzero(score > SURE):
                column, line = i % (SIDE // stride), i // (SIDE // stride)
                dx, dy, w, h = parts[f'bbox_{stride}'][i]
                w, h = np.exp(w) * stride, np.exp(h) * stride
                points = (parts[f'kps_{stride}'][i].reshape(5, 2) + (column, line)) * stride
                rows.append([float(v) for v in (score[i], (column + dx) * stride - w / 2, (line + dy) * stride - h / 2, w, h, *points.ravel())])
        result.append(rows)
    Path(out).write_text(json.dumps(result))


if __name__ == '__main__':
    worker(*sys.argv[1:4])
