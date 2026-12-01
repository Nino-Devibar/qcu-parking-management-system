"""Start the whole system on one laptop: backend + stations + ESP32 lights and gates.

  python run.py                       backend, both stations, and the ESP32 (lights, gates, screen)
  python run.py --stations entry      backend and the Entry station only (one camera)
  python run.py --stations none       backend only
  python run.py --no-lights           everything except the ESP32

If the ESP32 is not plugged in, the lights program stops by itself and the rest keeps running.
Press Ctrl+C to stop everything. To move a station to another laptop later, run
station.py there instead (see README).
"""
import argparse
import os
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stations", default="entry,exit", help="entry,exit | entry | exit | none")
    ap.add_argument("--no-lights", action="store_true", help="do not start the ESP32 lights/gates program")
    a = ap.parse_args()
    names = [s for s in a.stations.split(",") if s in ("entry", "exit")]
    py = sys.executable

    # core programs: if one of these stops, everything shuts down
    core = [subprocess.Popen([py, os.path.join(BASE, "app.py")], cwd=BASE)]
    time.sleep(3)  # let the backend start listening first
    for n in names:
        core.append(subprocess.Popen([py, os.path.join(BASE, "station.py"), "--station", n], cwd=BASE))

    # optional program: the ESP32. If it stops (for example, the board is unplugged), the system keeps running.
    lights = None
    if not a.no_lights:
        time.sleep(2)
        lights = subprocess.Popen([py, os.path.join(BASE, "gate_lights.py")], cwd=BASE)
        print("ESP32 lights and gates program started (close Arduino Serial Monitor if it fails).")

    procs = core + ([lights] if lights else [])
    try:
        while all(p.poll() is None for p in core):
            if lights and lights.poll() is not None:
                print("ESP32 program stopped. Check the USB cable and COM port. The system keeps running.")
                lights = None
            time.sleep(1)
        print("A core process stopped; shutting down the rest.")
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()