"""Finds licence plates in a camera frame with the trained YOLOX-Nano model (models/plate_detector_v1.onnx).

The station uses it to decide that a vehicle is at the gate (a plate is visible) and where to read.
EasyOCR in plate_reader.py still reads the characters. See models/MODEL_CARD.md for how the model was
trained and tested.
"""
import os
import threading

import cv2
import numpy as np

MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "plate_detector_v1.onnx")
SIZE = 640              # model input, pixels (letterboxed)
SCORE_THRESHOLD = 0.55  # chosen on the validation set (models/MODEL_CARD.md)
NMS_IOU = 0.65
STRIDES = (8, 16, 32)

_session = None
_lock = threading.Lock()


def load(threads=None):
    """Load the model once per process (well under a second)."""
    global _session
    if _session is None:
        import onnxruntime as ort
        so = ort.SessionOptions()
        if threads:
            so.intra_op_num_threads = threads
        _session = ort.InferenceSession(MODEL_PATH, so, providers=["CPUExecutionProvider"])
    return _session


def _grid():
    grids, strides = [], []
    for s in STRIDES:
        n = SIZE // s
        xv, yv = np.meshgrid(np.arange(n), np.arange(n))
        grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
        strides.append(np.full((n * n, 1), s))
    return np.concatenate(grids).astype(np.float32), np.concatenate(strides).astype(np.float32)


GRID, GRID_STRIDES = _grid()


def detect(frame, threshold=SCORE_THRESHOLD):
    """frame: BGR image. Returns [(x, y, w, h, score), ...] in frame pixels, best score first."""
    h, w = frame.shape[:2]
    r = min(SIZE / h, SIZE / w)
    resized = cv2.resize(frame, (int(w * r), int(h * r)), interpolation=cv2.INTER_LINEAR)
    inp = np.full((SIZE, SIZE, 3), 114, np.uint8)  # same letterbox as in training: top-left, grey padding
    inp[:resized.shape[0], :resized.shape[1]] = resized
    inp = np.ascontiguousarray(inp.transpose(2, 0, 1), dtype=np.float32)[None]
    sess = load()
    with _lock:
        out = sess.run(None, {sess.get_inputs()[0].name: inp})[0][0]
    xy = (out[:, :2] + GRID) * GRID_STRIDES        # YOLOX decode: centre
    wh = np.exp(out[:, 2:4]) * GRID_STRIDES         # and size
    scores = out[:, 4] * out[:, 5]                  # objectness x class (one class: plate)
    keep = scores >= threshold
    if not keep.any():
        return []
    xy, wh, scores = xy[keep] / r, wh[keep] / r, scores[keep]
    boxes = np.concatenate([xy - wh / 2, wh], 1)
    idx = cv2.dnn.NMSBoxes(boxes.tolist(), scores.tolist(), threshold, NMS_IOU)
    found = []
    for i in np.array(idx).flatten():
        x, y, bw, bh = boxes[i]
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(w, int(x + bw)), min(h, int(y + bh))
        if x1 > x0 and y1 > y0:
            found.append((x0, y0, x1 - x0, y1 - y0, float(scores[i])))
    return sorted(found, key=lambda d: -d[4])
