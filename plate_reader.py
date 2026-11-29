"""License plate reading with EasyOCR, used by each gate station process.

Each station process loads its own reader, so Entry and Exit never share (or wait for)
one model. Philippine plate layouts are picked out by plate_filter.pick_plate.
"""
import threading

import cv2

from plate_filter import pick_plate

ALLOW = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_reader = None
_lock = threading.Lock()  # one OCR call at a time inside a process
_CLAHE = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))


def load():
    """Load the OCR model (a few seconds). Models are cached in ~/.EasyOCR after the first download."""
    global _reader
    if _reader is None:
        import easyocr
        _reader = easyocr.Reader(["en"], gpu=False, verbose=False)
    return _reader


def torch_threads(n=None):
    import torch
    if n:
        torch.set_num_threads(n)
    return torch.get_num_threads()


def plate_candidates(gray, k=3):
    """Plate-shaped areas found with cheap edge analysis (a few ms), largest first.

    EasyOCR's text detector is the slow part (about 10 s for a 1280x720 frame on the
    gate laptop's CPU), so it is only run on these small areas."""
    h, w = gray.shape
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 60, 180)
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (17, 5)))
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    found = []
    for c in contours:
        x, y, bw, bh = cv2.boundingRect(c)
        if bh < 15 or bw < 50 or not 1.5 <= bw / bh <= 6.5 or bw * bh > 0.5 * w * h:
            continue
        found.append((cv2.contourArea(c), (x, y, bw, bh)))
    return [b for _, b in sorted(found, reverse=True)[:k]]


