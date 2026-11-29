"""Gate station process: camera -> plate detection -> plate reading -> central backend.

  python station.py --station entry
  python station.py --station exit --server http://192.168.1.10:5000   (station on another laptop)

Each gate runs its own process with its own camera, plate detector and OCR model, so Entry and Exit
work independently. The station only reports what it read; the backend makes every decision.
Needs STATION_KEY (same value as the backend's .env).
"""
import argparse
import json
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2

import config

SEEN_FRAMES = 2         # a plate must be detected in this many frames in a row before it counts as a vehicle
PLATE_LOST = 0.5        # seconds of frames without a plate before the plate counts as gone (one missed frame is not)
RETRY_WINDOW = 4.0      # seconds to find a readable plate before asking the guard
AGREE_READS = 2         # a plate is sent as read only when this many confident reads in a row agree
EMPTY_QUIET = 1.5       # seconds of frames without a plate before the next vehicle is expected
SAME_PLATE_SECONDS = 20
QUEUE_CHECK_EVERY = 1.0  # while a vehicle is at the gate, look for a different plate behind it


def read_at(frame, box, threshold):
    """EasyOCR on a detected plate: a fast read of the plate box, then (if that is not confident) the slower
    search of the plate box and of a wider area."""
    import plate_reader
    fast = plate_reader.read_detected(frame, box)
    if fast["found"] and fast["confidence"] >= threshold:
        return fast
    r = plate_reader.read_plate(frame, roi=box)
    if fast["found"] and (not r["found"] or fast["confidence"] > r["confidence"]):
        r = fast
    if r["found"] and r["confidence"] >= threshold:
        return r
    h, w = frame.shape[:2]
    x, y, bw, bh = box
    x0, y0 = max(0, x - bw // 2), max(0, y - bh)
    wide = plate_reader.read_plate(frame, roi=(x0, y0, min(w, x + bw + bw // 2) - x0, min(h, y + 2 * bh) - y0))
    if wide["found"] and (not r["found"] or wide["confidence"] > r["confidence"]):
        return wide
    return r


class Recognizer:
    """The per-station state machine. Kept free of camera and network code so it can be tested.

    detect_fn(frame) -> [(x, y, w, h, score), ...] plate boxes; read_fn(frame, box) -> plate_reader result;
    send_fn(plate, confidence, frame, box, unreadable). lane: optional (x, y, w, h); plates whose centre is
    outside it are ignored. Plates count as gone only after `seconds` of frames without one, so a slow OCR read
    (several seconds) does not make a vehicle look gone."""

    IDLE, VEHICLE, COOLDOWN = "IDLE", "VEHICLE", "COOLDOWN"

    def __init__(self, detect_fn, read_fn, send_fn, threshold=85, lane=None):
        self.detect, self.read, self.send = detect_fn, read_fn, send_fn
        self.threshold, self.lane = threshold, lane
        self.state = self.IDLE
        self.since = 0.0
        self.streak = 0           # frames in a row with a plate
        self.absent_since = 0.0   # time of the first frame without a plate since one was seen (None: plate in view)
        self.best = None          # best read during this vehicle (the guess shown to the guard)
        self.votes = []           # the latest confident reads in a row, all of the same plate
        self.queue_vote = None    # confident read of a different plate while in cooldown, waiting for a second
        self.last_sent = {}       # plate -> time sent
        self.last_queue_check = 0.0
        self.box = None

    def plate_box(self, frame):
        """The largest detected plate inside the lane (usually the nearest vehicle), as (x, y, w, h), or None."""
        boxes = [d[:4] for d in self.detect(frame)]
        if self.lane:
            lx, ly, lw, lh = self.lane
            boxes = [b for b in boxes if lx <= b[0] + b[2] / 2 <= lx + lw and ly <= b[1] + b[3] / 2 <= ly + lh]
        return max(boxes, key=lambda b: b[2] * b[3]) if boxes else None

    def _gone(self, now, seconds):
        """No plate in the frames of the last `seconds` (frames actually looked at, not time spent reading)."""
        return self.absent_since is not None and now - self.absent_since >= seconds

    def step(self, frame, now, busy=False, enabled=True):
        if not enabled:
            self.state, self.streak = self.IDLE, 0
            return
        box = self.plate_box(frame)
        if box:
            self.streak, self.absent_since = self.streak + 1, None
        else:
            self.streak = 0
            if self.absent_since is None:
                self.absent_since = now
        if self.state == self.IDLE:
            if self.streak >= SEEN_FRAMES and not busy:
                self.state, self.since, self.best = self.VEHICLE, now, None
                self.box, self.votes = box, []
        if self.state == self.VEHICLE:
            if now - self.since >= RETRY_WINDOW:  # decided on this new frame, not on the frame before a long read
                if self._gone(now, PLATE_LOST):
                    self.state = self.IDLE  # the plate left without stopping: no prompt
                elif box:
                    self._finish(now, frame, self.best, unreadable=True)  # no agreement: the guard confirms the guess
                return
            if box:  # every frame: a stopped vehicle gives near-identical frames, and agreement needs two reads
                self.box = box
                r = self.read(frame, box)
                if r["found"] and r["confidence"] >= self.threshold:
                    self.votes = [v for v in self.votes if v["plate"] == r["plate"]] + [r]  # agreeing reads in a row
                    if len(self.votes) >= AGREE_READS:
                        self._finish(now, frame, r)
                        return
                else:
                    self.votes = []
                if r["found"] and (self.best is None or r["confidence"] > self.best["confidence"]):
                    self.best = r
            return
        if self.state == self.COOLDOWN:
            if box:
                # a different vehicle queued right behind the first one
                if now - self.last_queue_check >= QUEUE_CHECK_EVERY and not busy:
                    self.last_queue_check = now
                    r = self.read(frame, box)
                    if r["found"] and r["confidence"] >= self.threshold and not self._recent(r["plate"], now):
                        if self.queue_vote == r["plate"]:
                            self._finish(now, frame, r)
                        else:
                            self.queue_vote = r["plate"]
            elif self._gone(now, EMPTY_QUIET):
                self.state = self.IDLE

    def _recent(self, plate, now):
        return now - self.last_sent.get(plate, -1e9) < SAME_PLATE_SECONDS

    def _finish(self, now, frame, r, unreadable=False):
        self.state, self.since, self.queue_vote = self.COOLDOWN, now, None
        plate = r["plate"] if r else ""
        if not unreadable and self._recent(plate, now):
            return  # the same vehicle again: the backend already has it
        if plate:
            self.last_sent[plate] = now  # also the guess behind a guard prompt: not re-sent by the queue check
        self.send(plate, r["confidence"] if r else 0, frame, r["box"] if r else self.box, unreadable)


class Backend:
    def __init__(self, server, station, key):
        self.base = server.rstrip("/") + f"/api/stations/{station}"
        self.key = key

    def _post(self, path, data, content_type):
        req = urllib.request.Request(self.base + path, data=data, method="POST",
                                     headers={"Content-Type": content_type, "X-Station-Key": self.key})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read() or b"{}")

    def heartbeat(self, **status):
        return self._post("/heartbeat", json.dumps(status).encode(), "application/json")

    def detection(self, plate, confidence, jpeg):
        b = uuid.uuid4().hex
        parts = [f'--{b}\r\nContent-Disposition: form-data; name="plate"\r\n\r\n{plate}\r\n'.encode(),
                 f'--{b}\r\nContent-Disposition: form-data; name="confidence"\r\n\r\n{confidence}\r\n'.encode()]
        if jpeg:
            parts.append(f'--{b}\r\nContent-Disposition: form-data; name="image"; filename="plate.jpg"\r\n'
                         f'Content-Type: image/jpeg\r\n\r\n'.encode() + jpeg + b"\r\n")
        parts.append(f"--{b}--\r\n".encode())
        return self._post("/detections", b"".join(parts), f"multipart/form-data; boundary={b}")


class Station:
    def __init__(self, name, backend, preview_url, lane=None):
        self.name, self.backend, self.preview_url, self.lane = name, backend, preview_url, lane
        self.frame, self.frame_seq = None, 0
        self.camera_index, self.camera_ok, self.camera_error = None, False, "Starting"
        self.enabled, self.busy, self.threshold, self.backend_ok = True, False, 85, None
        self.lock = threading.Lock()
        self.jpeg, self.jpeg_t = None, 0.0

    # --- camera ---
    def camera_loop(self):
        cap, index, failures = None, None, 0
        while True:
            want = self.camera_index
            if want is None:
                time.sleep(0.5)
                continue
            if cap is None or want != index:
                if cap is not None:
                    cap.release()
                index = want
                cap = cv2.VideoCapture(index, cv2.CAP_DSHOW) if hasattr(cv2, "CAP_DSHOW") else cv2.VideoCapture(index)
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                if not cap.isOpened():
                    self.camera_ok, self.camera_error = False, f"Camera {index} not found"
                    cap.release()
                    cap = None
                    time.sleep(2)
                    continue
            ok, frame = cap.read()
            if ok and frame is not None:
                failures = 0
                with self.lock:
                    self.frame, self.frame_seq = frame, self.frame_seq + 1
                self.camera_ok, self.camera_error = True, None
            else:
                failures += 1
                if failures >= 10:
                    self.camera_ok, self.camera_error = False, f"Camera {index} stopped sending frames"
                    cap.release()
                    cap = None
                    time.sleep(2)

    # --- backend ---
    def heartbeat_loop(self):
        while True:
            try:
                r = self.backend.heartbeat(camera_ok=self.camera_ok, camera_error=self.camera_error,
                                           preview_url=self.preview_url)
                self.enabled, self.busy, self.threshold = r["enabled"], r["busy"], r["ocr_threshold"]
                self.camera_index = r["camera_index"]
                if self.backend_ok is not True:
                    print(f"[{self.name}] connected to backend")
                self.backend_ok = True
            except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
                if self.backend_ok is not False:
                    print(f"[{self.name}] backend unreachable, retrying: {e}")
                self.backend_ok = False
            time.sleep(2)

    def send(self, plate, confidence, frame, box, unreadable):
        import plate_reader
        jpeg = plate_reader.crop_jpeg(frame, box)
        try:
            r = self.backend.detection(plate, confidence if not unreadable else min(confidence, 1), jpeg)
            print(f"[{self.name}] {'unreadable' if unreadable else plate} ({confidence}%) -> {r.get('status')}")
            self.busy = r.get("status") in ("MANUAL_REQUIRED", "NEEDS_CATEGORY", "BUSY")
        except (urllib.error.URLError, OSError, ValueError) as e:
            print(f"[{self.name}] could not send {plate or 'unreadable plate'}: {e}")

    # --- recognition ---
    def recognition_loop(self):
        import plate_detector
        import plate_reader
        t = time.perf_counter()
        plate_reader.load()
        print(f"[{self.name}] plate reader ready in {time.perf_counter() - t:.1f} s")
        rec = Recognizer(plate_detector.detect, lambda f, box: read_at(f, box, self.threshold), self.send, lane=self.lane)
        seen = 0
        while True:
            with self.lock:
                frame, seq = self.frame, self.frame_seq
            if frame is None or seq == seen or not self.camera_ok or self.backend_ok is False:
                time.sleep(0.03)
                continue
            seen = seq
            rec.threshold = self.threshold
            rec.step(frame, time.monotonic(), busy=self.busy, enabled=self.enabled)

    # --- live preview for the Gate Monitor ---
    def preview_jpeg(self):
        now = time.monotonic()
        if now - self.jpeg_t > 0.12:  # at most ~8 preview frames per second
            with self.lock:
                frame = self.frame
            if frame is not None:
                small = cv2.resize(frame, (640, int(frame.shape[0] * 640 / frame.shape[1])))
                self.jpeg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])[1].tobytes()
                self.jpeg_t = now
        return self.jpeg


def preview_server(station, host, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path != "/stream":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    jpeg = station.preview_jpeg() if station.camera_ok else None
                    if jpeg:
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                    time.sleep(0.12)
            except (ConnectionError, OSError):
                pass

    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def parse_lane(text):
    try:
        lane = tuple(int(v) for v in text.split(","))
    except ValueError:
        lane = ()
    if len(lane) != 4 or min(lane) < 0 or lane[2] == 0 or lane[3] == 0:
        raise argparse.ArgumentTypeError("expected x,y,w,h, e.g. 200,100,880,620")
    return lane


def main():
    ap = argparse.ArgumentParser(description="QCU parking gate station")
    ap.add_argument("--station", required=True, choices=["entry", "exit"])
    ap.add_argument("--server", default=f"http://127.0.0.1:{config.PORT}")
    ap.add_argument("--preview-host", default="127.0.0.1", help="0.0.0.0 to show the preview on other laptops")
    ap.add_argument("--public-host", default="127.0.0.1", help="this laptop's address as seen by the browsers")
    ap.add_argument("--preview-port", type=int)
    ap.add_argument("--torch-threads", type=int, default=2,
                    help="CPU threads for plate detection and OCR (two stations share the CPU)")
    ap.add_argument("--lane", type=parse_lane, help="x,y,w,h in camera pixels (1280x720): ignore plates outside it")
    a = ap.parse_args()
    if not config.STATION_KEY:
        raise SystemExit("STATION_KEY is not set (see .env on the backend)")
    name = a.station.upper()
    port = a.preview_port or (8601 if name == "ENTRY" else 8602)
    import plate_detector
    import plate_reader
    plate_reader.torch_threads(a.torch_threads)
    plate_detector.load(a.torch_threads)
    st = Station(name, Backend(a.server, name, config.STATION_KEY), f"http://{a.public_host}:{port}/stream", a.lane)
    preview_server(st, a.preview_host, port)
    for target in (st.camera_loop, st.heartbeat_loop):
        threading.Thread(target=target, daemon=True).start()
    print(f"[{name}] station started; backend {a.server}; preview http://{a.public_host}:{port}/stream")
    try:
        st.recognition_loop()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
