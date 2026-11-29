"""Login, roles, own password, and account management (admin only)."""
import re
from functools import wraps

from flask import Blueprint, g, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

import db

bp = Blueprint("auth", __name__)
ROLES = ("admin", "guard")
USERNAME_RE = re.compile(r"[A-Za-z0-9._-]{3,32}")
MIN_PASSWORD = 8
INITIAL_ADMIN = ("Admin", "password")


def err(msg, code=400, **extra):
    return jsonify(error=msg, **extra), code


def body():
    return request.get_json(silent=True) or {}


def _pw_tag(pw_hash):
    # stored in the session: a password change or reset ends the account's other sessions
    return pw_hash[-16:]


def require(*roles, allow_must_change=False):
    """Role and active status are read from the database on every request, never
    from the browser, so deactivation or a role change applies immediately."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            aid = session.get("aid")
            acc = None
            if aid:
                with db.tx() as c:
                    acc = db.row(c, """SELECT id, username, full_name, role, must_change_password, password_hash
                                       FROM accounts WHERE id=:i AND active""", i=aid)
            if not acc or session.get("pw") != _pw_tag(acc.pop("password_hash")):
                session.clear()
                return err("Not logged in", 401)
            if acc["role"] not in roles:
                return err("You do not have permission to do this.", 403)
            if acc["must_change_password"] and not allow_must_change:
                return err("Change your password before continuing.", 403, must_change_password=True)
            g.account = acc
            return fn(*a, **kw)
        return wrapper
    return deco


any_role = require("admin", "guard")
admin_only = require("admin")


def me():
    return g.account["username"]


def ensure_initial_admin():
    """First launch only: create Admin / password (must be changed at first login).
    A settings flag makes sure it is never recreated after being changed or deleted."""
    with db.tx() as c:
        db.run(c, "SELECT pg_advisory_xact_lock(hashtext('initial_admin'))")
        if db.val(c, "SELECT EXISTS (SELECT 1 FROM settings WHERE key='initial_admin_created')"):
            return
        if not db.val(c, "SELECT EXISTS (SELECT 1 FROM accounts WHERE role='admin')"):
            db.run(c, """INSERT INTO accounts (username, full_name, password_hash, role, must_change_password)
                         VALUES (:u, 'Administrator', :h, 'admin', true)""",
                   u=INITIAL_ADMIN[0], h=generate_password_hash(INITIAL_ADMIN[1]))
            db.log(c, None, "Created initial admin account", INITIAL_ADMIN[0])
        db.run(c, "INSERT INTO settings (key, value) VALUES ('initial_admin_created', 'true')")


# ---------- session ----------

@bp.post("/api/login")
def login():
    d = body()
    with db.tx() as c:
        acc = db.row(c, "SELECT * FROM accounts WHERE lower(username)=lower(:u)", u=str(d.get("username", "")).strip())
    # one message for every failure, so it does not reveal which part was wrong
    if (not acc or not check_password_hash(acc["password_hash"], str(d.get("password", "")))
            or acc["role"] != d.get("role") or not acc["active"]):
        return err("Incorrect username or password for this role.", 401)
    session.clear()
    session.permanent = False
    session["aid"], session["pw"] = acc["id"], _pw_tag(acc["password_hash"])
    return jsonify(ok=True, role=acc["role"], must_change_password=acc["must_change_password"])


@bp.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@bp.get("/api/me")
@require("admin", "guard", allow_must_change=True)
def get_me():
    return jsonify(me=g.account)


@bp.post("/api/password")
@require("admin", "guard", allow_must_change=True)
def change_own_password():
    d = body()
    current, new = str(d.get("current", "")), str(d.get("new", ""))
    with db.tx() as c:
        acc = db.row(c, "SELECT password_hash FROM accounts WHERE id=:i FOR UPDATE", i=g.account["id"])
        if not check_password_hash(acc["password_hash"], current):
            return err("Your current password is incorrect.")
        if len(new) < MIN_PASSWORD:
            return err(f"Use at least {MIN_PASSWORD} characters for the new password.")
        if new == current:
            return err("Choose a new password that is different from the current one.")
        h = generate_password_hash(new)
        db.run(c, "UPDATE accounts SET password_hash=:h, must_change_password=false, updated_at=now() WHERE id=:i",
               h=h, i=g.account["id"])
        db.log(c, me(), "Changed own password", me())
    session["pw"] = _pw_tag(h)
    return jsonify(ok=True)


# ---------- account management (admin) ----------

ACCOUNT_COLS = "id, username, full_name, role, active, must_change_password, created_at, updated_at"


def _other_active_admins(c, account_id):
    # FOR UPDATE: two admins changing each other at once cannot leave zero active admins
    ids = [r["id"] for r in db.rows(c, "SELECT id FROM accounts WHERE role='admin' AND active FOR UPDATE")]
    return len([i for i in ids if i != account_id])


@bp.get("/api/accounts")
@admin_only
def list_accounts():
    with db.tx() as c:
        return jsonify(accounts=db.rows(c, f"SELECT {ACCOUNT_COLS} FROM accounts ORDER BY role, lower(username)"))


@bp.post("/api/accounts")
@admin_only
def create_account():
    d = body()
    username = str(d.get("username", "")).strip()
    full_name = str(d.get("full_name", "")).strip()[:100]
    password, role = str(d.get("password", "")), d.get("role")
    if not USERNAME_RE.fullmatch(username):
        return err("Username must be 3-32 letters, numbers, dots, dashes or underscores.")
    if role not in ROLES:
        return err("Choose a role: Admin or Guard.")
    if len(password) < MIN_PASSWORD:
        return err(f"Use at least {MIN_PASSWORD} characters for the password.")
    with db.tx() as c:
        if db.val(c, "SELECT EXISTS (SELECT 1 FROM accounts WHERE lower(username)=lower(:u))", u=username):
            return err("This username is already taken.", 409)
        # the admin knows this password, so the new user must replace it at first login
        acc = db.row(c, f"""INSERT INTO accounts (username, full_name, password_hash, role, must_change_password)
                            VALUES (:u, :n, :h, :r, true) RETURNING {ACCOUNT_COLS}""",
                     u=username, n=full_name, h=generate_password_hash(password), r=role)
        db.log(c, me(), "Created account", username, {"role": role})
    return jsonify(account=acc), 201


@bp.patch("/api/accounts/<int:aid>")
@admin_only
def update_account(aid):
    d = body()
    with db.tx() as c:
        acc = db.row(c, "SELECT * FROM accounts WHERE id=:i FOR UPDATE", i=aid)
        if not acc:
            return err("Account not found.", 404)
        new = {
            "username": str(d.get("username", acc["username"])).strip(),
            "full_name": str(d.get("full_name", acc["full_name"])).strip()[:100],
            "role": d.get("role", acc["role"]),
            "active": d.get("active", acc["active"]),
        }
        if not USERNAME_RE.fullmatch(new["username"]):
            return err("Username must be 3-32 letters, numbers, dots, dashes or underscores.")
        if new["role"] not in ROLES or not isinstance(new["active"], bool):
            return err("Invalid role or status.")
        loses_admin = acc["role"] == "admin" and acc["active"] and (new["role"] != "admin" or not new["active"])
        if loses_admin and aid == g.account["id"]:
            return err("You cannot deactivate or demote your own account.")
        if loses_admin and not _other_active_admins(c, aid):
            return err("At least one active admin account must remain.")
        if new["username"].lower() != acc["username"].lower() and db.val(
                c, "SELECT EXISTS (SELECT 1 FROM accounts WHERE lower(username)=lower(:u))", u=new["username"]):
            return err("This username is already taken.", 409)
        changes = {k: [acc[k], v] for k, v in new.items() if acc[k] != v}
        if not changes:
            return jsonify(account=db.row(c, f"SELECT {ACCOUNT_COLS} FROM accounts WHERE id=:i", i=aid))
        updated = db.row(c, f"""UPDATE accounts SET username=:username, full_name=:full_name, role=:role,
                                active=:active, updated_at=now() WHERE id=:i RETURNING {ACCOUNT_COLS}""", i=aid, **new)
        if "active" in changes:
            db.log(c, me(), "Reactivated account" if new["active"] else "Deactivated account", new["username"])
        rest = {k: v for k, v in changes.items() if k != "active"}
        if rest:
            db.log(c, me(), "Edited account", new["username"], rest)
    return jsonify(account=updated)


@bp.post("/api/accounts/<int:aid>/password")
@admin_only
def reset_password(aid):
    password = str(body().get("password", ""))
    if aid == g.account["id"]:
        return err("Use Change password to change your own password.")
    if len(password) < MIN_PASSWORD:
        return err(f"Use at least {MIN_PASSWORD} characters for the password.")
    with db.tx() as c:
        name = db.val(c, """UPDATE accounts SET password_hash=:h, must_change_password=true, updated_at=now()
                            WHERE id=:i RETURNING username""", h=generate_password_hash(password), i=aid)
        if not name:
            return err("Account not found.", 404)
        db.log(c, me(), "Reset password", name)
    return jsonify(ok=True)


@bp.delete("/api/accounts/<int:aid>")
@admin_only
def delete_account(aid):
    if aid == g.account["id"]:
        return err("You cannot delete your own account.")
    with db.tx() as c:
        acc = db.row(c, "SELECT * FROM accounts WHERE id=:i FOR UPDATE", i=aid)
        if not acc:
            return err("Account not found.", 404)
        if acc["role"] == "admin" and acc["active"] and not _other_active_admins(c, aid):
            return err("At least one active admin account must remain.")
        # history keeps the username as text, so deleting the account loses no records
        db.run(c, "DELETE FROM accounts WHERE id=:i", i=aid)
        db.log(c, me(), "Deleted account", acc["username"], {"role": acc["role"]})
    return jsonify(ok=True)
