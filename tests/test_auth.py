from tests.base import AppTest  # first: switches to the test database
import db


class InitialAdminTest(AppTest):
    def test_created_on_first_launch_and_must_change_password(self):
        cl = self.login("Admin", "password", "admin")
        me = cl.get("/api/me").get_json()["me"]
        self.assertTrue(me["must_change_password"])
        r = cl.get("/api/accounts")
        self.assertEqual((r.status_code, r.get_json()["must_change_password"]), (403, True))
        self.assertEqual(cl.post("/api/password", json={"current": "password", "new": "short"}).status_code, 400)
        self.assertEqual(cl.post("/api/password", json={"current": "password", "new": "password"}).status_code, 400)
        self.assertEqual(cl.post("/api/password", json={"current": "wrong", "new": "newpass123"}).status_code, 400)
        self.assertEqual(cl.post("/api/password", json={"current": "password", "new": "newpass123"}).status_code, 200)
        self.assertEqual(cl.get("/api/accounts").status_code, 200)  # same session keeps working
        self.assertEqual(self.client().post("/api/login", json={"username": "admin", "password": "password",
                                                                 "role": "admin"}).status_code, 401)
        self.login("admin", "newpass123", "admin")  # username is case-insensitive

    def test_not_recreated_after_delete(self):
        self.account("boss", role="admin")
        cl = self.login("boss", role="admin")
        with db.tx() as c:
            aid = db.val(c, "SELECT id FROM accounts WHERE username='Admin'")
        self.assertEqual(cl.delete(f"/api/accounts/{aid}").status_code, 200)
        import app as appmod
        appmod.create_app()  # restart
        with db.tx() as c:
            self.assertFalse(db.val(c, "SELECT EXISTS (SELECT 1 FROM accounts WHERE username='Admin')"))

    def test_not_created_when_admin_exists(self):
        from tests.base import reset_database
        reset_database()
        self.account("existing", role="admin")
        import app as appmod
        appmod.create_app()
        with db.tx() as c:
            self.assertEqual(db.val(c, "SELECT count(*) FROM accounts"), 1)


class LoginTest(AppTest):
    def test_invalid_logins(self):
        self.account("gd1")
        self.account("off", active=False)
        bad = [("gd1", "wrong", "guard"), ("gd1", "secret123", "admin"), ("gd1", "secret123", None),
               ("nobody", "secret123", "guard"), ("off", "secret123", "guard"), ("", "", "guard")]
        for u, p, r in bad:
            res = self.client().post("/api/login", json={"username": u, "password": p, "role": r})
            self.assertEqual(res.status_code, 401, (u, p, r))
            self.assertEqual(res.get_json()["error"], "Incorrect username or password for this role.")
        self.assertEqual(self.client().get("/api/me").status_code, 401)

    def test_logout_clears_session(self):
        self.account("gd1")
        cl = self.login("gd1")
        self.assertEqual(cl.post("/api/logout").status_code, 200)
        self.assertEqual(cl.get("/api/me").status_code, 401)

    def test_role_cannot_be_raised_by_browser(self):
        aid = self.account("gd1")
        cl = self.login("gd1")
        self.assertEqual(cl.get("/api/accounts").status_code, 403)
        self.assertEqual(cl.patch(f"/api/accounts/{aid}", json={"role": "admin"}).status_code, 403)
        with cl.session_transaction() as s:
            s["role"] = "admin"  # extra session keys are ignored; the role comes from the database
        self.assertEqual(cl.get("/api/accounts").status_code, 403)


