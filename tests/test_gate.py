from tests.base import AppTest  # first: switches to the test database
import io
import os

import config
import db
import gate

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200  # enough for the JPEG signature check
KEY = {"X-Station-Key": "test-station-key"}


class GateBase(AppTest):
    def setUp(self):
        super().setUp()
        self.a = self.admin()
        self.account("guard1")
        self.g = self.login("guard1")
        self.st = self.client()
        with db.tx() as c:
            juan = db.val(c, "INSERT INTO people (id_number, name, role) VALUES ('2021-12345','Juan Dela Cruz','Student') RETURNING id")
            maria = db.val(c, "INSERT INTO people (id_number, name, role) VALUES ('FAC-001','Maria Santos','Faculty') RETURNING id")
            db.run(c, "INSERT INTO vehicles (plate, person_id, category) VALUES ('NAB 1234', :p, 'FourWheel')", p=juan)
            db.run(c, "INSERT INTO vehicles (plate, person_id, category) VALUES ('123 ABC', :p, 'Motorcycle')", p=juan)
            db.run(c, "INSERT INTO vehicles (plate, person_id) VALUES ('XYZ 789', :p)", p=maria)  # Unclassified

    def setting(self, key, value):
        import json
        with db.tx() as c:
            db.run(c, """INSERT INTO settings (key, value) VALUES (:k, CAST(:v AS jsonb))
                         ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value""", k=key, v=json.dumps(value))

    def detect(self, station, plate, conf=95, image=True):
        data = {"plate": plate or "", "confidence": str(conf)}
        if image:
            data["image"] = (io.BytesIO(JPEG), "plate.jpg")
        r = self.st.post(f"/api/stations/{station}/detections", data=data, headers=KEY, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()["status"]

    def manual(self, station, plate, category=None, who=None):
        r = (who or self.g).post(f"/api/stations/{station}/manual", json={"plate": plate, "category": category})
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()

    def state(self, station):
        return self.g.get("/api/stations").get_json()["stations"][station]

    def sessions(self, plate):
        with db.tx() as c:
            return db.rows(c, "SELECT * FROM parking_sessions WHERE plate=:p ORDER BY id", p=plate)

    def logs(self, action):
        with db.tx() as c:
            return db.rows(c, "SELECT * FROM activity_logs WHERE action=:a ORDER BY id", a=action)


class EntryExitTest(GateBase):
    def test_registered_entry_and_exit(self):
        self.assertEqual(self.detect("ENTRY", "NAB 1234"), "ALLOWED")
        s = self.sessions("NAB 1234")[0]
        self.assertEqual((s["status"], s["is_visitor"], s["owner_name"], s["owner_id_number"], s["category"]),
                         ("INSIDE", False, "Juan Dela Cruz", "2021-12345", "FourWheel"))
        st = self.state("ENTRY")
        self.assertEqual((st["barrier"], st["last_event"]["result"], st["last_event"]["source"]), ("OPEN", "ALLOWED", "CAMERA"))
        self.assertTrue(st["last_event"]["image_path"])
        self.assertEqual(self.state("EXIT")["barrier"], "CLOSED")  # the other gate is untouched
        self.assertEqual(self.detect("EXIT", "NAB 1234"), "ALLOWED")
        s = self.sessions("NAB 1234")[0]
        self.assertEqual(s["status"], "COMPLETED")
        self.assertGreaterEqual(s["exited_at"], s["entered_at"])

    def test_visitor_needs_category_then_enters(self):
        self.assertEqual(self.detect("ENTRY", "WRX 4821"), "NEEDS_CATEGORY")
        p = self.state("ENTRY")["pending"]
        self.assertEqual((p["type"], p["plate"], p["is_visitor"]), ("CATEGORY", "WRX 4821", True))
        self.assertEqual(self.detect("ENTRY", "CPL 7305"), "BUSY")  # the open choice is not replaced
        self.assertEqual(self.g.post("/api/stations/ENTRY/classify", json={"category": "Truck"}).status_code, 400)
        r = self.g.post("/api/stations/ENTRY/classify", json={"category": "Motorcycle"}).get_json()
        self.assertEqual((r["status"], r["event"]["is_visitor"]), ("ALLOWED", True))
        self.assertIsNone(self.state("ENTRY")["pending"])
        s = self.sessions("WRX 4821")[0]
        self.assertEqual((s["is_visitor"], s["category"], s["owner_name"]), (True, "Motorcycle", None))
        self.assertEqual(self.g.patch(f"/api/sessions/{s['id']}/visitor",
                                      json={"visitor_name": "Ana", "visitor_purpose": "Delivery"}).status_code, 200)
        self.assertEqual(self.sessions("WRX 4821")[0]["visitor_name"], "Ana")
        reg = self.manual("ENTRY", "NAB 1234")
        self.assertEqual(self.g.patch(f"/api/sessions/{reg['event']['session_id']}/visitor", json={}).status_code, 409)

    def test_visitor_with_category_enters_at_once(self):
        r = self.manual("ENTRY", "WRX 4821", "FourWheel")
        self.assertEqual((r["status"], r["event"]["source"]), ("ALLOWED", "MANUAL"))
        self.assertEqual(len(self.logs("Manual plate transaction")), 1)

    def test_unclassified_registered_vehicle_classified_at_gate(self):
        self.assertEqual(self.manual("ENTRY", "XYZ 789")["status"], "NEEDS_CATEGORY")
        self.assertEqual(self.g.post("/api/stations/ENTRY/classify", json={"category": "Motorcycle"}).get_json()["status"], "ALLOWED")
        with db.tx() as c:
            self.assertEqual(db.val(c, "SELECT category FROM vehicles WHERE plate='XYZ 789'"), "Motorcycle")
        self.assertEqual(self.logs("Classified vehicle")[0]["account_username"], "guard1")

    def test_duplicate_entry_and_override(self):
        self.assertEqual(self.detect("ENTRY", "NAB 1234"), "ALLOWED")
        self.assertEqual(self.detect("ENTRY", "NAB 1234"), "IGNORED")  # same vehicle seen again
        r = self.manual("ENTRY", "nab1234")
        self.assertEqual(r["status"], "DENIED_DUPLICATE")
        self.assertEqual(len(self.sessions("NAB 1234")), 1)
        eid = r["event"]["id"]
        self.assertEqual(self.g.post(f"/api/gate/events/{eid}/override", json={"reason": ""}).status_code, 400)
        r = self.g.post(f"/api/gate/events/{eid}/override", json={"reason": "Earlier exit was not recorded"}).get_json()
        self.assertEqual(r["status"], "OVERRIDE_DUPLICATE")
        old, new = self.sessions("NAB 1234")
        self.assertEqual((old["status"], new["status"]), ("NO_EXIT", "INSIDE"))
        self.assertEqual(self.g.post(f"/api/gate/events/{eid}/override", json={"reason": "again"}).status_code, 409)
        log = self.logs("Overrode duplicate entry")[0]
        self.assertEqual((log["account_username"], log["target"], log["details"]["reason"], log["details"]["action"]),
                         ("guard1", "NAB 1234", "Earlier exit was not recorded", "Entry allowed"))

    def test_capacity_and_override(self):
        self.setting("capacity_motorcycle", 2)
        self.assertEqual(self.manual("ENTRY", "123 ABC")["status"], "ALLOWED")
        self.assertEqual(self.manual("ENTRY", "MC 0001", "Motorcycle")["status"], "ALLOWED")
        r = self.manual("ENTRY", "MC 0002", "Motorcycle")
        self.assertEqual(r["status"], "DENIED_CAPACITY")
        self.assertEqual(self.manual("ENTRY", "WRX 4821", "FourWheel")["status"], "ALLOWED")  # other category unaffected
        o = self.g.post(f"/api/gate/events/{r['event']['id']}/override", json={"reason": "Official guest"}).get_json()
        self.assertEqual(o["status"], "OVERRIDE_CAPACITY")
        self.assertEqual(self.logs("Overrode capacity")[0]["details"]["reason"], "Official guest")
        self.manual("EXIT", "123 ABC")
        self.assertEqual(self.manual("ENTRY", "MC 0003", "Motorcycle")["status"], "DENIED_CAPACITY")  # 2 still inside

    def test_exit_without_session_and_override(self):
        r = self.manual("EXIT", "NAB 1234")
        self.assertEqual(r["status"], "DENIED_NO_SESSION")
        self.assertEqual(self.state("EXIT")["barrier"], "CLOSED")
        o = self.g.post(f"/api/gate/events/{r['event']['id']}/override", json={"reason": "Entered during outage"}).get_json()
        self.assertEqual(o["status"], "OVERRIDE_NO_SESSION")
        self.assertEqual(self.state("EXIT")["barrier"], "OPEN")
        self.assertEqual(self.logs("Overrode invalid exit")[0]["details"]["action"], "Exit allowed")
        self.assertEqual(self.g.post(f"/api/gate/events/{o['event']['id']}/override", json={"reason": "x y z"}).status_code, 409)

    def test_entry_station_never_exits_and_exit_station_never_enters(self):
        self.manual("ENTRY", "NAB 1234")
        self.assertEqual(self.manual("ENTRY", "NAB 1234")["status"], "DENIED_DUPLICATE")  # not inferred as exit
        self.manual("EXIT", "NAB 1234")
        self.assertEqual(self.manual("EXIT", "NAB 1234")["status"], "DENIED_NO_SESSION")  # not inferred as entry


class ManualAndCorrectionTest(GateBase):
    def test_low_confidence_and_unreadable_need_manual_entry(self):
        self.assertEqual(self.detect("ENTRY", "NAB 1Z34", conf=52), "MANUAL_REQUIRED")
        p = self.state("ENTRY")["pending"]
        self.assertEqual((p["type"], p["ocr_plate"], p["ocr_confidence"]), ("MANUAL_PLATE", "NAB 1Z34", 52.0))
        self.assertEqual(self.detect("ENTRY", "CPL 7305"), "BUSY")
        r = self.manual("ENTRY", "NAB 1234")
        e = r["event"]
        self.assertEqual((r["status"], e["source"], e["ocr_plate"], e["ocr_confidence"]), ("ALLOWED", "MANUAL", "NAB 1Z34", 52.0))
        self.assertTrue(e["image_path"])
        self.assertIsNone(self.state("ENTRY")["pending"])
        self.assertEqual(self.detect("EXIT", None, conf=0), "MANUAL_REQUIRED")  # nothing readable at all
        self.assertEqual(self.g.post("/api/stations/EXIT/cancel").status_code, 200)
        self.assertIsNone(self.state("EXIT")["pending"])
        self.assertEqual(len(self.logs("Cancelled pending gate action")), 1)

    def test_correct_entry_ocr_after_transaction(self):
        self.assertEqual(self.detect("ENTRY", "NAB 1284"), "NEEDS_CATEGORY")  # misread: looks like a visitor
        r = self.g.post("/api/stations/ENTRY/classify", json={"category": "FourWheel"}).get_json()
        eid = r["event"]["id"]
        barrier_before = self.state("ENTRY")["last_event"]["id"]
        c = self.g.post(f"/api/gate/events/{eid}/correct", json={"plate": "NAB 1234"})
        self.assertEqual(c.status_code, 200, c.get_json())
        e = c.get_json()["event"]
        self.assertEqual((e["plate"], e["ocr_plate"], e["corrected_plate"], e["corrected_by"], e["is_visitor"], e["owner_name"]),
                         ("NAB 1234", "NAB 1284", "NAB 1234", "guard1", False, "Juan Dela Cruz"))
        self.assertTrue(e["corrected_at"])
        s = self.sessions("NAB 1234")[0]
        self.assertEqual((s["status"], s["is_visitor"], s["owner_id_number"]), ("INSIDE", False, "2021-12345"))
        self.assertEqual(self.state("ENTRY")["last_event"]["id"], barrier_before)  # no new gate transaction
        log = self.logs("Corrected OCR result")[0]
        self.assertEqual((log["details"]["original_ocr"], log["details"]["to"]), ("NAB 1284", "NAB 1234"))
        self.assertEqual(self.manual("EXIT", "NAB 1234")["status"], "ALLOWED")  # exits under the corrected plate

    def test_correct_exit_ocr_reopens_wrong_session(self):
        self.manual("ENTRY", "NAB 1234")
        self.manual("ENTRY", "NAB 1284", "Motorcycle")
        self.assertEqual(self.detect("EXIT", "NAB 1284"), "ALLOWED")  # was really NAB 1234 leaving
        eid = self.state("EXIT")["last_event"]["id"]
        r = self.g.post(f"/api/gate/events/{eid}/correct", json={"plate": "NAB 1234"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.get_json()["event"]["category"], r.get_json()["event"]["owner_name"]), ("FourWheel", "Juan Dela Cruz"))
        self.assertEqual(self.sessions("NAB 1284")[0]["status"], "INSIDE")
        self.assertEqual(self.sessions("NAB 1234")[0]["status"], "COMPLETED")

    def test_correction_rules(self):
        self.manual("ENTRY", "NAB 1234")
        manual_eid = self.state("ENTRY")["last_event"]["id"]
        self.assertEqual(self.g.post(f"/api/gate/events/{manual_eid}/correct", json={"plate": "NAB 1235"}).status_code, 409)
        self.assertEqual(self.detect("ENTRY", "NAB 1Z34"), "NEEDS_CATEGORY")
        self.g.post("/api/stations/ENTRY/classify", json={"category": "FourWheel"})
        eid = self.state("ENTRY")["last_event"]["id"]
        # correcting to a plate that is already inside would create a second INSIDE session
        self.assertEqual(self.g.post(f"/api/gate/events/{eid}/correct", json={"plate": "NAB 1234"}).status_code, 409)
        self.assertEqual(self.g.post(f"/api/gate/events/{eid}/correct", json={"plate": "NAB 1Z34"}).status_code, 400)


class StationTest(GateBase):
    def test_station_key_required(self):
        r = self.st.post("/api/stations/ENTRY/detections", data={"plate": "NAB 1234", "confidence": "99"})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.st.post("/api/stations/ENTRY/heartbeat", json={}, headers={"X-Station-Key": "wrong"}).status_code, 401)
        self.assertEqual(self.st.post("/api/stations/SIDE/heartbeat", json={}, headers=KEY).status_code, 404)
        self.assertEqual(self.g.post("/api/stations/ENTRY/heartbeat", json={}).status_code, 401)  # a guard is not a station

    def test_camera_status_and_logs(self):
        self.assertEqual(self.state("ENTRY")["camera"], "OFFLINE")
        hb = self.st.post("/api/stations/ENTRY/heartbeat", json={"camera_ok": True, "preview_url": "http://127.0.0.1:8601/stream"},
                          headers=KEY).get_json()
        self.assertEqual((hb["enabled"], hb["camera_index"], hb["ocr_threshold"]), (True, 0, 85))
        self.assertEqual(self.state("ENTRY")["camera"], "OK")
        self.st.post("/api/stations/ENTRY/heartbeat", json={"camera_ok": False, "camera_error": "Camera 0 not found"}, headers=KEY)
        st = self.state("ENTRY")
        self.assertEqual((st["camera"], st["camera_error"]), ("DISCONNECTED", "Camera 0 not found"))
        self.assertEqual(self.state("EXIT")["camera"], "OFFLINE")  # independent
        self.st.post("/api/stations/ENTRY/heartbeat", json={"camera_ok": True}, headers=KEY)
        with db.tx() as c:
            actions = [r["action"] for r in db.rows(c, "SELECT action FROM activity_logs WHERE target='ENTRY' ORDER BY id")]
            db.run(c, "UPDATE stations SET last_seen = now() - interval '1 minute' WHERE name='ENTRY'")
        self.assertEqual(actions, ["Station connected", "Camera disconnected", "Camera reconnected"])
        self.assertEqual(self.state("ENTRY")["camera"], "OFFLINE")

    def test_manual_barrier_commands(self):
        self.assertEqual(self.g.post("/api/stations/EXIT/barrier", json={"action": "open"}).status_code, 200)
        self.assertEqual((self.state("EXIT")["barrier"], self.state("ENTRY")["barrier"]), ("OPEN", "CLOSED"))
        self.assertEqual(self.g.post("/api/stations/EXIT/barrier", json={"action": "close"}).status_code, 200)
        self.assertEqual(self.state("EXIT")["barrier"], "CLOSED")
        self.assertEqual(self.g.post("/api/stations/EXIT/barrier", json={"action": "lift"}).status_code, 400)
        logs = self.logs("Manual gate command")
        self.assertEqual([(l["account_username"], l["details"]["action"]) for l in logs], [("guard1", "open"), ("guard1", "close")])

    def test_barrier_closes_after_gate_open_duration(self):
        self.manual("ENTRY", "NAB 1234")
        self.assertEqual(self.state("ENTRY")["barrier"], "OPEN")
        with db.tx() as c:
            db.run(c, "UPDATE stations SET barrier_until = now() - interval '1 second' WHERE name='ENTRY'")
        self.assertEqual(self.state("ENTRY")["barrier"], "CLOSED")

    def test_single_camera_mode(self):
        self.setting("single_camera_mode", True)
        hb = self.st.post("/api/stations/EXIT/heartbeat", json={"camera_ok": True}, headers=KEY).get_json()
        self.assertFalse(hb["enabled"])
        r = self.st.post("/api/stations/EXIT/detections", data={"plate": "NAB 1234", "confidence": "99"}, headers=KEY)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.g.post("/api/stations/EXIT/manual", json={"plate": "NAB 1234"}).status_code, 409)
        first = self.manual("ENTRY", "NAB 1234")["event"]
        second = self.manual("ENTRY", "NAB 1234")["event"]
        self.assertEqual((first["direction"], second["direction"]), ("ENTRY", "EXIT"))  # direction from parking status
        self.assertEqual(self.sessions("NAB 1234")[0]["status"], "COMPLETED")
        self.assertEqual(self.manual("ENTRY", "WRX 4821", "Motorcycle")["event"]["direction"], "ENTRY")
        self.assertEqual(self.manual("ENTRY", "WRX 4821")["event"]["direction"], "EXIT")  # visitors too

    def test_captured_images_kept_then_purged(self):
        self.detect("ENTRY", "NAB 1234")
        rel = self.state("ENTRY")["last_event"]["image_path"]
        self.assertTrue(os.path.exists(os.path.join(config.CAPTURE_DIR, rel)))
        r = self.a.get(f"/api/captures/{rel}")
        self.assertEqual((r.status_code, r.data[:3]), (200, JPEG[:3]))
        r.close()
        self.assertEqual(self.client().get(f"/api/captures/{rel}").status_code, 401)
        self.assertEqual(gate.purge_old_images(), 0)  # still within 30 days
        with db.tx() as c:
            db.run(c, "UPDATE gate_events SET created_at = now() - interval '31 days'")
        self.assertEqual(gate.purge_old_images(), 1)
        self.assertFalse(os.path.exists(os.path.join(config.CAPTURE_DIR, rel)))
        with db.tx() as c:
            e = db.row(c, "SELECT image_path, image_deleted_at, plate FROM gate_events")
        self.assertEqual((e["image_path"], e["plate"]), (None, "NAB 1234"))  # record itself is kept
        self.assertTrue(e["image_deleted_at"])


