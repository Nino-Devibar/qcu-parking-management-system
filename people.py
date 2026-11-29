"""People (students, faculty, staff) and their registered vehicles."""
import re

from flask import Blueprint, jsonify, request
from sqlalchemy.exc import IntegrityError

import db
from auth import admin_only, any_role, body, err, me

bp = Blueprint("people", __name__)
PERSON_ROLES = ("Student", "Faculty", "Staff")
CATEGORIES = ("Motorcycle", "FourWheel")  # None = Unclassified
CATEGORY_LABEL = {"Motorcycle": "Motorcycle", "FourWheel": "Four-wheel vehicle", None: "Unclassified"}
PLATE_RE = re.compile(r"[A-Z0-9][A-Z0-9 -]{0,19}")


def norm_plate(s):
    """'abc  1234' -> 'ABC 1234'. Returns None if it cannot be a plate or MV file number."""
    t = " ".join(str(s or "").upper().split())
    return t if PLATE_RE.fullmatch(t) and len(re.sub(r"[^A-Z0-9]", "", t)) >= 2 else None


def plate_key(plate):
    return re.sub(r"[^A-Z0-9]", "", plate)


# ---------- people ----------

def _person_fields(d, current=None):
    cur = current or {}
    idn = str(d.get("id_number", cur.get("id_number", ""))).strip()
    name = " ".join(str(d.get("name", cur.get("name", ""))).split())
    role = d.get("role", cur.get("role"))
    if not idn or len(idn) > 30:
        return None, "Enter the ID number (up to 30 characters)."
    if not name or len(name) > 100:
        return None, "Enter the full name (up to 100 characters)."
    if role not in PERSON_ROLES:
        return None, "Choose a role: Student, Faculty or Staff."
    return {"id_number": idn, "name": name, "role": role}, None


@bp.get("/api/people")
@admin_only
def list_people():
    q = f"%{request.args.get('q', '').strip().lower()}%"
    with db.tx() as c:
        return jsonify(people=db.rows(c, """
            SELECT p.id, p.id_number, p.name, p.role, count(v.id) AS vehicles
            FROM people p LEFT JOIN vehicles v ON v.person_id = p.id
            WHERE lower(p.id_number) LIKE :q OR lower(p.name) LIKE :q OR lower(p.role) LIKE :q
            GROUP BY p.id ORDER BY lower(p.name), p.id_number LIMIT 2000""", q=q))


@bp.post("/api/people")
@admin_only
def create_person():
    f, problem = _person_fields(body())
    if problem:
        return err(problem)
    try:
        with db.tx() as c:
            p = db.row(c, """INSERT INTO people (id_number, name, role) VALUES (:id_number, :name, :role)
                             RETURNING id, id_number, name, role""", **f)
            db.log(c, me(), "Registered person", f["id_number"], {"name": f["name"], "role": f["role"]})
    except IntegrityError:
        return err("This ID number is already registered.", 409)
    return jsonify(person={**p, "vehicles": 0}), 201


@bp.patch("/api/people/<int:pid>")
@admin_only
def update_person(pid):
    try:
        with db.tx() as c:
            cur = db.row(c, "SELECT id_number, name, role FROM people WHERE id=:i FOR UPDATE", i=pid)
            if not cur:
                return err("Person not found.", 404)
            f, problem = _person_fields(body(), cur)
            if problem:
                return err(problem)
            changes = {k: [cur[k], v] for k, v in f.items() if cur[k] != v}
            if changes:
                db.run(c, "UPDATE people SET id_number=:id_number, name=:name, role=:role, updated_at=now() WHERE id=:i",
                       i=pid, **f)
                db.log(c, me(), "Edited person", f["id_number"], changes)
            n = db.val(c, "SELECT count(*) FROM vehicles WHERE person_id=:i", i=pid)
    except IntegrityError:
        return err("This ID number is already registered.", 409)
    return jsonify(person={"id": pid, **f, "vehicles": n})


@bp.delete("/api/people/<int:pid>")
@admin_only
def delete_person(pid):
    try:
        with db.tx() as c:
            p = db.row(c, "SELECT id_number, name FROM people WHERE id=:i FOR UPDATE", i=pid)
            if not p:
                return err("Person not found.", 404)
            n = db.val(c, "SELECT count(*) FROM vehicles WHERE person_id=:i", i=pid)
            if n:
                return err(f"{p['name']} still has {n} registered vehicle{'s' if n > 1 else ''}. "
                           "Transfer or remove them first.", 409)
            # parking records keep their own copy of the owner's name and ID number
            db.run(c, "DELETE FROM people WHERE id=:i", i=pid)
            db.log(c, me(), "Removed person", p["id_number"], {"name": p["name"]})
    except IntegrityError:  # a vehicle was registered to this person at the same moment
        return err("This person now has a registered vehicle. Transfer or remove it first.", 409)
    return jsonify(ok=True)


# ---------- vehicles ----------

VEHICLE_SELECT = """SELECT v.id, v.plate, v.category, v.person_id, p.name AS owner_name,
                           p.id_number AS owner_id_number, p.role AS owner_role
                    FROM vehicles v JOIN people p ON p.id = v.person_id"""


def _is_id(x):
    return isinstance(x, int) and not isinstance(x, bool) and 0 < x < 2**31


def _vehicle(c, vid):
    return db.row(c, VEHICLE_SELECT + " WHERE v.id=:i", i=vid)


def _category(d, default=None):
    cat = d.get("category", default)
    cat = None if cat in ("", "Unclassified") else cat
    return cat, (None if cat is None or cat in CATEGORIES else "Choose Motorcycle, Four-wheel vehicle or Unclassified.")


