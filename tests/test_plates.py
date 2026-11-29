"""Plate text rules, and EasyOCR on generated plates (loads the OCR model, ~15 s)."""
import os
import random
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from plate_filter import _as_plate, pick_plate  # noqa: E402


class PlateFormatTest(unittest.TestCase):
    def test_supported_philippine_layouts(self):
        cases = {"NAB1234": "NAB 1234", "NAB123": "NAB 123", "123NAB": "123 NAB", "PV7880": "PV 7880",
                 "AB123": "AB 123", "NAB1Z34": "NAB 1234", "0AB1234": "OAB 1234", "8NB1234": "BNB 1234"}
        for raw, want in cases.items():
            self.assertEqual(_as_plate(raw), want, raw)
        for raw in ("", "XYZ", "12345678", "ABCDEFG", "1234567"):
            self.assertIsNone(_as_plate(raw), raw)

    def test_picks_the_large_plate_number_not_the_small_text(self):
        box = lambda x, y, w, h: [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]  # noqa: E731
        results = [(box(10, 0, 80, 10), "PILIPINAS", 0.9), (box(0, 20, 60, 40), "NAB", 0.95),
                   (box(70, 20, 80, 40), "1234", 0.93), (box(30, 70, 40, 10), "NCR", 0.9)]
        plate, conf, _ = pick_plate(results)
        self.assertEqual((plate, round(conf, 2)), ("NAB 1234", 0.93))
        self.assertIsNone(pick_plate([]))


class OCRTest(unittest.TestCase):
    """Generated plates only (Hershey font): proves the pipeline works, not real-world accuracy."""

    @classmethod
    def setUpClass(cls):
        import plate_reader
        import benchmark_ocr
        cls.pr, cls.bench = plate_reader, benchmark_ocr
        plate_reader.load()

    def test_reads_generated_plates_of_each_layout(self):
        rng = random.Random(7)
        ok = 0
        for i in range(8):
            text = self.bench.random_plate(rng, self.bench.FORMATS[i % 4])
            img, roi = self.bench.synth_frame(rng, text)
            r = self.pr.read_plate(img, roi=roi)
            ok += r["found"] and r["plate"] == text
            if r["found"]:
                x, y, w, h = r["box"]
                self.assertTrue(roi[0] - 80 <= x <= roi[0] + roi[2] and roi[1] - 80 <= y <= roi[1] + roi[3])
        self.assertGreaterEqual(ok, 7)

    def test_empty_or_unreadable_frame_finds_nothing(self):
        blank = np.full((720, 1280, 3), 120, np.uint8)
        self.assertFalse(self.pr.read_plate(blank)["found"])
        noise = np.random.default_rng(3).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
        r = self.pr.read_plate(noise)
        self.assertTrue(not r["found"] or r["confidence"] < 85)

    def test_crop_jpeg(self):
        img = np.full((720, 1280, 3), 200, np.uint8)
        jpeg = self.pr.crop_jpeg(img, [500, 400, 200, 80])
        self.assertEqual(jpeg[:3], b"\xff\xd8\xff")
        self.assertEqual(self.pr.crop_jpeg(img)[:3], b"\xff\xd8\xff")