class PlateSuggestionTest(GateBase):
    """Look-alike registered plates offered to the guard in the camera prompts (phase 4 misreads)."""

    def test_near_matches_the_misreads_seen_in_testing(self):
        near = [("123 VBC", "123 YBC"), ("AO 323", "PAQ 323"), ("PAO 4323", "PAQ 323"), ("PA 0323", "PAQ 323"),
                ("KLM 6470", "KLM 470"), ("NAB 6176", "NAB 6170"), ("123 XHM", "123 XHW")]
        for guess, real in near:
            self.assertTrue(gate._near(gate.plate_key(guess), gate.plate_key(real)), (guess, real))
        for guess, real in [("NAB 1234", "CPL 7305"), ("AO 323", "PAQ 3231"), ("NAB 1234", "NAB 12")]:
            self.assertFalse(gate._near(gate.plate_key(guess), gate.plate_key(real)), (guess, real))

    def test_confident_misread_of_registered_car_offers_the_real_plate(self):
        with db.tx() as c:
            pid = db.val(c, "SELECT id FROM people WHERE id_number='2021-12345'")
            db.run(c, "INSERT INTO vehicles (plate, person_id, category) VALUES ('PAQ 323', :p, 'FourWheel')", p=pid)
        self.assertEqual(self.detect("ENTRY", "AO 323", 96), "NEEDS_CATEGORY")  # treated as a visitor
        pend = self.state("ENTRY")["pending"]
        self.assertEqual(pend["suggestions"], [{"plate": "PAQ 323", "owner_name": "Juan Dela Cruz", "inside": False}])
        r = self.manual("ENTRY", "PAQ 323")                                    # the guard picks the suggestion
        self.assertEqual(r["status"], "ALLOWED")
        self.assertIsNone(self.state("ENTRY")["pending"])
        e = r["event"]
        self.assertEqual((e["plate"], e["source"], e["is_visitor"], e["ocr_plate"]), ("PAQ 323", "MANUAL", False, "AO 323"))

    def test_unreadable_prompt_offers_registered_and_parked_plates(self):
        self.assertEqual(self.detect("ENTRY", "ZZZ 999"), "NEEDS_CATEGORY")
        self.manual("ENTRY", "ZZZ 999", "Motorcycle")                         # a visitor now parked inside
        self.assertEqual(self.detect("EXIT", "ZZZ 990", 40), "MANUAL_REQUIRED")
        self.assertEqual(self.state("EXIT")["pending"]["suggestions"],
                         [{"plate": "ZZZ 999", "owner_name": None, "inside": True}])

    def test_no_suggestions_for_exact_or_unrelated_reads(self):
        self.assertEqual(self.detect("ENTRY", "NAB 1234", 40), "MANUAL_REQUIRED")  # exact registered plate
        self.assertEqual(self.state("ENTRY")["pending"]["suggestions"], [])
        self.g.post("/api/stations/ENTRY/cancel")
        self.assertEqual(self.detect("ENTRY", "", 0), "MANUAL_REQUIRED")
        self.assertEqual(self.state("ENTRY")["pending"]["suggestions"], [])

    def test_folded_match_comes_first_and_list_is_short(self):
        with db.tx() as c:
            pid = db.val(c, "SELECT id FROM people WHERE id_number='FAC-001'")
            for plate in ("NAB 1235", "NAB 1236", "NAB 1237", "NAB I234"):
                db.run(c, "INSERT INTO vehicles (plate, person_id, category) VALUES (:pl, :p, 'FourWheel')", pl=plate, p=pid)
            got = [x["plate"] for x in gate.plate_suggestions(c, "NAB 1234")]
        self.assertEqual(len(got), gate.SUGGESTIONS)
        self.assertEqual(got[0], "NAB I234")                                  # 1 and I look alike