def text_line(gray, box):
    """Inside a plate-shaped box, the strip holding the plate number: the row of character-sized
    shapes. Leaves out the border and the small text above and below. Returns [x0, x1, y0, y1] or None."""
    x, y, bw, bh = box
    mx, my = int(bw * 0.04), int(bh * 0.08)
    inner = gray[y + my:y + bh - my, x + mx:x + bw - mx]
    ih, iw = inner.shape
    if ih < 10 or iw < 30:
        return None
    for flag in (cv2.THRESH_BINARY_INV, cv2.THRESH_BINARY):  # dark text on a light plate, then the reverse
        _, bin_ = cv2.threshold(inner, 0, 255, flag | cv2.THRESH_OTSU)
        _, _, stats, _ = cv2.connectedComponentsWithStats(bin_)
        chars = [s for s in stats[1:] if 0.2 * ih <= s[3] <= 0.95 * ih and s[2] <= 0.35 * iw and s[4] >= 15]
        if len(chars) < 4:
            continue
        mid = sorted(s[1] + s[3] / 2 for s in chars)[len(chars) // 2]
        tall = sorted(s[3] for s in chars)[len(chars) // 2]
        row = [s for s in chars if abs(s[1] + s[3] / 2 - mid) < 0.5 * tall]
        if len(row) < 4:
            continue
        x0 = min(s[0] for s in row) - 4
        x1 = max(s[0] + s[2] for s in row) + 4
        y0 = min(s[1] for s in row) - 3
        y1 = max(s[1] + s[3] for s in row) + 3
        return [max(0, x + mx + x0), x + mx + x1, max(0, y + my + y0), y + my + y1]
    return None


def _detect_small(reader, gray, max_side):
    """EasyOCR text detection on a downscaled copy; boxes are mapped back to full size."""
    h, w = gray.shape
    s = min(1.0, max_side / max(h, w))
    small = cv2.resize(gray, (max(1, int(w * s)), max(1, int(h * s)))) if s < 1 else gray
    hl, fl = reader.detect(small, canvas_size=max_side + 32, mag_ratio=1.0)
    hl = [[int(v / s) for v in b] for b in hl[0]]
    fl = [[[int(px / s), int(py / s)] for px, py in poly] for poly in fl[0]]
    return hl, fl


def _read_area(reader, gray, max_side):
    hl, fl = _detect_small(reader, gray, max_side)
    if not hl and not fl:
        return []
    if hl:  # the plate number is the tallest text; skip region names, "PILIPINAS", etc.
        tallest = max(b[3] - b[2] for b in hl)
        hl = [b for b in hl if b[3] - b[2] >= 0.5 * tallest]
    return reader.recognize(gray, hl, fl, allowlist=ALLOW, detail=1)


def read_detected(img, box):
    """Read a plate that plate_detector already found. box: (x, y, w, h) in img pixels.

    Runs only EasyOCR's recogniser (no text detector) on two horizontal bands of the plate where the plate number
    sits, after a contrast boost, so a read takes a fraction of a second even when the plate fills the picture.
    (Chosen on 36 plates with known text, results/phase5 in the training workspace.) Same result as read_plate."""
    h, w = img.shape[:2]
    x, y = max(0, int(box[0])), max(0, int(box[1]))
    bw, bh = min(w - x, int(box[2])), min(h - y, int(box[3]))
    if bw < 8 or bh < 4:
        return {"found": False}
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    s = min(4.0, max(1.0, 96 / bh))  # small plates: enlarge
    crop = gray[y:y + bh, x:x + bw]
    if s > 1:
        crop = cv2.resize(crop, (int(bw * s), int(bh * s)), interpolation=cv2.INTER_CUBIC)
    crop = _CLAHE.apply(crop)
    ch, cw = crop.shape
    bands = [[int(cw * .03), int(cw * .97), int(ch * .12), int(ch * .82)],   # number + some margin
             [int(cw * .03), int(cw * .97), int(ch * .20), int(ch * .72)]]   # number only
    reader = load()
    found = None
    with _lock:
        for area in bands:
            r = pick_plate(reader.recognize(crop, [area], [], allowlist=ALLOW, detail=1))
            if r and (found is None or r[1] > found[1]):
                found = r
    if not found:
        return {"found": False}
    plate, conf, (x0, y0, x1, y1) = found
    return {"found": True, "plate": plate, "confidence": round(conf * 100, 1),
            "box": [int(x + x0 / s), int(y + y0 / s), int((x1 - x0) / s), int((y1 - y0) / s)]}


def read_plate(img, roi=None, mode="fast"):
    """img: BGR frame. roi: optional (x, y, w, h) to search, e.g. where motion was seen.

    mode "fast": plate-shaped candidates first, then a downscaled search of the whole area;
    "downscale": only the downscaled search; "old": EasyOCR defaults (kept for the benchmark).
    Returns {"found": False} or {"found": True, "plate", "confidence" (0-100), "box" (x, y, w, h)}."""
    ox = oy = 0
    if roi is not None:
        h, w = img.shape[:2]
        x, y, rw, rh = roi
        mx, my = int(rw * 0.1), int(rh * 0.1)
        ox, oy = max(0, x - mx), max(0, y - my)
        img = img[oy:min(h, y + rh + my), ox:min(w, x + rw + mx)]
    reader = load()
    found = None
    with _lock:
        if mode == "old":
            found = pick_plate(reader.readtext(img, allowlist=ALLOW))
        else:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
            if mode == "fast":
                cands = plate_candidates(gray)
                # 1) recognize the plate-number strip of each candidate directly (~0.1 s, no text detector)
                for cand in cands:
                    line = text_line(gray, cand)
                    if not line:
                        continue
                    r = pick_plate(reader.recognize(gray, [line], [], allowlist=ALLOW, detail=1))
                    if r and (found is None or r[1] > found[1]):
                        found = r
                    if found and found[1] >= 0.9:
                        break
                # 2) otherwise look for text inside each candidate area
                if found is None or found[1] < 0.9:
                    for x, y, bw, bh in cands:
                        px, py = int(bw * 0.15), int(bh * 0.3)
                        x0, y0 = max(0, x - px), max(0, y - py)
                        r = pick_plate(_read_area(reader, gray[y0:y + bh + py, x0:x + bw + px], 480))
                        if r and (found is None or r[1] > found[1]):
                            b = r[2]
                            found = (r[0], r[1], (b[0] + x0, b[1] + y0, b[2] + x0, b[3] + y0))
            if found is None:
                found = pick_plate(_read_area(reader, gray, 640))
    if not found:
        return {"found": False}
    plate, conf, (x0, y0, x1, y1) = found
    return {"found": True, "plate": plate, "confidence": round(conf * 100, 1),
            "box": [int(x0 + ox), int(y0 + oy), int(x1 - x0), int(y1 - y0)]}


def crop_jpeg(img, box=None, pad=0.35, quality=85):
    """JPEG of the plate area (with margin) for the record; the whole frame if no box."""
    if box:
        h, w = img.shape[:2]
        x, y, bw, bh = box
        px, py = int(bw * pad) + 10, int(bh * pad) + 10
        img = img[max(0, y - py):min(h, y + bh + py), max(0, x - px):min(w, x + bw + px)]
    elif img.shape[1] > 960:
        img = cv2.resize(img, (960, int(img.shape[0] * 960 / img.shape[1])))
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else None
