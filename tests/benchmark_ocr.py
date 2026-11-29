"""OCR speed/accuracy benchmark on SYNTHETIC Philippine-style plates (not real photos).

  python tests/benchmark_ocr.py            # generated plates
  python tests/benchmark_ocr.py <folder>   # real photos named by plate, e.g. "NAB 1234.jpg"

Synthetic plates use OpenCV's Hershey font, not the real plate font, so the accuracy
numbers only compare settings with each other; they are not real-world accuracy.
"""
import os
import random
import statistics
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import plate_reader  # noqa: E402

FORMATS = ["LLL DDDD", "LLL DDD", "DDD LLL", "LL DDDD"]


def random_plate(rng, fmt):
    return "".join(rng.choice("ABCDEFGHJKLMNPRSTUVWXYZ") if ch == "L" else rng.choice("0123456789") if ch == "D" else " "
                   for ch in fmt)


def synth_frame(rng, text):
    """A 1280x720 lane scene: background, car body, plate with small extra text."""
    h, w = 720, 1280
    base = rng.randint(60, 170)
    img = np.full((h, w, 3), base, np.uint8)
    img = cv2.add(img, np.random.default_rng(rng.randint(0, 10**6)).integers(0, 25, (h, w, 3), dtype=np.uint8))
    car_w, car_h = rng.randint(520, 760), rng.randint(300, 420)
    cx, cy = rng.randint(80, w - car_w - 80), rng.randint(150, h - car_h - 20)
    color = tuple(int(x) for x in np.random.default_rng(rng.randint(0, 10**6)).integers(20, 230, 3))
    cv2.rectangle(img, (cx, cy), (cx + car_w, cy + car_h), color, -1)
    pw = rng.randint(200, 340)
    ph = int(pw * 0.42)
    px, py = cx + (car_w - pw) // 2 + rng.randint(-40, 40), cy + car_h - ph - rng.randint(30, 90)
    plate = np.full((ph, pw, 3), 245, np.uint8)
    cv2.rectangle(plate, (2, 2), (pw - 3, ph - 3), (20, 20, 20), 2)
    scale = pw / 205
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, scale, max(2, int(scale * 2.2)))
    cv2.putText(plate, text, ((pw - tw) // 2, (ph + th) // 2 + 2), cv2.FONT_HERSHEY_DUPLEX, scale, (15, 15, 15),
                max(2, int(scale * 2.2)), cv2.LINE_AA)
    cv2.putText(plate, "PILIPINAS", (int(pw * 0.36), int(ph * 0.16)), cv2.FONT_HERSHEY_SIMPLEX, scale * 0.22, (60, 60, 60), 1)
    cv2.putText(plate, "NCR", (int(pw * 0.45), ph - 5), cv2.FONT_HERSHEY_SIMPLEX, scale * 0.22, (60, 60, 60), 1)
    angle = rng.uniform(-6, 6)
    m = cv2.getRotationMatrix2D((pw / 2, ph / 2), angle, 1.0)
    plate = cv2.warpAffine(plate, m, (pw, ph), borderValue=color)
    img[py:py + ph, px:px + pw] = plate
    k = rng.choice([0, 0, 3, 5])
    if k:
        img = cv2.GaussianBlur(img, (k, k), 0)
    img = cv2.convertScaleAbs(img, alpha=rng.uniform(0.7, 1.2), beta=rng.uniform(-30, 30))
    return img, (cx, cy, car_w, car_h)


def load_samples(folder):
    out = []
    for f in sorted(os.listdir(folder)):
        if f.lower().endswith((".jpg", ".jpeg", ".png")):
            img = cv2.imread(os.path.join(folder, f))
            if img is not None:
                out.append((os.path.splitext(f)[0].upper().replace("_", " "), img, None))
    return out


def run(samples, label, use_roi=False, **kw):
    times, correct, found = [], 0, 0
    for truth, img, roi in samples:
        t = time.perf_counter()
        r = plate_reader.read_plate(img, roi=roi if use_roi else None, **kw)
        times.append((time.perf_counter() - t) * 1000)
        found += r["found"]
        correct += r["found"] and r["plate"].replace(" ", "") == truth.replace(" ", "")
    n = len(samples)
    times.sort()
    print(f"{label:<44} exact {correct:>3}/{n} ({100 * correct / n:5.1f}%)  any read {found:>3}/{n}  "
          f"ms: median {statistics.median(times):6.0f}  mean {statistics.mean(times):6.0f}  p95 {times[int(0.95 * (n - 1))]:6.0f}")


def main():
    folder = next((x for x in sys.argv[1:] if not x.startswith("--")), None)
    if folder:
        samples = load_samples(folder)
        print(f"{len(samples)} real images from {folder}")
    else:
        rng = random.Random(2026)
        samples = []
        for i in range(48):
            text = random_plate(rng, FORMATS[i % len(FORMATS)])
            img, roi = synth_frame(rng, text)
            samples.append((text, img, roi))
        print(f"{len(samples)} synthetic 1280x720 frames ({', '.join(FORMATS)}), seed 2026")
    t = time.perf_counter()
    plate_reader.load()
    print(f"model load: {time.perf_counter() - t:.1f} s   torch threads: {plate_reader.torch_threads()}")
    plate_reader.read_plate(samples[0][1])  # warm-up
    quick = "--quick" in sys.argv  # skip the slow old setting (about 10 s per frame on the gate laptop)
    if not quick:
        run(samples, "A  old: full frame, EasyOCR defaults", mode="old")
    has_roi = samples[0][2] is not None
    if has_roi:
        if not quick:
            run(samples, "C  old settings + crop to vehicle", mode="old", use_roi=True)
        run(samples, "D  downscaled detection, vehicle crop", mode="downscale", use_roi=True)
        run(samples, "E  plate candidates + fallback, vehicle crop", mode="fast", use_roi=True)
    run(samples, "F  plate candidates + fallback, full frame", mode="fast")

if __name__ == "__main__":
    main()
