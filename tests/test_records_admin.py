from tests.test_gate import GateBase  # first: switches to the test database
import io
import os

import config
import db
import manage


class RecordsTest(GateBase):
    def setUp(self):
        super().setUp()
        self.manual("ENTRY", "NAB 1234")                          # registered car, still inside
        self.manual("ENTRY", "123 ABC")                           # registered motorcycle
        self.manual("EXIT", "123 ABC")                            # completed
        self.manual("ENTRY", "WRX 4821", "FourWheel")             # visitor
        sid = self.sessions("WRX 4821")[0]["id"]
        self.g.patch(f"/api/sessions/{sid}/visitor", json={"visitor_name": "Ana Reyes"})
        self.manual("EXIT", "WRX 4821")
        self.manual("ENTRY", "NAB 1234")                          # denied duplicate
        self.manual("EXIT", "ZZZ 999")                            # denied: no session

    def get(self, who, kind, qs=""):
        r = who.get(f"/api/records/{kind}?{qs}")
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()

    def test_three_views(self):
        e = self.get(self.g, "entries")
        self.assertEqual(e["total"], 4)
        by_plate = {(r["plate"], r["result"]): r for r in e["rows"]}
        nab = by_plate[("NAB 1234", "ALLOWED")]
        self.assertEqual((nab["owner_name"], nab["owner_id_number"], nab["is_visitor"], nab["category"]),
                         ("Juan Dela Cruz", "2021-12345", False, "FourWheel"))
        self.assertIn(("NAB 1234", "DENIED_DUPLICATE"), by_plate)
        self.assertEqual(by_plate[("WRX 4821", "ALLOWED")]["owner_name"], "Ana Reyes")  # visitor name when given
        x = self.get(self.g, "exits")
        self.assertEqual(sorted((r["plate"], r["result"]) for r in x["rows"]),
                         [("123 ABC", "ALLOWED"), ("WRX 4821", "ALLOWED"), ("ZZZ 999", "DENIED_NO_SESSION")])
        self.assertEqual(next(r for r in x["rows"] if r["plate"] == "ZZZ 999")["owner_name"], "Visitor")
        c = self.get(self.g, "completed")
        self.assertEqual(sorted(r["plate"] for r in c["rows"]), ["123 ABC", "WRX 4821"])
        self.assertTrue(all(r["duration_seconds"] >= 0 and r["exited_at"] >= r["entered_at"] for r in c["rows"]))

    def test_session_ids_are_separate_from_person_ids(self):
        rows = self.get(self.a, "completed")["rows"]
        self.assertEqual(len({r["id"] for r in rows}), 2)
        self.assertTrue(all(isinstance(r["id"], int) for r in rows))

    def test_duration_is_exit_minus_entry(self):
        with db.tx() as c:
            db.run(c, """UPDATE parking_sessions SET entered_at = exited_at - interval '2 hours 15 minutes'
                         WHERE plate='123 ABC'""")
        r = next(r for r in self.get(self.a, "completed")["rows"] if r["plate"] == "123 ABC")
        self.assertEqual(r["duration_seconds"], 2 * 3600 + 15 * 60)

    def test_filters(self):
        g = lambda kind, qs: sorted(r["plate"] for r in self.get(self.a, kind, qs)["rows"])  # noqa: E731
        self.assertEqual(g("entries", "q=nab1234"), ["NAB 1234", "NAB 1234"])
        self.assertEqual(g("entries", "q=juan"), ["123 ABC", "NAB 1234", "NAB 1234"])
        self.assertEqual(g("entries", "q=2021-12345"), ["123 ABC", "NAB 1234", "NAB 1234"])
        self.assertEqual(g("entries", "q=ana"), ["WRX 4821"])
        self.assertEqual(g("entries", "category=Motorcycle"), ["123 ABC"])
        self.assertEqual(g("entries", "kind=visitor"), ["WRX 4821"])
        self.assertEqual(g("completed", "kind=registered"), ["123 ABC"])
        with db.tx() as c:
            db.run(c, "UPDATE gate_events SET created_at = '2026-01-15 10:00+08' WHERE plate='123 ABC'")
            db.run(c, "UPDATE parking_sessions SET entered_at = '2026-01-15 09:00+08', exited_at='2026-01-15 10:00+08' WHERE plate='123 ABC'")
        self.assertEqual(g("entries", "from=2026-01-15&to=2026-01-15"), ["123 ABC"])
        self.assertEqual(g("completed", "to=2026-01-15"), ["123 ABC"])
        self.assertNotIn("123 ABC", g("entries", "from=2026-01-16"))
        self.assertEqual(self.a.get("/api/records/entries?from=yesterday").status_code, 400)
        self.assertEqual(self.a.get("/api/records/other").status_code, 404)

    def test_historical_owner_kept_after_transfer(self):
        with db.tx() as c:
            vid = db.val(c, "SELECT id FROM vehicles WHERE plate='123 ABC'")
            maria = db.val(c, "SELECT id FROM people WHERE id_number='FAC-001'")
        self.assertEqual(self.a.post(f"/api/vehicles/{vid}/transfer", json={"person_id": maria}).status_code, 200)
        r = next(r for r in self.get(self.a, "completed")["rows"] if r["plate"] == "123 ABC")
        self.assertEqual((r["owner_name"], r["owner_id_number"]), ("Juan Dela Cruz", "2021-12345"))

    def test_guard_cannot_change_records(self):
        eid = self.get(self.g, "entries")["rows"][0]["id"]
        for m, url in (("delete", f"/api/records/entries/{eid}"), ("put", "/api/records/entries"),
                       ("patch", f"/api/records/entries/{eid}")):
            self.assertIn(getattr(self.g, m)(url, json={}).status_code, (404, 405))
        with db.tx() as c:
            self.assertEqual(db.val(c, "SELECT count(*) FROM gate_events"), 7)

    def test_dashboard(self):
        d = self.g.get("/api/dashboard").get_json()
        self.assertEqual((d["inside_total"], d["fourwheel_inside"], d["motorcycles_inside"], d["visitors_inside"]), (1, 1, 0, 0))
        self.assertEqual((d["motorcycle_capacity"], d["fourwheel_capacity"], d["people"], d["vehicles"]), (50, 20, 2, 3))
        self.assertEqual((d["today_entries"], d["today_exits"]), (3, 2))  # denied attempts are not counted
        self.assertEqual(d["cameras"], {"ENTRY": "OFFLINE", "EXIT": "OFFLINE"})
        self.assertEqual(len(d["recent"]), 7)
        self.assertEqual(d["recent"][0]["plate"], "ZZZ 999")
        self.assertEqual((len(d["hourly"]), sum(d["hourly"])), (24, 3))