class AccountManagementTest(AppTest):
    def test_guard_denied_every_account_endpoint(self):
        aid = self.account("gd1")
        cl = self.login("gd1")
        for m, url, j in [("get", "/api/accounts", None), ("post", "/api/accounts", {}),
                          ("patch", f"/api/accounts/{aid}", {}), ("post", f"/api/accounts/{aid}/password", {}),
                          ("delete", f"/api/accounts/{aid}", None)]:
            self.assertEqual(getattr(cl, m)(url, json=j).status_code, 403, url)

    def test_create_multiple_admins_and_guards(self):
        cl = self.admin()
        for u, role in [("admin2", "admin"), ("guard1", "guard"), ("guard2", "guard")]:
            r = cl.post("/api/accounts", json={"username": u, "full_name": u.title(), "password": "start1234", "role": role})
            self.assertEqual(r.status_code, 201, r.get_json())
            self.assertTrue(r.get_json()["account"]["must_change_password"])
            self.assertNotIn("password_hash", r.get_json()["account"])
        self.assertEqual(cl.post("/api/accounts", json={"username": "GUARD1", "password": "start1234",
                                                         "role": "guard"}).status_code, 409)
        for bad in [{"username": "x", "password": "start1234", "role": "guard"},
                    {"username": "okname", "password": "short", "role": "guard"},
                    {"username": "okname", "password": "start1234", "role": "root"}]:
            self.assertEqual(cl.post("/api/accounts", json=bad).status_code, 400, bad)
        accounts = cl.get("/api/accounts").get_json()["accounts"]
        self.assertTrue(all("password_hash" not in a for a in accounts))
        g2 = self.login("admin2", "start1234", "admin")
        self.assertEqual(g2.get("/api/accounts").status_code, 403)  # must change first
        self.assertEqual(g2.post("/api/password", json={"current": "start1234", "new": "mine12345"}).status_code, 200)
        self.assertEqual(g2.get("/api/accounts").status_code, 200)  # second admin has full access
        with db.tx() as c:
            self.assertEqual(db.val(c, "SELECT count(*) FROM activity_logs WHERE action='Created account'"), 3)

    def test_edit_deactivate_reactivate(self):
        cl = self.admin()
        aid = self.account("gd1")
        g = self.login("gd1")
        r = cl.patch(f"/api/accounts/{aid}", json={"full_name": "Gate Guard", "username": "gate.guard"})
        self.assertEqual(r.get_json()["account"]["username"], "gate.guard")
        self.assertEqual(cl.patch(f"/api/accounts/{aid}", json={"active": False}).status_code, 200)
        self.assertEqual(g.get("/api/me").status_code, 401)  # existing session ends at once
        self.assertEqual(self.client().post("/api/login", json={"username": "gate.guard", "password": "secret123",
                                                                 "role": "guard"}).status_code, 401)
        self.assertEqual(cl.patch(f"/api/accounts/{aid}", json={"active": True}).status_code, 200)
        self.login("gate.guard")
        with db.tx() as c:
            actions = [r["action"] for r in db.rows(c, "SELECT action FROM activity_logs ORDER BY id")]
        self.assertEqual(actions[-3:], ["Edited account", "Deactivated account", "Reactivated account"])

    def test_reset_password_ends_sessions_and_forces_change(self):
        cl = self.admin()
        aid = self.account("gd1")
        g = self.login("gd1")
        self.assertEqual(cl.post(f"/api/accounts/{aid}/password", json={"password": "short"}).status_code, 400)
        self.assertEqual(cl.post(f"/api/accounts/{aid}/password", json={"password": "reset1234"}).status_code, 200)
        self.assertEqual(g.get("/api/me").status_code, 401)
        g = self.login("gd1", "reset1234")
        self.assertTrue(g.get("/api/me").get_json()["me"]["must_change_password"])

    def test_self_protection(self):
        cl = self.admin()
        me = cl.get("/api/me").get_json()["me"]["id"]
        self.assertEqual(cl.patch(f"/api/accounts/{me}", json={"role": "guard"}).status_code, 400)
        self.assertEqual(cl.patch(f"/api/accounts/{me}", json={"active": False}).status_code, 400)
        self.assertEqual(cl.delete(f"/api/accounts/{me}").status_code, 400)
        self.assertEqual(cl.post(f"/api/accounts/{me}/password", json={"password": "xxxxxxxx1"}).status_code, 400)

    def test_last_active_admin_protected(self):
        cl = self.admin()
        with db.tx() as c:
            initial = db.val(c, "SELECT id FROM accounts WHERE username='Admin'")
            boss = db.val(c, "SELECT id FROM accounts WHERE username='boss'")
        self.assertEqual(cl.patch(f"/api/accounts/{initial}", json={"active": False}).status_code, 200)
        # boss is now the only active admin; a second admin acting on boss must be refused
        a2 = self.account("adm2", role="admin")
        other = self.login("adm2", role="admin")
        self.assertEqual(cl.patch(f"/api/accounts/{a2}", json={"active": False}).status_code, 200)
        self.assertEqual(other.get("/api/me").status_code, 401)
        with db.tx() as c:
            self.assertEqual(db.val(c, "SELECT count(*) FROM accounts WHERE role='admin' AND active"), 1)
        self.assertEqual(cl.patch(f"/api/accounts/{boss}", json={"active": False}).status_code, 400)

    def test_delete_account_keeps_history(self):
        cl = self.admin()
        aid = self.account("gd1")
        with db.tx() as c:
            db.log(c, "gd1", "Manual gate command", "ENTRY")
        self.assertEqual(cl.delete(f"/api/accounts/{aid}").status_code, 200)
        self.assertEqual(cl.delete(f"/api/accounts/{aid}").status_code, 404)
        with db.tx() as c:
            self.assertEqual(db.val(c, "SELECT count(*) FROM activity_logs WHERE account_username='gd1'"), 1)
