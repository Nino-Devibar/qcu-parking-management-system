from tests.base import AppTest  # first: switches to the test database
import threading
import unittest

import numpy as np

import station
from station import Recognizer

rng = np.random.default_rng(1)
EMPTY = rng.integers(90, 110, (720, 1280, 3), dtype=np.uint8)


def car(shift=0):
    f = EMPTY.copy()
    f[250:650, 300 + shift:900 + shift] = 30  # a dark car body filling ~25% of the frame
    return f


def person(shift=0):
    f = EMPTY.copy()
    f[200:700, 500 + shift:620 + shift] = 60  # a big moving shape with no plate
    return f


def fake_detect(frame):
    """Stands in for plate_detector.detect: a plate on the car's rear, nothing elsewhere."""
    cols = np.flatnonzero(frame[400, :, 0] == 30)
    return [(int(cols[0]) + 200, 560, 200, 60, 0.9)] if cols.size else []


class Clock:
    """Fake station clock; a slow FakeReader moves it forward while it reads."""
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeReader:
    def __init__(self, *results, delay=0.0, clock=None):
        self.results, self.calls, self.delay, self.clock = list(results), 0, delay, clock

    def __call__(self, frame, box):
        self.calls += 1
        if self.clock:
            self.clock.t += self.delay
        r = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        return dict(r)


READ = {"found": True, "plate": "NAB 1234", "confidence": 96.0, "box": [500, 500, 200, 80]}
LOW = {"found": True, "plate": "NAB 1Z34", "confidence": 50.0, "box": [500, 500, 200, 80]}
NONE = {"found": False}


