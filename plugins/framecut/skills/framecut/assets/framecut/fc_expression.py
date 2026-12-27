"""What a found face does: whether its eyes are shut, how much it smiles, how its lips move.

Two of Google's MediaPipe models ship with FrameCut (`assets/expression`) and run in the same Python with onnxruntime as the face
finder. MediaPipe's own library is not used: it reports its use to Google and cannot be told not to. No picture leaves the machine.
The models describe a face; they do not know whose it is or what it feels."""
from __future__ import annotations

import json
import math
import sys
import tempfile
from pathlib import Path

VIEW, ROOM = 384, 2.2           # the piece of picture handed over: this many pixels, this many times the face
SHUT, OPENING = .5, .13         # lids count as shut above this score and under this height against the eye's width
OPEN = .4                       # and as open again under this one: half a blink is not a place to cut
CLEAR = 60                      # a face narrower than this many pixels does not show its eyes
SIDEWAYS = .45                  # nose this far off the middle (see fc_faces): one eye is out of sight
LIPS = 10.0                     # pictures a second in which moving lips can be told from resting ones
TALKS = .006                    # mean change of the gap between the lips from picture to picture, in face heights
AHEAD = 2.0                     # the one who talks moves the lips this many times more than anybody else
MODELS = Path(__file__).resolve().parents[1] / 'expression'
# The points of the face the expression model wants, out of the 478 the first one returns (MediaPipe, face_blendshapes_graph.cc).
WANTED = (0, 1, 4, 5, 6, 7, 8, 10, 13, 14, 17, 21, 33, 37, 39, 40, 46, 52, 53, 54, 55, 58, 61, 63, 65, 66, 67, 70, 78, 80, 81, 82, 84, 87, 88, 91, 93, 95, 103, 105, 107, 109, 127, 132, 133, 136, 144,
          145, 146, 148, 149, 150, 152, 153, 154, 155, 157, 158, 159, 160, 161, 162, 163, 168, 172, 173, 176, 178, 181, 185, 191, 195, 197, 234, 246, 249, 251, 263, 267, 269, 270, 276, 282, 283, 284, 285, 288, 291,
          293, 295, 296, 297, 300, 308, 310, 311, 312, 314, 317, 318, 321, 323, 324, 332, 334, 336, 338, 356, 361, 362, 365, 373, 374, 375, 377, 378, 379, 380, 381, 382, 384, 385, 386, 387, 388, 389, 390, 397,
          398, 400, 402, 405, 409, 415, 454, 466, 468, 469, 470, 471, 472, 473, 474, 475, 476, 477)


def look_closer(pictures, faces, python=None, timeout=600):
    """For each picture and each of its faces {'shut': True, False or None when it cannot be told, 'lids': 0 to 1, 'smile': 0 to 1, 'lips': gap in face heights}."""
    from PIL import Image
    from fc_core import FrameCutError, require
    from fc_faces import PLAN
    from fc_media import run
    todo = [(picture, one) for picture, found in zip(pictures, faces) for one in found]
    if not todo:
        return [[] for _ in faces]
    require(all((MODELS / name).is_file() for name in ('face_landmarks_detector.onnx', 'face_blendshapes.onnx')), 'The expression models are missing from this copy of FrameCut', 'missing_capability')
    with tempfile.TemporaryDirectory(prefix='framecut-expression-') as temp:
        raw, out = Path(temp) / 'faces.rgb', Path(temp) / 'read.json'
        with raw.open('wb') as file:
            for picture, one in todo:
                x, y, w, h = one['box']
                half = ROOM / 2 * max(w * picture.width, h * picture.height)
                across, down = (x + w / 2) * picture.width, (y + h / 2) * picture.height
                step = 2 * half / VIEW
                view = picture.convert('RGB').transform((VIEW, VIEW), Image.Transform.AFFINE, (step, 0, across - half, 0, step, down - half), Image.Resampling.BILINEAR)
                file.write(view.tobytes())
        try:
            run([str(Path(python or sys.executable).absolute()), str(Path(__file__).resolve()), str(raw), str(MODELS), str(out)], timeout)
        except FrameCutError as error:
            if 'No module named' in str(error):
                raise FrameCutError('missing_capability', PLAN) from error
            raise
        read = json.loads(out.read_text())
    rows = []
    for (picture, one), (blink, opening, smile, lips) in zip(todo, read):
        seen = one['box'][2] * picture.width >= CLEAR and abs(one['turned']) <= SIDEWAYS
        rows.append({'shut': (blink >= SHUT and opening <= OPENING) if seen else None, 'lids': round(blink, 2), 'smile': round(smile, 2), 'lips': lips})
    rows = iter(rows)
    return [[next(rows) for _ in found] for found in faces]


