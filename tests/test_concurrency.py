"""Many gate requests at the same moment, each in its own thread and database connection."""
from tests.base import DBTest  # first: switches to the test database
import json
import threading
from collections import Counter

import db
import gate


def set_setting(key, value):
    with db.tx() as c:
        db.run(c, """INSERT INTO settings (key, value) VALUES (:k, CAST(:v AS jsonb))
                     ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value""", k=key, v=json.dumps(value))


def gate_call(station, plate, category=None, station_lock=True):
    """Same steps as the HTTP endpoints. station_lock=False skips the per-station queue to
    prove the plate and category locks alone keep the data correct (e.g. several entry lanes)."""
    with db.tx() as c:
        if station_lock:
            gate._station(c, station)
        return gate.process(c, station, plate, "MANUAL", "tester", category=category)["status"]


def run_together(calls):
    """Start all calls at once (barrier) and return their results in order."""
    results = [None] * len(calls)
    start = threading.Barrier(len(calls))

    def worker(i, args):
        start.wait()
        try:
            results[i] = gate_call(*args)
        except Exception as e:  # noqa: BLE001
            results[i] = f"ERROR {type(e).__name__}: {e}"

    threads = [threading.Thread(target=worker, args=(i, a)) for i, a in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return results


def inside(category=None):
    with db.tx() as c:
        return db.val(c, "SELECT count(*) FROM parking_sessions WHERE status='INSIDE'"
                      + (" AND category=:c" if category else ""), c=category)


class ConcurrencyTest(DBTest):
    def test_capacity_never_exceeded(self):
        set_setting("capacity_motorcycle", 20)
        for lock in (True, False):
            with self.subTest(station_lock=lock):
                with db.tx() as c:
                    db.run(c, "DELETE FROM parking_sessions; DELETE FROM gate_events;")
                res = run_together([("ENTRY", f"MC {i:04d}", "Motorcycle", lock) for i in range(30)])
                self.assertEqual(Counter(res), {"ALLOWED": 20, "DENIED_CAPACITY": 10}, res)
                self.assertEqual(inside("Motorcycle"), 20)

    def test_same_plate_many_times_creates_one_session(self):
        res = run_together([("ENTRY", "NAB 1234", "FourWheel", False) for _ in range(12)])
        self.assertEqual(Counter(res), {"ALLOWED": 1, "DENIED_DUPLICATE": 11}, res)
        self.assertEqual(inside(), 1)

    def test_entry_and_exit_at_the_same_time(self):
        for i in range(10):
            gate_call("ENTRY", f"OLD {i:03d}", "FourWheel")
        calls = [("EXIT", f"OLD {i:03d}") for i in range(10)] + [("ENTRY", f"NEW {i:03d}", "Motorcycle") for i in range(10)]
        res = run_together(calls)
        self.assertEqual(Counter(res), {"ALLOWED": 20}, res)
        with db.tx() as c:
            st = {r["k"]: r["n"] for r in db.rows(
                c, "SELECT left(plate, 3) AS k, count(*) FILTER (WHERE status='INSIDE') AS n FROM parking_sessions GROUP BY 1")}
        self.assertEqual(st, {"OLD": 0, "NEW": 10})

    def test_conflicting_entry_and_exit_for_same_plate(self):
        # the vehicle is inside; an exit and a duplicate entry for it arrive together, 15 rounds
        outcomes = Counter()
        for _ in range(15):
            with db.tx() as c:
                db.run(c, "DELETE FROM parking_sessions; DELETE FROM gate_events;")
            gate_call("ENTRY", "NAB 1234", "FourWheel")
            exit_res, entry_res = run_together([("EXIT", "NAB 1234"), ("ENTRY", "NAB 1234", "FourWheel")])
            n = inside()
            # only two orders are possible, and each leaves a consistent state
            self.assertIn((exit_res, entry_res, n), {("ALLOWED", "ALLOWED", 1), ("ALLOWED", "DENIED_DUPLICATE", 0)})
            outcomes[entry_res] += 1
        print("\n  same-plate entry/exit race outcomes:", dict(outcomes))

    def test_single_camera_mode_one_at_a_time(self):
        set_setting("single_camera_mode", True)
        res = run_together([("ENTRY", "NAB 1234", "FourWheel", False) for _ in range(9)])
        with db.tx() as c:
            dirs = Counter(r["direction"] for r in db.rows(c, "SELECT direction FROM gate_events"))
            states = Counter(r["status"] for r in db.rows(c, "SELECT status FROM parking_sessions"))
        self.assertEqual(Counter(res), {"ALLOWED": 9})
        # strictly alternating entry, exit, entry, ... : 5 entries and 4 exits, one vehicle left inside
        self.assertEqual((dirs["ENTRY"], dirs["EXIT"]), (5, 4))
        self.assertEqual((states["INSIDE"], states["COMPLETED"]), (1, 4))