class RecognizerTest(unittest.TestCase):
    def make(self, *results, lane=None, delay=0.0, clock=None):
        self.sent = []
        self.reader = FakeReader(*results, delay=delay, clock=clock)
        return Recognizer(fake_detect, self.reader, lambda *a: self.sent.append(a), threshold=85, lane=lane)

    def run_frames(self, r, frames, t0, dt=0.1, **kw):
        t = t0
        for f in frames:
            r.step(f, t, **kw)
            t += dt
        return t

    def run_clock(self, r, clock, frames, dt=0.1):
        """Frames on the fake clock: each frame takes dt, plus any time the reader spends."""
        for f in frames:
            r.step(f, clock.t)
            clock.t += dt

    def test_empty_lane_and_people_read_nothing(self):
        r = self.make(READ)
        t = self.run_frames(r, [EMPTY] * 50, 0.0)
        self.run_frames(r, [person(i * 5) for i in range(100)], t)  # 10 s of someone walking about
        self.assertEqual((self.reader.calls, self.sent, r.state), (0, [], Recognizer.IDLE))

    def test_vehicle_read_once_and_not_again_while_it_stays(self):
        r = self.make(READ)
        t = self.run_frames(r, [car(i % 3) for i in range(200)], 0.0)  # 20 s at the barrier, small movements
        self.assertEqual(len(self.sent), 1)
        plate, conf, _frame, box, unreadable = self.sent[0]
        self.assertEqual((plate, conf, unreadable), ("NAB 1234", 96.0, False))
        self.assertEqual(r.state, Recognizer.COOLDOWN)
        self.run_frames(r, [EMPTY] * 20, t)  # no plate for 2 s
        self.assertEqual(r.state, Recognizer.IDLE)

    def test_plate_must_be_seen_in_two_frames_in_a_row(self):
        r = self.make(READ)
        self.run_frames(r, [car(), EMPTY] * 20, 0.0)  # flickering single detections
        self.assertEqual((self.reader.calls, self.sent), (0, []))
        self.run_frames(r, [car(), car(1), car(2)], 5.0)
        self.assertEqual(len(self.sent), 1)

    def test_stopped_vehicle_is_read_until_two_reads_agree(self):
        r = self.make(READ)
        frame = car()
        self.run_frames(r, [frame] * 3, 0.0)  # the same picture
        self.assertEqual((self.reader.calls, len(self.sent), self.sent[0][4]), (2, 1, False))

    def test_unreadable_plate_reported_once_after_retry_window(self):
        r = self.make(LOW, NONE)
        t = self.run_frames(r, [car(i % 4) for i in range(40)], 0.0)
        self.assertEqual(self.sent, [])  # still inside the 4 s window
        self.run_frames(r, [car(i % 4) for i in range(80)], t)
        self.assertEqual(len(self.sent), 1)
        plate, conf, _f, _b, unreadable = self.sent[0]
        self.assertEqual((plate, conf, unreadable), ("NAB 1Z34", 50.0, True))  # best guess goes to the guard

    def test_unreadable_without_any_read_uses_detected_box(self):
        r = self.make(NONE)
        self.run_frames(r, [car(i % 4) for i in range(50)], 0.0)
        plate, conf, _f, box, unreadable = self.sent[0]
        self.assertEqual((plate, conf, unreadable), ("", 0, True))
        self.assertEqual(box[1:], (560, 200, 60))

    def test_plate_that_leaves_before_the_window_is_not_reported(self):
        r = self.make(NONE)
        t = self.run_frames(r, [car(i) for i in range(10)], 0.0)  # 1 s, then gone
        self.run_frames(r, [EMPTY] * 60, t)
        self.assertEqual(self.sent, [])
        self.assertEqual(r.state, Recognizer.IDLE)

    def test_second_vehicle_queued_behind_is_read(self):
        second = dict(READ, plate="CPL 7305")
        r = self.make(READ, READ, NONE, second)
        self.run_frames(r, [car(i % 3) for i in range(60)], 0.0)
        self.assertEqual([s[0] for s in self.sent], ["NAB 1234", "CPL 7305"])

    def test_same_plate_not_sent_again_within_20_seconds(self):
        r = self.make(READ)
        t = self.run_frames(r, [car(i % 3) for i in range(10)], 0.0)
        t = self.run_frames(r, [EMPTY] * 20, t)                      # leaves
        t = self.run_frames(r, [car(i % 3) for i in range(10)], t)   # back at 3 s
        self.assertEqual(len(self.sent), 1)
        t = self.run_frames(r, [EMPTY] * 200, t)                     # 20 s later
        self.run_frames(r, [car(i % 3) for i in range(10)], t)
        self.assertEqual(len(self.sent), 2)

    def test_plate_outside_the_lane_is_ignored(self):
        r = self.make(READ, lane=(0, 0, 640, 720))  # left half; the plate centre is at x = 600 + shift
        self.run_frames(r, [car(300 + i % 3) for i in range(60)], 0.0)
        self.assertEqual((self.reader.calls, self.sent), (0, []))
        self.run_frames(r, [car(i % 3) for i in range(10)], 10.0)
        self.assertEqual(len(self.sent), 1)

    def test_one_confident_read_is_not_enough(self):
        r = self.make(READ, NONE)
        self.run_frames(r, [car(i % 4) for i in range(60)], 0.0)
        plate, conf, _f, _b, unreadable = self.sent[0]
        self.assertEqual((len(self.sent), plate, unreadable), (1, "NAB 1234", True))  # the guard confirms the guess

    def test_disagreeing_confident_reads_go_to_the_guard(self):
        a = dict(READ, plate="PAO 4323", confidence=88.0)
        b = dict(READ, plate="AO 323", confidence=94.0)
        r = self.make(*[a, b, dict(READ, plate="PAQ 1323", confidence=90.0)] * 30)  # never the same plate twice
        self.run_frames(r, [car(i % 4) for i in range(5)], 0.0)
        self.assertEqual(self.sent, [])                    # inside the window, no agreement yet
        self.run_frames(r, [car(i % 4) for i in range(60)], 0.5)
        plate, conf, _f, _b, unreadable = self.sent[0]
        self.assertEqual((len(self.sent), plate, conf, unreadable), (1, "AO 323", 94.0, True))

    def test_agreeing_reads_must_be_in_a_row(self):
        r = self.make(*[READ, LOW] * 40)                   # a weak, different read between every confident one
        self.run_frames(r, [car(i % 4) for i in range(60)], 0.0)
        self.assertEqual([(s[0], s[4]) for s in self.sent], [("NAB 1234", True)])  # to the guard, not sent as read

    def test_second_agreeing_read_is_sent(self):
        r = self.make(LOW, READ, NONE, READ)
        self.run_frames(r, [car(i % 4) for i in range(10)], 0.0)
        self.assertEqual([(s[0], s[4]) for s in self.sent], [("NAB 1234", False)])

    def test_slow_reads_do_not_drop_a_vehicle_that_is_still_there(self):
        clock = Clock()
        r = self.make(NONE, delay=9.0, clock=clock)  # every read takes 9 s
        self.run_clock(r, clock, [car(), car(1), EMPTY, car(2)])  # one missed frame after a 9 s read
        self.assertEqual(len(self.sent), 1)          # reported (to the guard), not silently dropped
        self.assertTrue(self.sent[0][4])

    def test_slow_read_and_then_plate_gone_is_dropped(self):
        clock = Clock()
        r = self.make(NONE, delay=9.0, clock=clock)
        self.run_clock(r, clock, [car(), car(1)] + [EMPTY] * 20)
        self.assertEqual((self.sent, r.state), ([], Recognizer.IDLE))

    def test_quiet_period_counts_from_the_end_of_a_slow_read(self):
        clock = Clock()
        r = self.make(READ, delay=3.0, clock=clock)
        self.run_clock(r, clock, [car(), car(1), car(2)])  # two agreeing 3 s reads
        self.assertEqual((len(self.sent), r.state), (1, Recognizer.COOLDOWN))
        self.run_clock(r, clock, [EMPTY] * 10)              # 10 frames (0.9 s) without a plate
        self.assertEqual(r.state, Recognizer.COOLDOWN)
        self.run_clock(r, clock, [EMPTY] * 7)               # 1.7 s
        self.assertEqual(r.state, Recognizer.IDLE)

    def test_queued_vehicle_needs_two_agreeing_reads(self):
        other = dict(READ, plate="CPL 7305")
        r = self.make(READ, READ, other, READ, other, other)
        self.run_frames(r, [car(i % 3) for i in range(25)], 0.0)   # first sent; queue reads CPL, then NAB
        self.assertEqual([s[0] for s in self.sent], ["NAB 1234"])
        self.run_frames(r, [car(i % 3) for i in range(40)], 2.5)
        self.assertEqual([s[0] for s in self.sent], ["NAB 1234", "CPL 7305"])

    def test_waits_while_backend_is_busy_or_station_disabled(self):
        r = self.make(READ)
        self.run_frames(r, [car(i % 3) for i in range(30)], 0.0, busy=True)
        self.run_frames(r, [car(i % 3) for i in range(30)], 3.0, enabled=False)
        self.assertEqual(self.sent, [])


