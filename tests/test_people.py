from tests.base import AppTest  # first: switches to the test database
import db
from people import norm_plate


class PlateTest(AppTest):
    def test_norm_plate(self):
        self.assertEqual(norm_plate(" abc  1234 "), "ABC 1234")
        self.assertEqual(norm_plate("123 abc"), "123 ABC")
        self.assertEqual(norm_plate("1301-00000123456"), "1301-00000123456")  # MV file number
        for bad in ("", "  ", "A", "AB$1234", "-ABC", "A" * 21, None):
            self.assertIsNone(norm_plate(bad), bad)


class PeopleTest(AppTest):
    def setUp(self):
        super().setUp()
        self.a = self.admin()

    def person(self, idn="2021-12345", name="Juan Dela Cruz", role="Student"):
        r = self.a.post("/api/people", json={"id_number": idn, "name": name, "role": role})
        self.assertEqual(r.status_code, 201, r.get_json())
        return r.get_json()["person"]

    def test_create_search_edit(self):
        p = self.person()
        self.person("FAC-001", "Maria Santos", "Faculty")
        self.assertEqual(self.a.post("/api/people", json={"id_number": "fac-001", "name": "X", "role": "Staff"}).status_code, 409)
        for bad in ({"id_number": "", "name": "A", "role": "Student"}, {"id_number": "1", "name": " ", "role": "Student"},
                    {"id_number": "1", "name": "A", "role": "Visitor"}):
            self.assertEqual(self.a.post("/api/people", json=bad).status_code, 400, bad)
        for q, n in (("maria", 1), ("2021", 1), ("faculty", 1), ("", 2), ("zzz", 0)):
            self.assertEqual(len(self.a.get(f"/api/people?q={q}").get_json()["people"]), n, q)
        r = self.a.patch(f"/api/people/{p['id']}", json={"name": "Juan D. Cruz", "role": "Staff"})
        self.assertEqual((r.get_json()["person"]["name"], r.get_json()["person"]["role"]), ("Juan D. Cruz", "Staff"))
        self.assertEqual(self.a.patch(f"/api/people/{p['id']}", json={"id_number": "FAC-001"}).status_code, 409)
        with db.tx() as c:
            log = db.row(c, "SELECT * FROM activity_logs WHERE action='Edited person'")
        self.assertEqual(log["details"]["name"], ["Juan Dela Cruz", "Juan D. Cruz"])

    def test_person_with_vehicles_cannot_be_deleted(self):
        p = self.person()
        v = self.a.post("/api/vehicles", json={"plate": "NAB 1234", "person_id": p["id"]}).get_json()["vehicle"]
        r = self.a.delete(f"/api/people/{p['id']}")
        self.assertEqual(r.status_code, 409)
        self.assertIn("1 registered vehicle", r.get_json()["error"])
        self.assertEqual(self.a.get("/api/people").get_json()["people"][0]["vehicles"], 1)
        self.assertEqual(self.a.delete(f"/api/vehicles/{v['id']}").status_code, 200)
        self.assertEqual(self.a.delete(f"/api/people/{p['id']}").status_code, 200)
        self.assertEqual(self.a.delete(f"/api/people/{p['id']}").status_code, 404)

    def test_guard_cannot_manage_people(self):
        p = self.person()
        self.account("guard1")
        g = self.login("guard1")
        for m, url, j in (("get", "/api/people", None), ("post", "/api/people", {}),
                          ("patch", f"/api/people/{p['id']}", {}), ("delete", f"/api/people/{p['id']}", None)):
            self.assertEqual(getattr(g, m)(url, json=j).status_code, 403, (m, url))


