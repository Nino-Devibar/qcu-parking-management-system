"""Start the whole system on one laptop: backend + Entry station + Exit station.

  python run.py                  backend and both stations
  python run.py --stations entry backend and the Entry station only (e.g. one camera)
  python run.py --stations none  backend only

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
    a = ap.parse_args()
    names = [s for s in a.stations.split(",") if s in ("entry", "exit")]
    py = sys.executable
    procs = [subprocess.Popen([py, os.path.join(BASE, "app.py")], cwd=BASE)]
    time.sleep(3)  # let the backend start listening first
    for n in names:
        procs.append(subprocess.Popen([py, os.path.join(BASE, "station.py"), "--station", n], cwd=BASE))
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(1)
        print("A process stopped; shutting down the rest.")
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