class ReadAtTest(unittest.TestCase):
    """station.read_at: the fast plate-box read first; the slower searches only if it is not confident."""

    def run_read(self, fast, *results):
        import plate_reader
        calls, orig, orig_fast = [], plate_reader.read_plate, plate_reader.read_detected
        plate_reader.read_detected = lambda frame, box: calls.append(("fast", box)) or dict(fast)
        plate_reader.read_plate = lambda frame, roi: calls.append(roi) or dict(results[len(calls) - 2])
        try:
            return station.read_at(EMPTY, (600, 500, 100, 40), 85), calls
        finally:
            plate_reader.read_plate, plate_reader.read_detected = orig, orig_fast

    def test_confident_fast_read_is_used_alone(self):
        r, calls = self.run_read(READ)
        self.assertEqual((r["plate"], calls), ("NAB 1234", [("fast", (600, 500, 100, 40))]))

    def test_slow_searches_when_fast_read_fails(self):
        r, calls = self.run_read(NONE, NONE, READ)
        self.assertEqual((r["plate"], calls[1:]), ("NAB 1234", [(600, 500, 100, 40), (550, 460, 200, 120)]))

    def test_keeps_the_best_of_weak_reads(self):
        weak = dict(LOW, plate="NAB 1284", confidence=40.0)
        r, _ = self.run_read(dict(LOW, plate="NAB 1Z3A", confidence=45.0), LOW, weak)
        self.assertEqual(r["plate"], "NAB 1Z34")
        r, _ = self.run_read(dict(LOW, plate="NAB 1Z3A", confidence=60.0), LOW, weak)
        self.assertEqual(r["plate"], "NAB 1Z3A")