def speaker(moves):
    """Which of these lip movements (None: not seen) belongs to the one who talks; None for nobody, several or too close to say."""
    order = sorted((m, n) for n, m in enumerate(moves) if m is not None)
    if not order or order[-1][0] < TALKS or len(order) > 1 and order[-1][0] < AHEAD * order[-2][0]:
        return None
    return order[-1][1]


def lips(root, asset, start, length, python=None, timeout=600, longest=5.0):
    """The people of a stretch with how much their lips move: [{'at': [(seconds, face)], 'moves': number or None, ...}] as in fc_faces.people."""
    from fc_faces import find_faces, people, source_pictures
    if length > longest:                                      # the middle of a long stretch stands for it
        start, length = start + (length - longest) / 2, longest
    pictures = source_pictures(root, asset, start, length, LIPS, 960, timeout)
    found = find_faces([p for _, p in pictures], python, timeout)
    for faces, read in zip(found, look_closer([p for _, p in pictures], found, python, timeout)):
        for one, more in zip(faces, read):
            one.update(more)
    crowd = people([(at, faces) for (at, _), faces in zip(pictures, found)])
    for person in crowd:
        steps = [abs(b['lips'] - a['lips']) for (s, a), (t, b) in zip(person['at'], person['at'][1:]) if t - s < 1.5 / LIPS]
        person['moves'] = sum(steps) / len(steps) if len(steps) >= 5 else None
    return crowd


def worker(raw, models, out):
    """Runs in the Python that has onnxruntime; knows nothing of FrameCut."""
    import numpy as np
    import onnxruntime
    options = onnxruntime.SessionOptions()
    # The landmark passes run in order on one small face, just like the detector on one square.
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    options.log_severity_level = 3
    points, shapes = (onnxruntime.InferenceSession(str(Path(models) / name), options, providers=['CPUExecutionProvider']) for name in ('face_landmarks_detector.onnx', 'face_blendshapes.onnx'))
    given, wanted = points.get_inputs()[0].name, shapes.get_inputs()[0].name
    grid = np.stack(np.meshgrid(np.arange(256) - 127.5, np.arange(256) - 127.5), -1) / 256
    result = []
    for view in np.memmap(raw, np.uint8, 'r').reshape(-1, VIEW, VIEW, 3):
        middle, side, angle = np.array([VIEW / 2, VIEW / 2]), 1.5 / ROOM * VIEW, 0.0
        for _ in range(2):                                    # the first look finds the face's own place and tilt, the second reads it upright
            turn = np.array([[math.cos(angle), math.sin(angle)], [-math.sin(angle), math.cos(angle)]])
            at = grid @ turn * side + middle - .5
            low = np.floor(at).astype(int)
            part = (at - low)[..., None]
            pick = lambda dx, dy: view[np.clip(low[..., 1] + dy, 0, VIEW - 1), np.clip(low[..., 0] + dx, 0, VIEW - 1)]
            top = pick(0, 0) * (1 - part[..., 0, :]) + pick(1, 0) * part[..., 0, :]
            under = pick(0, 1) * (1 - part[..., 0, :]) + pick(1, 1) * part[..., 0, :]
            square = (top * (1 - part[..., 1, :]) + under * part[..., 1, :]) / 255
            found = points.run(None, {given: square[None].astype(np.float32)})[0].reshape(478, 3)[:, :2]
            place = (found / 256 - .5) @ turn * side + middle
            across = place[263] - place[33]
            angle = math.atan2(across[1], across[0])
            turn = np.array([[math.cos(angle), math.sin(angle)], [-math.sin(angle), math.cos(angle)]])
            upright = place @ turn.T
            low, high = upright.min(0), upright.max(0)
            middle, side = (low + high) / 2 @ turn, 1.5 * max(high - low)
        score = shapes.run(None, {wanted: place[list(WANTED)][None].astype(np.float32)})[0]
        apart = lambda a, b: float(np.linalg.norm(place[a] - place[b]))
        # 9, 10: the lids; 44, 45: the corners of the mouth; the heights of the eyes against their widths; the gap between the lips.
        result.append([float(score[9] + score[10]) / 2, (apart(159, 145) / apart(33, 133) + apart(386, 374) / apart(362, 263)) / 2, float(score[44] + score[45]) / 2, apart(13, 14) / apart(10, 152)])
    Path(out).write_text(json.dumps(result))


if __name__ == '__main__':
    worker(*sys.argv[1:4])
