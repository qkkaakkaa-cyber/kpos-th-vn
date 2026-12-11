"""Keep people's faces in frame when a photo is cropped into the news layout.

The news photo window is a wide 16:9 band; cropping a portrait photo through
its middle often shows a torso without the head. A small face detector
(Ultra-Light-Fast-Generic-Face-Detector RFB-640, MIT licence, run with the
onnxruntime that faster-whisper already installs) finds the faces first and
the crop is placed around them. Without faces, tall photos keep their upper
part, where people's heads usually are.
"""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np
from loguru import logger
from PIL import Image

MODEL = Path(__file__).resolve().parents[2] / "resource" / "models" / "face-detector-rfb-640.onnx"
INPUT_SIZE = (640, 480)  # width, height expected by the model
SCORE_THRESHOLD = 0.75
IOU_THRESHOLD = 0.3
# Place the faces at this height of the crop: room above the head, the
# speaker's shoulders and context below.
FACE_LINE = 0.40

_lock = threading.Lock()
_session = None
_unavailable = False


def _detector():
    global _session, _unavailable
    with _lock:
        if _session is None and not _unavailable:
            try:
                import onnxruntime as ort

                options = ort.SessionOptions()
                options.log_severity_level = 3
                options.intra_op_num_threads = 2
                _session = ort.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])
            except Exception as exc:  # missing model/runtime: crop without faces
                _unavailable = True
                logger.warning(f"face detector unavailable, using plain photo crops: {type(exc).__name__}")
        return _session


def _nms(boxes, scores):
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        best = order[0]
        keep.append(best)
        x0 = np.maximum(boxes[best, 0], boxes[order[1:], 0])
        y0 = np.maximum(boxes[best, 1], boxes[order[1:], 1])
        x1 = np.minimum(boxes[best, 2], boxes[order[1:], 2])
        y1 = np.minimum(boxes[best, 3], boxes[order[1:], 3])
        overlap = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
        area = lambda b: (b[..., 2] - b[..., 0]) * (b[..., 3] - b[..., 1])
        iou = overlap / (area(boxes[best]) + area(boxes[order[1:]]) - overlap + 1e-9)
        order = order[1:][iou <= IOU_THRESHOLD]
    return keep


def detect_faces(image: Image.Image) -> list[tuple[float, float, float, float, float]]:
    """Faces as (left, top, right, bottom, score) in the image's pixels."""
    session = _detector()
    if session is None:
        return []
    picture = image.convert("RGB")
    width, height = picture.size
    # Pad to the model's 4:3 input instead of stretching, so faces keep their shape.
    scale = min(INPUT_SIZE[0] / width, INPUT_SIZE[1] / height)
    resized = picture.resize((max(1, round(width * scale)), max(1, round(height * scale))),
                             Image.Resampling.BILINEAR)
    canvas = Image.new("RGB", INPUT_SIZE, (127, 127, 127))
    canvas.paste(resized, (0, 0))
    tensor = ((np.asarray(canvas, dtype=np.float32) - 127.0) / 128.0).transpose(2, 0, 1)[None]
    try:
        scores, boxes = session.run(None, {"input": tensor})
    except Exception as exc:
        logger.warning(f"face detection failed, using plain photo crop: {type(exc).__name__}")
        return []
    scores, boxes = scores[0, :, 1], boxes[0]
    chosen = scores > SCORE_THRESHOLD
    if not chosen.any():
        return []
    boxes = boxes[chosen] * np.array([INPUT_SIZE[0], INPUT_SIZE[1]] * 2) / scale
    scores = scores[chosen]
    boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, width)
    boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, height)
    faces = []
    for index in _nms(boxes, scores):
        left, top, right, bottom = (float(value) for value in boxes[index])
        # Ignore specks (crowds far away, printed photos on banners).
        if min(right - left, bottom - top) >= 0.02 * min(width, height):
            faces.append((left, top, right, bottom, float(scores[index])))
    return faces


def crop_centering(image: Image.Image, size, fallback=(0.5, 0.5)):
    """``centering`` for ``ImageOps.fit(image, size)`` that keeps faces in frame."""
    width, height = image.size
    target = size[0] / size[1]
    if width / height > target:  # wider than the window: crop left/right
        crop_width, crop_height = height * target, height
    else:  # taller than the window: crop top/bottom
        crop_width, crop_height = width, width / target
    spare_x, spare_y = width - crop_width, height - crop_height
    if spare_x < 2 and spare_y < 2:
        return fallback
    faces = detect_faces(image)
    if not faces:
        # People's heads sit in the upper part of a tall photo.
        return (fallback[0], min(fallback[1], 0.25)) if spare_y >= 2 else fallback
    largest = max((f[2] - f[0]) * (f[3] - f[1]) for f in faces)
    # Main subjects: faces at least a quarter of the largest one's size.
    main = [f for f in faces if (f[2] - f[0]) * (f[3] - f[1]) >= largest / 4]
    left, top = min(f[0] for f in main), min(f[1] for f in main)
    right, bottom = max(f[2] for f in main), max(f[3] for f in main)
    if right - left > crop_width:  # not all fit: follow the most prominent faces
        weights = np.array([(f[2] - f[0]) * (f[3] - f[1]) * f[4] for f in main])
        center_x = float(np.average([(f[0] + f[2]) / 2 for f in main], weights=weights))
    else:
        center_x = (left + right) / 2
    center_y = (top + bottom) / 2
    crop_left = min(max(center_x - crop_width / 2, 0), spare_x)
    # Keep the top of the highest head inside the crop, with a little headroom.
    crop_top = center_y - crop_height * FACE_LINE
    crop_top = min(crop_top, top - (bottom - top) * 0.25)
    crop_top = min(max(crop_top, 0), spare_y)
    return (crop_left / spare_x if spare_x >= 2 else fallback[0],
            crop_top / spare_y if spare_y >= 2 else fallback[1])