class ReportsTest(RecordsTest):
    def test_csv_and_pdf(self):
        r = self.a.get("/api/reports/completed.csv?kind=visitor")
        self.assertEqual(r.status_code, 200)
        lines = r.data.decode("utf-8-sig").strip().splitlines()
        self.assertEqual(lines[0], "Plate Number,Owner Name,ID Number,Type,Category,Entry,Exit,Duration,Status")
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].startswith("WRX 4821,Ana Reyes,,Visitor,Four-wheel vehicle,"))
        e = self.a.get("/api/reports/entries.csv").data.decode("utf-8-sig")
        self.assertIn("Denied: already inside", e)
        for kind in ("entries", "exits", "completed"):
            p = self.a.get(f"/api/reports/{kind}.pdf?category=FourWheel")
            self.assertEqual((p.status_code, p.data[:5], p.mimetype), (200, b"%PDF-", "application/pdf"))
        self.assertEqual(self.a.get("/api/reports/entries.xlsx").status_code, 404)

    def test_guard_cannot_export(self):
        self.assertEqual(self.g.get("/api/reports/entries.csv").status_code, 403)
        self.assertEqual(self.g.get("/api/reports/completed.pdf").status_code, 403)

    # the inherited record tests already ran in RecordsTest
    test_three_views = test_filters = test_dashboard = test_session_ids_are_separate_from_person_ids = None
    test_duration_is_exit_minus_entry = test_historical_owner_kept_after_transfer = test_guard_cannot_change_records = None


