import unittest

import os

import tests  # noqa: F401  (switches to the test database first)
import db
import manage
from sqlalchemy import text
from sqlalchemy.engine import make_url
from werkzeug.security import generate_password_hash

TEST_DB = make_url(os.environ["TEST_DATABASE_URL"]).database


def assert_test_database(c=None):
    """Hard stop unless the connection really is the test database. A test module that
    imported db before tests.base would otherwise hold the real database's engine."""
    if db.engine.url.database != TEST_DB:
        raise RuntimeError(f"Refusing to run tests: engine points at '{db.engine.url.database}', not '{TEST_DB}'")
    if c is not None and c.execute(text("SELECT current_database()")).scalar() != TEST_DB:
        raise RuntimeError("Refusing to run tests: connected to the wrong database")


assert_test_database()  # fail at import, before any test can touch a database


def reset_database():
    """Empty the test database and rebuild it from the migrations."""
    with db.engine.begin() as c:
        assert_test_database(c)
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    manage.migrate(url=db.engine.url.render_as_string(hide_password=False))


class DBTest(unittest.TestCase):
    def setUp(self):
        reset_database()


class AppTest(DBTest):
    """Fresh database plus a Flask app; first launch creates Admin / password."""

    def setUp(self):
        super().setUp()
        import app as appmod
        self.app = appmod.create_app()

    def client(self):
        return self.app.test_client()

    def account(self, username, password="secret123", role="guard", active=True, must_change=False):
        with db.tx() as c:
            return db.val(c, """INSERT INTO accounts (username, password_hash, role, active, must_change_password)
                                VALUES (:u, :h, :r, :a, :m) RETURNING id""",
                          u=username, h=generate_password_hash(password), r=role, a=active, m=must_change)

    def login(self, username, password="secret123", role="guard"):
        cl = self.client()
        r = cl.post("/api/login", json={"username": username, "password": password, "role": role})
        self.assertEqual(r.status_code, 200, r.get_json())
        return cl

    def admin(self):
        self.account("boss", role="admin")
        return self.login("boss", role="admin")
