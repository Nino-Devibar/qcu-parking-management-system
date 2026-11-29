from tests.base import DBTest  # first: switches to the test database
from sqlalchemy.exc import IntegrityError, ProgrammingError

import db
import manage


class SchemaTest(DBTest):
    def person(self, c, idn="2024-0001"):
        return db.val(c, "INSERT INTO people (id_number, name, role) VALUES (:i, 'Juan', 'Student') RETURNING id", i=idn)

    def test_person_id_number_unique_ignoring_case(self):
        with db.tx() as c:
            self.person(c, "STAFF-001")
        with self.assertRaises(IntegrityError), db.tx() as c:
            self.person(c, "staff-001")

    def test_plate_unique_ignoring_spaces(self):
        with db.tx() as c:
            pid = self.person(c)
            db.run(c, "INSERT INTO vehicles (plate, person_id) VALUES ('ABC 1234', :p)", p=pid)
        with self.assertRaises(IntegrityError), db.tx() as c:
            db.run(c, "INSERT INTO vehicles (plate, person_id) VALUES ('ABC1234', :p)", p=pid)

    def test_person_with_vehicle_cannot_be_deleted(self):
        with db.tx() as c:
            pid = self.person(c)
            db.run(c, "INSERT INTO vehicles (plate, person_id) VALUES ('ABC 1234', :p)", p=pid)
        with self.assertRaises(IntegrityError), db.tx() as c:
            db.run(c, "DELETE FROM people WHERE id=:p", p=pid)

    def test_one_inside_session_per_plate(self):
        sql = """INSERT INTO parking_sessions (plate, is_visitor, category, status, entered_at)
                 VALUES (:p, true, 'Motorcycle', 'INSIDE', now())"""
        with db.tx() as c:
            db.run(c, sql, p="NAB 1234")
        with self.assertRaises(IntegrityError), db.tx() as c:
            db.run(c, sql, p="NAB1234")

    def test_deleting_vehicle_keeps_sessions(self):
        with db.tx() as c:
            vid = db.val(c, "INSERT INTO vehicles (plate, person_id) VALUES ('ABC 1234', :p) RETURNING id", p=self.person(c))
            sid = db.val(c, """INSERT INTO parking_sessions (plate, vehicle_id, is_visitor, category, owner_name, status,
                                 entered_at, exited_at) VALUES ('ABC 1234', :v, false, 'FourWheel', 'Juan', 'COMPLETED', now(), now())
                               RETURNING id""", v=vid)
            db.run(c, "DELETE FROM vehicles WHERE id=:v", v=vid)
            s = db.row(c, "SELECT vehicle_id, owner_name FROM parking_sessions WHERE id=:s", s=sid)
        self.assertEqual(s, {"vehicle_id": None, "owner_name": "Juan"})

    def test_activity_logs_append_only(self):
        with db.tx() as c:
            db.log(c, "admin", "Test")
        for sql in ("UPDATE activity_logs SET action='x'", "DELETE FROM activity_logs"):
            with self.assertRaises(ProgrammingError), db.tx() as c:
                db.run(c, sql)

    def test_migration_is_repeatable(self):
        manage.migrate(url=db.engine.url.render_as_string(hide_password=False))
        with db.tx() as c:
            self.assertEqual(db.val(c, "SELECT version_num FROM alembic_version"), "0001")
            self.assertEqual(db.val(c, "SELECT count(*) FROM stations"), 2)