class SettingsLogsTest(GateBase):
    def test_settings_validation_and_log(self):
        s = self.g.get("/api/settings").get_json()["settings"]
        self.assertEqual(s, {"entry_camera": 0, "exit_camera": 1, "single_camera_mode": False, "capacity_motorcycle": 50,
                             "capacity_fourwheel": 20, "gate_open_seconds": 10, "image_retention_days": 30,
                             "ocr_threshold": 85})
        self.assertEqual(self.g.put("/api/settings", json={"capacity_motorcycle": 60}).status_code, 403)
        for bad in ({"capacity_motorcycle": 0}, {"capacity_fourwheel": "20"}, {"gate_open_seconds": 1000},
                    {"single_camera_mode": "yes"}, {"image_retention_days": 2.5}, {"admin": True},
                    {"capacity_motorcycle": True}):
            self.assertEqual(self.a.put("/api/settings", json=bad).status_code, 400, bad)
        r = self.a.put("/api/settings", json={"capacity_motorcycle": 60, "single_camera_mode": True, "gate_open_seconds": 10})
        self.assertEqual(r.get_json()["settings"]["capacity_motorcycle"], 60)
        log = self.logs("Changed settings")
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["details"], {"capacity_motorcycle": [50, 60], "single_camera_mode": [False, True]})
        self.assertEqual(self.state("ENTRY")["enabled"], True)
        self.assertEqual(self.state("EXIT")["enabled"], False)

    def test_activity_log_search(self):
        self.manual("ENTRY", "WRX 4821", "Motorcycle")
        self.g.post("/api/stations/ENTRY/barrier", json={"action": "close"})
        self.assertEqual(self.g.get("/api/logs").status_code, 403)
        all_ = self.a.get("/api/logs").get_json()
        self.assertGreaterEqual(all_["total"], 2)
        rows = self.a.get("/api/logs?account=guard1&action=manual gate").get_json()["rows"]
        self.assertEqual([(r["account"], r["action"], r["target"]) for r in rows], [("guard1", "Manual gate command", "ENTRY")])
        self.assertEqual(self.a.get("/api/logs?q=wrx").get_json()["rows"][0]["action"], "Manual plate transaction")
        today = __import__("datetime").date.today().isoformat()
        self.assertEqual(self.a.get(f"/api/logs?from={today}&to={today}").get_json()["total"], all_["total"])
        self.assertEqual(self.a.get("/api/logs?from=2000-01-01&to=2000-01-02").get_json()["total"], 0)
        for m in ("delete", "put", "patch"):
            self.assertIn(getattr(self.a, m)("/api/logs", json={}).status_code, (404, 405))

    def test_image_review(self):
        self.detect("ENTRY", "NAB 1234")
        self.assertEqual(self.g.get("/api/images").status_code, 403)
        rows = self.a.get("/api/images").get_json()["rows"]
        self.assertEqual((len(rows), rows[0]["plate"], rows[0]["ocr_plate"]), (1, "NAB 1234", "NAB 1234"))
        self.assertTrue(rows[0]["delete_after"] > rows[0]["created_at"])
        self.assertEqual(self.a.get("/api/images?corrected=1").get_json()["total"], 0)


class BackupTest(GateBase):
    def test_backup_create_list_download_restore(self):
        self.manual("ENTRY", "NAB 1234")
        self.assertEqual(self.g.post("/api/backups").status_code, 403)
        r = self.a.post("/api/backups")
        self.assertEqual(r.status_code, 201, r.get_json())
        name = r.get_json()["backup"]["name"]
        self.assertTrue(os.path.getsize(os.path.join(config.BACKUP_DIR, name)) > 1000)
        self.assertEqual(self.a.post("/api/backups").get_json()["backup"]["name"] != name, True)  # never overwrites
        self.assertEqual(len(self.a.get("/api/backups").get_json()["backups"]), 2)
        d = self.a.get(f"/api/backups/{name}")
        self.assertEqual((d.status_code, d.data[:5]), (200, b"PGDMP"))
        d.close()
        self.assertEqual(self.a.get("/api/backups/..%2F.env").status_code, 404)
        self.assertEqual(len(self.logs("Created backup")), 2)
        # change data, then restore the backup into the test database
        self.manual("EXIT", "NAB 1234")
        with db.tx() as c:
            db.run(c, "DELETE FROM vehicles WHERE plate='XYZ 789'")
        db.engine.dispose()
        manage.restore_file(os.path.join(config.BACKUP_DIR, name), config.DATABASE_URL)
        db.engine.dispose()
        with db.tx() as c:
            self.assertEqual(db.val(c, "SELECT status FROM parking_sessions WHERE plate='NAB 1234'"), "INSIDE")
            self.assertEqual(db.val(c, "SELECT count(*) FROM vehicles"), 3)
            self.assertEqual(db.val(c, "SELECT count(*) FROM accounts"), 3)
            self.assertEqual(db.val(c, "SELECT count(*) FROM activity_logs WHERE action='Manual plate transaction'"), 1)
        # the activity log protection survives a restore
        from sqlalchemy.exc import ProgrammingError
        with self.assertRaises(ProgrammingError), db.tx() as c:
            db.run(c, "DELETE FROM activity_logs")
        _ = io  # keep import