class VehicleTest(AppTest):
    def setUp(self):
        super().setUp()
        self.a = self.admin()
        mk = lambda i, n, r: self.a.post("/api/people", json={"id_number": i, "name": n, "role": r}).get_json()["person"]  # noqa: E731
        self.juan = mk("2021-12345", "Juan Dela Cruz", "Student")
        self.maria = mk("FAC-001", "Maria Santos", "Faculty")

    def vehicle(self, plate, owner, category=None):
        r = self.a.post("/api/vehicles", json={"plate": plate, "person_id": owner["id"], "category": category})
        self.assertEqual(r.status_code, 201, r.get_json())
        return r.get_json()["vehicle"]

    def test_register_one_owner_many_vehicles(self):
        v1 = self.vehicle("nab 1234", self.juan, "FourWheel")
        self.vehicle("123 ABC", self.juan, "Motorcycle")
        v3 = self.vehicle("XYZ 789", self.maria)
        self.assertEqual((v1["plate"], v1["owner_name"], v1["owner_role"]), ("NAB 1234", "Juan Dela Cruz", "Student"))
        self.assertIsNone(v3["category"])  # Unclassified
        people = {p["id_number"]: p["vehicles"] for p in self.a.get("/api/people").get_json()["people"]}
        self.assertEqual(people, {"2021-12345": 2, "FAC-001": 1})
        for bad in ({"plate": "NAB1234", "person_id": self.maria["id"]},):  # same plate without the space
            self.assertEqual(self.a.post("/api/vehicles", json=bad).status_code, 409)
        for bad in ({"plate": "A$B", "person_id": self.juan["id"]}, {"plate": "QQQ 111", "person_id": 999},
                    {"plate": "QQQ 111", "person_id": "1"}, {"plate": "QQQ 111", "person_id": self.juan["id"], "category": "Truck"}):
            self.assertEqual(self.a.post("/api/vehicles", json=bad).status_code, 400, bad)

    def test_search_and_filter(self):
        self.vehicle("NAB 1234", self.juan, "FourWheel")
        self.vehicle("123 ABC", self.juan, "Motorcycle")
        self.vehicle("XYZ 789", self.maria)
        get = lambda qs: sorted(v["plate"] for v in self.a.get("/api/vehicles?" + qs).get_json()["vehicles"])  # noqa: E731
        self.assertEqual(get("q=nab1234"), ["NAB 1234"])
        self.assertEqual(get("q=maria"), ["XYZ 789"])
        self.assertEqual(get("q=2021-12345"), ["123 ABC", "NAB 1234"])
        self.assertEqual(get("q=four-wheel"), ["NAB 1234"])
        self.assertEqual(get("category=Motorcycle"), ["123 ABC"])
        self.assertEqual(get("category=Unclassified"), ["XYZ 789"])

    def test_edit_and_transfer_keep_history(self):
        v = self.vehicle("NAB 1234", self.juan)
        with db.tx() as c:  # a past visit recorded under Juan
            db.run(c, """INSERT INTO parking_sessions (plate, vehicle_id, is_visitor, category, owner_name, owner_id_number,
                           owner_role, status, entered_at, exited_at)
                         VALUES ('NAB 1234', :v, false, 'FourWheel', 'Juan Dela Cruz', '2021-12345', 'Student', 'COMPLETED', now(), now())""",
                   v=v["id"])
        r = self.a.patch(f"/api/vehicles/{v['id']}", json={"category": "FourWheel"})
        self.assertEqual(r.get_json()["vehicle"]["category"], "FourWheel")
        self.assertEqual(self.a.patch(f"/api/vehicles/{v['id']}", json={"person_id": self.maria["id"]}).status_code, 400)
        self.assertEqual(self.a.post(f"/api/vehicles/{v['id']}/transfer", json={"person_id": self.juan["id"]}).status_code, 400)
        r = self.a.post(f"/api/vehicles/{v['id']}/transfer", json={"person_id": self.maria["id"]})
        self.assertEqual(r.get_json()["vehicle"]["owner_name"], "Maria Santos")
        with db.tx() as c:
            log = db.row(c, "SELECT * FROM activity_logs WHERE action='Transferred vehicle ownership'")
            hist = db.row(c, "SELECT owner_name, owner_id_number FROM parking_sessions")
        self.assertEqual((log["details"]["from"]["name"], log["details"]["to"]["name"]), ("Juan Dela Cruz", "Maria Santos"))
        self.assertEqual(hist, {"owner_name": "Juan Dela Cruz", "owner_id_number": "2021-12345"})
        self.assertEqual(self.a.delete(f"/api/vehicles/{v['id']}").status_code, 200)
        with db.tx() as c:
            self.assertEqual(db.val(c, "SELECT count(*) FROM parking_sessions WHERE owner_name='Juan Dela Cruz'"), 1)

    def test_plate_change_blocked_while_inside(self):
        v = self.vehicle("NAB 1234", self.juan, "FourWheel")
        with db.tx() as c:
            db.run(c, """INSERT INTO parking_sessions (plate, vehicle_id, is_visitor, category, status, entered_at)
                         VALUES ('NAB 1234', :v, false, 'FourWheel', 'INSIDE', now())""", v=v["id"])
        self.assertEqual(self.a.patch(f"/api/vehicles/{v['id']}", json={"plate": "NAB 9999"}).status_code, 409)
        self.assertEqual(self.a.patch(f"/api/vehicles/{v['id']}", json={"plate": "nab1234"}).status_code, 200)  # same plate

    def test_guard_can_view_but_not_change_vehicles(self):
        v = self.vehicle("NAB 1234", self.juan)
        self.account("guard1")
        g = self.login("guard1")
        self.assertEqual(len(g.get("/api/vehicles").get_json()["vehicles"]), 1)
        for m, url, j in (("post", "/api/vehicles", {"plate": "AAA 111", "person_id": self.juan["id"]}),
                          ("patch", f"/api/vehicles/{v['id']}", {"category": "Motorcycle"}),
                          ("post", f"/api/vehicles/{v['id']}/transfer", {"person_id": self.maria["id"]}),
                          ("delete", f"/api/vehicles/{v['id']}", None)):
            self.assertEqual(getattr(g, m)(url, json=j).status_code, 403, (m, url))
        self.assertIsNone(self.a.get("/api/vehicles").get_json()["vehicles"][0]["category"])