class ReadDetectedTest(unittest.TestCase):
    """plate_reader.read_detected with the real EasyOCR model on a drawn plate."""

    def test_reads_a_drawn_plate_and_maps_the_box_back(self):
        import cv2
        import plate_reader
        f = EMPTY.copy()
        cv2.rectangle(f, (500, 400), (800, 500), (245, 245, 245), -1)
        cv2.putText(f, "NAB 1234", (515, 472), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (20, 20, 20), 4)
        r = plate_reader.read_detected(f, (500, 400, 300, 100))
        self.assertEqual(r.get("plate"), "NAB 1234", r)
        x, y, w, h = r["box"]
        self.assertTrue(500 <= x < 560 and 400 <= y < 450 and 200 < w <= 300 and 20 < h <= 100, r["box"])
        self.assertEqual(plate_reader.read_detected(f, (0, 0, 3, 3)), {"found": False})


class PlateDetectorTest(unittest.TestCase):
    def test_model_loads_and_finds_no_plate_in_an_empty_frame(self):
        import plate_detector
        self.assertEqual(plate_detector.detect(EMPTY), [])
        self.assertEqual(plate_detector.detect(person()), [])


class StationBackendTest(AppTest):
    """The station's HTTP client against the real backend over a local socket."""

    def setUp(self):
        super().setUp()
        from werkzeug.serving import make_server
        self.server = make_server("127.0.0.1", 0, self.app, threaded=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()

    def test_heartbeat_and_detection_over_http(self):
        import db
        import plate_reader
        with db.tx() as c:
            pid = db.val(c, "INSERT INTO people (id_number, name, role) VALUES ('1','Juan','Student') RETURNING id")
            db.run(c, "INSERT INTO vehicles (plate, person_id, category) VALUES ('NAB 1234', :p, 'FourWheel')", p=pid)
        b = station.Backend(self.url, "ENTRY", "test-station-key")
        hb = b.heartbeat(camera_ok=True, camera_error=None, preview_url="http://127.0.0.1:8601/stream")
        self.assertEqual((hb["enabled"], hb["camera_index"], hb["busy"]), (True, 0, False))
        jpeg = plate_reader.crop_jpeg(car(), READ["box"])
        self.assertEqual(b.detection("NAB 1234", 96.0, jpeg)["status"], "ALLOWED")
        self.assertEqual(b.detection("", 0, plate_reader.crop_jpeg(car()))["status"], "MANUAL_REQUIRED")
        self.assertTrue(b.heartbeat(camera_ok=True)["busy"])
        bad = station.Backend(self.url, "ENTRY", "wrong-key")
        with self.assertRaises(Exception):
            bad.heartbeat(camera_ok=True)
        with db.tx() as c:
            e = db.row(c, "SELECT * FROM gate_events")
        self.assertEqual((e["plate"], e["source"], e["ocr_confidence"]), ("NAB 1234", "CAMERA", 96.0))
        self.assertTrue(e["image_path"])