@bp.get("/api/vehicles")
@any_role
def list_vehicles():
    q = request.args.get("q", "").strip().lower()
    cat = request.args.get("category", "")
    where, p = ["true"], {}
    if q:
        where.append("""(lower(v.plate) LIKE :q OR v.plate_key LIKE :qk OR lower(p.name) LIKE :q
                         OR lower(p.id_number) LIKE :q OR lower(coalesce(v.category, 'unclassified')) LIKE :q
                         OR (v.category = 'FourWheel' AND 'four-wheel vehicle' LIKE :q))""")
        p.update(q=f"%{q}%", qk=f"%{plate_key(q.upper())}%")
    if cat == "Unclassified":
        where.append("v.category IS NULL")
    elif cat in CATEGORIES:
        where.append("v.category = :cat")
        p["cat"] = cat
    with db.tx() as c:
        return jsonify(vehicles=db.rows(c, VEHICLE_SELECT + f" WHERE {' AND '.join(where)} ORDER BY v.plate LIMIT 2000", **p))


@bp.post("/api/vehicles")
@admin_only
def create_vehicle():
    d = body()
    plate = norm_plate(d.get("plate"))
    cat, problem = _category(d)
    if not plate:
        return err("Enter a valid plate number: letters, numbers, spaces and dashes only.")
    if problem:
        return err(problem)
    try:
        with db.tx() as c:
            owner = db.row(c, "SELECT id_number, name FROM people WHERE id=:i", i=d["person_id"]) if _is_id(d.get("person_id")) else None
            if not owner:
                return err("Choose the vehicle owner.")
            vid = db.val(c, "INSERT INTO vehicles (plate, person_id, category) VALUES (:p, :o, :c) RETURNING id",
                         p=plate, o=d["person_id"], c=cat)
            db.log(c, me(), "Registered vehicle", plate,
                   {"owner": owner["id_number"], "owner_name": owner["name"], "category": CATEGORY_LABEL[cat]})
            v = _vehicle(c, vid)
    except IntegrityError:
        return err("This plate number is already registered.", 409)
    return jsonify(vehicle=v), 201


@bp.patch("/api/vehicles/<int:vid>")
@admin_only
def update_vehicle(vid):
    d = body()
    if "person_id" in d:
        return err("Use Transfer to change the owner.")
    try:
        with db.tx() as c:
            cur = db.row(c, "SELECT plate, plate_key, category FROM vehicles WHERE id=:i FOR UPDATE", i=vid)
            if not cur:
                return err("Vehicle not found.", 404)
            plate = norm_plate(d.get("plate", cur["plate"]))
            cat, problem = _category(d, cur["category"])
            if not plate:
                return err("Enter a valid plate number: letters, numbers, spaces and dashes only.")
            if problem:
                return err(problem)
            if plate_key(plate) != cur["plate_key"] and db.val(
                    c, "SELECT EXISTS (SELECT 1 FROM parking_sessions WHERE plate_key=:k AND status='INSIDE')",
                    k=cur["plate_key"]):
                return err("This vehicle is inside the campus. Change the plate after it exits.", 409)
            changes = {k: [CATEGORY_LABEL[cur[k]], CATEGORY_LABEL[v]] if k == "category" else [cur[k], v]
                       for k, v in (("plate", plate), ("category", cat)) if cur[k] != v}
            if changes:
                db.run(c, "UPDATE vehicles SET plate=:p, category=:c, updated_at=now() WHERE id=:i", p=plate, c=cat, i=vid)
                db.log(c, me(), "Edited vehicle", plate, changes)
            v = _vehicle(c, vid)
    except IntegrityError:
        return err("This plate number is already registered.", 409)
    return jsonify(vehicle=v)


@bp.post("/api/vehicles/<int:vid>/transfer")
@admin_only
def transfer_vehicle(vid):
    new_id = body().get("person_id")
    with db.tx() as c:
        v = db.row(c, VEHICLE_SELECT + " WHERE v.id=:i FOR UPDATE OF v", i=vid)
        if not v:
            return err("Vehicle not found.", 404)
        new = db.row(c, "SELECT id, id_number, name FROM people WHERE id=:i FOR SHARE", i=new_id) if _is_id(new_id) else None
        if not new:
            return err("Choose the new owner.")
        if new["id"] == v["person_id"]:
            return err("This person already owns the vehicle.")
        # only the current registration changes; past parking records keep the old owner
        db.run(c, "UPDATE vehicles SET person_id=:p, updated_at=now() WHERE id=:i", p=new["id"], i=vid)
        db.log(c, me(), "Transferred vehicle ownership", v["plate"], {
            "from": {"id_number": v["owner_id_number"], "name": v["owner_name"]},
            "to": {"id_number": new["id_number"], "name": new["name"]}})
        return jsonify(vehicle=_vehicle(c, vid))


@bp.delete("/api/vehicles/<int:vid>")
@admin_only
def delete_vehicle(vid):
    with db.tx() as c:
        v = db.row(c, VEHICLE_SELECT + " WHERE v.id=:i FOR UPDATE OF v", i=vid)
        if not v:
            return err("Vehicle not found.", 404)
        # parking sessions keep their plate and owner copy (vehicle_id becomes NULL)
        db.run(c, "DELETE FROM vehicles WHERE id=:i", i=vid)
        db.log(c, me(), "Removed vehicle", v["plate"], {"owner": v["owner_id_number"], "owner_name": v["owner_name"]})
    return jsonify(ok=True)
