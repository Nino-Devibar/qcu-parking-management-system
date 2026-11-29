"""Gate decisions and gate station state.

Every decision runs in one database transaction with locks, in this order:
  station row (FOR UPDATE)  ->  single-camera lock  ->  plate lock  ->  category lock
so Entry and Exit work in parallel, while two requests for the same plate, or two
entries competing for the last space in a category, are handled one after another.
"""
import hmac
import json
import os
import uuid
from datetime import datetime
from functools import wraps

from flask import Blueprint, jsonify, request, send_from_directory
from sqlalchemy.exc import IntegrityError

import config
import db
from auth import any_role, body, err, me
from people import CATEGORIES, CATEGORY_LABEL, norm_plate, plate_key

bp = Blueprint("gate", __name__)
STATIONS = ("ENTRY", "EXIT")
OFFLINE_AFTER = 8          # seconds without a heartbeat before a station shows as offline
DEDUPE_SECONDS = 20        # the same plate at the same station within this time is one vehicle
OVERRIDE_WINDOW = 600      # a denial can be overridden for this many seconds
OVERRIDES = {"DENIED_DUPLICATE": "DUPLICATE", "DENIED_CAPACITY": "CAPACITY", "DENIED_NO_SESSION": "NO_SESSION"}
OVERRIDE_LOG = {"DUPLICATE": "Overrode duplicate entry", "CAPACITY": "Overrode capacity",
                "NO_SESSION": "Overrode invalid exit"}
# characters the plate reader mixes up (Q/O, Y/V, ...): treated as the same when suggesting plates to the guard
LOOKALIKE = str.maketrans("QD0Y1", "OOOVI")
SUGGESTIONS = 3


def _lock(c, name):
    db.run(c, "SELECT pg_advisory_xact_lock(hashtext(:k))", k=name)


def _station(c, name):
    return db.row(c, "SELECT * FROM stations WHERE name=:n FOR UPDATE", n=name)


def _enabled(settings, name):
    return not (settings["single_camera_mode"] and name == "EXIT")


# ---------- the decision ----------

def process(c, station, plate, source, account, *, category=None, override=None, reason=None,
            ocr_plate=None, ocr_confidence=None, image_path=None, direction=None):
    """Decide one vehicle at one station and record it. The caller holds the station row lock.

    Returns {"status": ...}: ALLOWED, OVERRIDE_*, DENIED_* (with "event"), or NEEDS_CATEGORY
    (nothing recorded yet; the guard must choose Motorcycle or Four-wheel vehicle)."""
    s = db.settings(c)
    if s["single_camera_mode"]:
        _lock(c, "single-camera")  # one transaction at a time in this mode
    key = plate_key(plate)
    _lock(c, "plate:" + key)
    v = db.row(c, """SELECT v.id, v.plate, v.category, p.name, p.id_number, p.role FROM vehicles v
                     JOIN people p ON p.id = v.person_id WHERE v.plate_key=:k""", k=key)
    if v:
        plate = v["plate"]  # records use the registered spelling, e.g. "NAB 1234" for "NAB1234"
    inside = db.row(c, "SELECT * FROM parking_sessions WHERE plate_key=:k AND status='INSIDE' FOR UPDATE", k=key)
    if direction is None:
        # normal mode: the station decides; single-camera mode: the parking status decides
        direction = ("EXIT" if inside else "ENTRY") if s["single_camera_mode"] else station
    ev = dict(station=station, direction=direction, plate=plate, source=source, account=account, reason=reason,
              ocr_plate=ocr_plate, ocr_confidence=ocr_confidence, image_path=image_path,
              is_visitor=v is None, category=v["category"] if v else None,
              owner_name=v["name"] if v else None, owner_id_number=v["id_number"] if v else None,
              owner_role=v["role"] if v else None)
    if direction == "ENTRY":
        return _entry(c, s, ev, v, inside, category, override)
    return _exit(c, s, ev, inside, override)


def _entry(c, s, ev, v, inside, category, override):
    if inside and override != "DUPLICATE":
        return _record(c, s, ev, "DENIED_DUPLICATE", category=ev["category"] or inside["category"])
    cat = ev["category"] or category
    if cat not in CATEGORIES:
        return {"status": "NEEDS_CATEGORY", "plate": ev["plate"], "is_visitor": ev["is_visitor"]}
    if v and v["category"] is None:
        # a guard classified an Unclassified registered vehicle at the gate
        db.run(c, "UPDATE vehicles SET category=:c, updated_at=now() WHERE id=:i", c=cat, i=v["id"])
        db.log(c, ev["account"], "Classified vehicle", ev["plate"], {"category": CATEGORY_LABEL[cat]})
    ev["category"] = cat
    _lock(c, "category:" + cat)
    cap = s["capacity_motorcycle"] if cat == "Motorcycle" else s["capacity_fourwheel"]
    used = db.val(c, """SELECT count(*) FROM parking_sessions WHERE status='INSIDE' AND category=:c
                        AND id <> :skip""", c=cat, skip=inside["id"] if inside else 0)
    full = used >= cap
    if full and override != "CAPACITY":
        return _record(c, s, ev, "DENIED_CAPACITY")
    if inside:  # duplicate override: the earlier visit ends without an exit time
        db.run(c, "UPDATE parking_sessions SET status='NO_EXIT', closed_note=:n WHERE id=:i",
               n="Closed by duplicate-entry override", i=inside["id"])
    sid = db.val(c, """INSERT INTO parking_sessions (plate, vehicle_id, is_visitor, category, owner_name,
                         owner_id_number, owner_role, status, entered_at)
                       VALUES (:plate, :vid, :is_visitor, :category, :owner_name, :owner_id_number, :owner_role,
                         'INSIDE', now()) RETURNING id""",
                    vid=v["id"] if v else None, **{k: ev[k] for k in (
                        "plate", "is_visitor", "category", "owner_name", "owner_id_number", "owner_role")})
    result = "OVERRIDE_DUPLICATE" if inside else "OVERRIDE_CAPACITY" if full else "ALLOWED"
    return _record(c, s, ev, result, session_id=sid)


def _exit(c, s, ev, inside, override):
    if inside:
        db.run(c, "UPDATE parking_sessions SET status='COMPLETED', exited_at=now() WHERE id=:i", i=inside["id"])
        ev.update({k: inside[k] for k in ("is_visitor", "category", "owner_name", "owner_id_number", "owner_role")})
        return _record(c, s, ev, "ALLOWED", session_id=inside["id"])
    return _record(c, s, ev, "OVERRIDE_NO_SESSION" if override == "NO_SESSION" else "DENIED_NO_SESSION")


def _record(c, s, ev, result, session_id=None, category=None):
    if category:
        ev["category"] = category
    e = db.row(c, """INSERT INTO gate_events (station, direction, plate, source, result, reason, session_id, is_visitor,
                       category, owner_name, owner_id_number, owner_role, ocr_plate, ocr_confidence, image_path,
                       account_username)
                     VALUES (:station, :direction, :plate, :source, :result, :reason, :sid, :is_visitor, :category,
                       :owner_name, :owner_id_number, :owner_role, :ocr_plate, :ocr_confidence, :image_path, :account)
                     RETURNING *""", result=result, sid=session_id, **ev)
    opens = not result.startswith("DENIED")
    db.run(c, """UPDATE stations SET last_event_id=:e, updated_at=now(),
                   barrier = CASE WHEN :o THEN 'OPEN' ELSE barrier END,
                   barrier_until = CASE WHEN :o THEN now() + make_interval(secs => :t) ELSE barrier_until END
                 WHERE name=:n""", e=e["id"], o=opens, t=s["gate_open_seconds"], n=ev["station"])
    if ev["source"] == "MANUAL" and ev["account"]:
        db.log(c, ev["account"], "Manual plate transaction", ev["plate"],
               {"station": ev["station"], "direction": ev["direction"], "result": result, "event": e["id"]})
    return {"status": result, "event": e}


# ---------- station processes (camera + recognition) ----------

def station_key_required(fn):
    @wraps(fn)
    def wrapper(name, *a, **kw):
        if name not in STATIONS:
            return err("Unknown station.", 404)
        key = request.headers.get("X-Station-Key", "")
        if not config.STATION_KEY or not hmac.compare_digest(key, config.STATION_KEY):
            return err("Invalid station key.", 401)
        return fn(name, *a, **kw)
    return wrapper


@bp.post("/api/stations/<name>/heartbeat")
@station_key_required
def heartbeat(name):
    d = body()
    cam_ok = bool(d.get("camera_ok"))
    with db.tx() as c:
        st = _station(c, name)
        s = db.settings(c)
        offline = st["last_seen"] is None or db.val(
            c, "SELECT now() - :t > make_interval(secs => :o)", t=st["last_seen"], o=OFFLINE_AFTER)
        db.run(c, """UPDATE stations SET camera_ok=:ok, camera_error=:e, preview_url=:p, last_seen=now(),
                     updated_at=now() WHERE name=:n""",
               ok=cam_ok, e=(str(d.get("camera_error") or "")[:200] or None),
               p=(str(d.get("preview_url") or "")[:200] or None), n=name)
        if offline:
            db.log(c, None, "Station connected", name)
        if cam_ok != st["camera_ok"] and not (offline and cam_ok):
            db.log(c, None, "Camera reconnected" if cam_ok else "Camera disconnected", name,
                   {"error": d.get("camera_error")} if not cam_ok else None)
        return jsonify(enabled=_enabled(s, name), camera_index=s["entry_camera" if name == "ENTRY" else "exit_camera"],
                       ocr_threshold=s["ocr_threshold"], busy=st["pending"] is not None)


def _save_image(data):
    """Store a captured JPEG under captures/YYYYMMDD/; returns the relative path."""
    if not data or data[:3] != b"\xff\xd8\xff":
        return None
    day = datetime.now().strftime("%Y%m%d")
    os.makedirs(os.path.join(config.CAPTURE_DIR, day), exist_ok=True)
    rel = f"{day}/{uuid.uuid4().hex}.jpg"
    with open(os.path.join(config.CAPTURE_DIR, rel), "wb") as f:
        f.write(data)
    return rel


def _drop_image(rel):
    if rel:
        try:
            os.remove(os.path.join(config.CAPTURE_DIR, rel))
        except OSError:
            pass


@bp.post("/api/stations/<name>/detections")
@station_key_required
def detection(name):
    """A station read a plate (or gave up after its retry window)."""
    f = request.form
    plate = norm_plate(f.get("plate"))
    try:
        conf = float(f.get("confidence", 0))
    except ValueError:
        conf = 0.0
    image = _save_image(request.files["image"].read() if "image" in request.files else None)
    keep_image = False
    try:
        with db.tx() as c:
            st = _station(c, name)
            s = db.settings(c)
            if not _enabled(s, name):
                return err("This station is off while Single-Camera Mode is on.", 409)
            if st["pending"]:
                return jsonify(status="BUSY")
            ocr = {"ocr_plate": plate or (str(f.get("plate") or "")[:20] or None), "ocr_confidence": round(conf, 1)}
            if not plate or conf < s["ocr_threshold"]:
                _set_pending(c, name, {"type": "MANUAL_PLATE", **ocr, "image_path": image})
                keep_image = True
                return jsonify(status="MANUAL_REQUIRED")
            if db.val(c, """SELECT EXISTS (SELECT 1 FROM gate_events WHERE station=:n AND plate_key=:k
                             AND created_at > now() - make_interval(secs => :d))""",
                      n=name, k=plate_key(plate), d=DEDUPE_SECONDS):
                return jsonify(status="IGNORED")  # repeated detection of the same vehicle
            r = process(c, name, plate, "CAMERA", None, image_path=image, **ocr)
            keep_image = True
            if r["status"] == "NEEDS_CATEGORY":
                _set_pending(c, name, {"type": "CATEGORY", "plate": plate, "source": "CAMERA",
                                       "is_visitor": r["is_visitor"], "image_path": image, **ocr})
            return jsonify(status=r["status"], event_id=r.get("event", {}).get("id"))
    finally:
        if not keep_image:
            _drop_image(image)


def _near(a, b):
    """Plate keys that differ by at most one character once look-alike characters are treated as the same.
    One character covers a misread, a dropped letter, or the monument on 2013 plates read as a digit."""
    a, b = a.translate(LOOKALIKE), b.translate(LOOKALIKE)
    if len(a) > len(b):
        a, b = b, a
    if len(b) - len(a) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    return any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def plate_suggestions(c, guess):
    """Registered plates, and plates of vehicles parked inside, that look like the camera's guess.
    Shown to the guard only; never used for a decision without the guard choosing one."""
    key = plate_key(guess or "")
    if len(key) < 4:
        return []
    rows = db.rows(c, """SELECT v.plate, v.plate_key, p.name AS owner_name, false AS inside
                         FROM vehicles v JOIN people p ON p.id = v.person_id
                         UNION ALL
                         SELECT plate, plate_key, COALESCE(owner_name, visitor_name), true
                         FROM parking_sessions WHERE status = 'INSIDE'""")
    found = {}
    for r in rows:
        k = r["plate_key"]
        if k != key and _near(key, k):
            prev = found.get(k)
            found[k] = {"plate": r["plate"], "owner_name": r["owner_name"] or (prev or {}).get("owner_name"),
                        "inside": r["inside"] or bool(prev and prev["inside"])}
    exact = key.translate(LOOKALIKE)
    order = sorted(found.items(), key=lambda kv: (kv[0].translate(LOOKALIKE) != exact, kv[1]["plate"]))
    return [v for _, v in order][:SUGGESTIONS]


def _set_pending(c, name, p):
    if p and p.get("type") in ("MANUAL_PLATE", "CATEGORY"):
        p = {**p, "suggestions": plate_suggestions(c, p.get("plate") or p.get("ocr_plate"))}
    db.run(c, "UPDATE stations SET pending=CAST(:p AS jsonb), updated_at=now() WHERE name=:n",
           p=None if p is None else json.dumps({**p, "since": datetime.now().astimezone().isoformat()}),
           n=name)


# ---------- guard actions at a station ----------

def _guard_station(name):
    if name not in STATIONS:
        return None, err("Unknown station.", 404)
    return name, None


@bp.post("/api/stations/<name>/manual")
@any_role
def manual_plate(name):
    """Guard types the plate (camera failed, unreadable plate, or manual operation)."""
    name, problem = _guard_station(name)
    if problem:
        return problem
    d = body()
    plate = norm_plate(d.get("plate"))
    category = d.get("category") or None
    if not plate:
        return err("Enter a valid plate number: letters, numbers, spaces and dashes only.")
    if category is not None and category not in CATEGORIES:
        return err("Choose Motorcycle or Four-wheel vehicle.")
    with db.tx() as c:
        st = _station(c, name)
        if not _enabled(db.settings(c), name):
            return err("This station is off while Single-Camera Mode is on.", 409)
        p = st["pending"] or {}
        r = process(c, name, plate, "MANUAL", me(), category=category, ocr_plate=p.get("ocr_plate"),
                    ocr_confidence=p.get("ocr_confidence"), image_path=p.get("image_path"))
        if r["status"] == "NEEDS_CATEGORY":
            _set_pending(c, name, {"type": "CATEGORY", "plate": plate, "source": "MANUAL", "is_visitor": r["is_visitor"],
                                   **{k: p.get(k) for k in ("ocr_plate", "ocr_confidence", "image_path")}})
        else:
            _set_pending(c, name, None)
        return jsonify(_result(r))


@bp.post("/api/stations/<name>/classify")
@any_role
def classify(name):
    """Guard chooses the category the pending vehicle needs before entry can be decided."""
    name, problem = _guard_station(name)
    if problem:
        return problem
    category = body().get("category")
    if category not in CATEGORIES:
        return err("Choose Motorcycle or Four-wheel vehicle.")
    with db.tx() as c:
        st = _station(c, name)
        p = st["pending"]
        if not p or p.get("type") != "CATEGORY":
            return err("There is no vehicle waiting for a category at this gate.", 409)
        r = process(c, name, p["plate"], p["source"], me(), category=category, ocr_plate=p.get("ocr_plate"),
                    ocr_confidence=p.get("ocr_confidence"), image_path=p.get("image_path"))
        _set_pending(c, name, None)
        return jsonify(_result(r))


@bp.post("/api/stations/<name>/cancel")
@any_role
def cancel_pending(name):
    name, problem = _guard_station(name)
    if problem:
        return problem
    with db.tx() as c:
        st = _station(c, name)
        if st["pending"]:
            _set_pending(c, name, None)
            db.log(c, me(), "Cancelled pending gate action", name,
                   {"type": st["pending"].get("type"), "plate": st["pending"].get("plate")})
    return jsonify(ok=True)


@bp.post("/api/stations/<name>/barrier")
@any_role
def barrier(name):
    """Manual Open / Close. Software state only until the gate hardware is connected."""
    name, problem = _guard_station(name)
    if problem:
        return problem
    action = body().get("action")
    if action not in ("open", "close"):
        return err("Choose open or close.")
    with db.tx() as c:
        _station(c, name)
        db.run(c, "UPDATE stations SET barrier=:b, barrier_until=NULL, updated_at=now() WHERE name=:n",
               b="OPEN" if action == "open" else "CLOSED", n=name)
        db.log(c, me(), "Manual gate command", name, {"action": action})
    return jsonify(ok=True)


def _result(r):
    return {"status": r["status"], "event": r.get("event")}


@bp.post("/api/gate/events/<int:eid>/override")
@any_role
def override(eid):
    d = body()
    reason = " ".join(str(d.get("reason", "")).split())
    category = d.get("category") or None
    if not 3 <= len(reason) <= 300:
        return err("Enter the reason for the override (3 to 300 characters).")
    if category is not None and category not in CATEGORIES:
        return err("Choose Motorcycle or Four-wheel vehicle.")
    try:
        return _override(eid, reason, category)
    except _Abort as a:  # rolls the whole override back, including the claim
        return a.response


class _Abort(Exception):
    def __init__(self, response):
        self.response = response


def _override(eid, reason, category):
    with db.tx() as c:
        e = db.row(c, "SELECT * FROM gate_events WHERE id=:i", i=eid)
        if not e:
            return err("Transaction not found.", 404)
        kind = OVERRIDES.get(e["result"])
        if not kind:
            return err("Only a denied entry or exit can be overridden.", 409)
        _station(c, e["station"])
        # claim the denial; a second click or another guard gets a clear refusal
        claimed = db.val(c, """UPDATE gate_events SET overridden=true WHERE id=:i AND NOT overridden
                               AND created_at > now() - make_interval(secs => :w) RETURNING id""", i=eid, w=OVERRIDE_WINDOW)
        if not claimed:
            return err("This denial was already handled or is too old to override.", 409)
        r = process(c, e["station"], e["plate"], e["source"], me(), category=e["category"] or category, override=kind,
                    reason=reason, ocr_plate=e["ocr_plate"], ocr_confidence=e["ocr_confidence"],
                    image_path=e["image_path"], direction=e["direction"])
        if r["status"] == "NEEDS_CATEGORY":
            raise _Abort(err("Choose Motorcycle or Four-wheel vehicle for this override.", 409, needs_category=True))
        action = {"ALLOWED": "Allowed (rule no longer applied)", "OVERRIDE_DUPLICATE": "Entry allowed",
                  "OVERRIDE_CAPACITY": "Entry allowed", "OVERRIDE_NO_SESSION": "Exit allowed"}.get(r["status"], r["status"])
        db.log(c, me(), OVERRIDE_LOG[kind], e["plate"],
               {"reason": reason, "action": action, "denied_event": eid, "event": r.get("event", {}).get("id")})
        return jsonify(_result(r))


@bp.post("/api/gate/events/<int:eid>/correct")
@any_role
def correct(eid):
    """Fix a misread plate after the transaction. No gate command is sent."""
    new = norm_plate(body().get("plate"))
    if not new:
        return err("Enter a valid plate number: letters, numbers, spaces and dashes only.")
    try:
        with db.tx() as c:
            e = db.row(c, "SELECT * FROM gate_events WHERE id=:i FOR UPDATE", i=eid)
            if not e:
                return err("Transaction not found.", 404)
            if e["source"] != "CAMERA":
                return err("Only camera-read plates can be corrected.", 409)
            if plate_key(new) == e["plate_key"]:
                return err("The corrected plate is the same as the current one.")
            for k in sorted({e["plate_key"], plate_key(new)}):  # fixed order: no deadlock
                _lock(c, "plate:" + k)
            snap = _owner_snapshot(c, new)
            session_id = e["session_id"]
            note, category = None, None
            if session_id and e["direction"] == "ENTRY":
                ses = db.row(c, "SELECT * FROM parking_sessions WHERE id=:i FOR UPDATE", i=session_id)
                db.run(c, """UPDATE parking_sessions SET plate=:p, vehicle_id=:vid, is_visitor=:is_visitor, owner_name=:owner_name,
                               owner_id_number=:owner_id_number, owner_role=:owner_role WHERE id=:i""",
                       p=new, i=ses["id"], **snap)
            elif session_id and e["direction"] == "EXIT":
                # the wrong session was closed: reopen it, and close the corrected plate's visit instead
                db.run(c, "UPDATE parking_sessions SET status='INSIDE', exited_at=NULL WHERE id=:i", i=session_id)
                right = db.row(c, "SELECT * FROM parking_sessions WHERE plate_key=:k AND status='INSIDE' FOR UPDATE",
                               k=plate_key(new))
                if right:
                    db.run(c, "UPDATE parking_sessions SET status='COMPLETED', exited_at=:t WHERE id=:i",
                           t=e["created_at"], i=right["id"])
                    snap.update({k: right[k] for k in ("is_visitor", "owner_name", "owner_id_number", "owner_role")})
                    session_id, category = right["id"], right["category"]
                else:
                    session_id, note = None, "Corrected plate had no active parking session"
            db.run(c, """UPDATE gate_events SET plate=:p, corrected_plate=:p, corrected_at=now(), corrected_by=:by,
                           session_id=:sid, is_visitor=:is_visitor, owner_name=:owner_name, owner_id_number=:owner_id_number,
                           owner_role=:owner_role, category=COALESCE(:cat, category), reason=COALESCE(:note, reason)
                         WHERE id=:i""",
                   p=new, by=me(), sid=session_id, note=note, cat=category, i=eid,
                   **{k: snap[k] for k in ("is_visitor", "owner_name", "owner_id_number", "owner_role")})
            db.log(c, me(), "Corrected OCR result", new, {"event": eid, "original_ocr": e["ocr_plate"],
                                                          "from": e["plate"], "to": new})
            return jsonify(event=db.row(c, "SELECT * FROM gate_events WHERE id=:i", i=eid))
    except IntegrityError:
        return err("That plate already has a vehicle inside, so this correction would create a duplicate.", 409)


def _owner_snapshot(c, plate):
    v = db.row(c, """SELECT v.id, p.name, p.id_number, p.role FROM vehicles v JOIN people p ON p.id=v.person_id
                     WHERE v.plate_key=:k""", k=plate_key(plate))
    return {"vid": v["id"] if v else None, "is_visitor": v is None, "owner_name": v["name"] if v else None,
            "owner_id_number": v["id_number"] if v else None, "owner_role": v["role"] if v else None}


@bp.patch("/api/sessions/<int:sid>/visitor")
@any_role
def visitor_details(sid):
    """Optional visitor details, added after the visitor has already entered."""
    d = body()
    vals = {k: (" ".join(str(d.get(k) or "").split())[:100] or None)
            for k in ("visitor_name", "visitor_purpose", "visitor_visiting")}
    with db.tx() as c:
        s = db.row(c, "SELECT plate, is_visitor FROM parking_sessions WHERE id=:i FOR UPDATE", i=sid)
        if not s:
            return err("Parking session not found.", 404)
        if not s["is_visitor"]:
            return err("Visitor details apply only to visitor vehicles.", 409)
        db.run(c, """UPDATE parking_sessions SET visitor_name=:visitor_name, visitor_purpose=:visitor_purpose,
                     visitor_visiting=:visitor_visiting WHERE id=:i""", i=sid, **vals)
        db.log(c, me(), "Added visitor details", s["plate"], {"session": sid})
    return jsonify(ok=True)


# ---------- state for the Gate Monitor ----------

@bp.get("/api/stations")
@any_role
def station_states():
    with db.tx() as c:
        s = db.settings(c)
        rows = db.rows(c, """
            SELECT st.name, st.camera_ok, st.camera_error, st.preview_url, st.pending, st.last_seen,
                   CASE WHEN st.barrier='OPEN' AND (st.barrier_until IS NULL OR st.barrier_until > now())
                        THEN 'OPEN' ELSE 'CLOSED' END AS barrier,
                   st.last_seen IS NOT NULL AND now() - st.last_seen <= make_interval(secs => :o) AS online,
                   to_jsonb(e) - 'plate_key' AS last_event
            FROM stations st LEFT JOIN gate_events e ON e.id = st.last_event_id ORDER BY st.name""", o=OFFLINE_AFTER)
        for r in rows:
            r["enabled"] = _enabled(s, r["name"])
            r["camera"] = "OK" if r["online"] and r["camera_ok"] else "DISCONNECTED" if r["online"] else "OFFLINE"
        return jsonify(stations={r["name"]: r for r in rows}, server_time=db.val(c, "SELECT now()"),
                       single_camera_mode=s["single_camera_mode"])


@bp.get("/api/captures/<path:rel>")
@any_role
def capture(rel):
    return send_from_directory(config.CAPTURE_DIR, rel, mimetype="image/jpeg", max_age=3600)


def purge_old_images():
    """Delete captured plate images older than the retention period (default 30 days)."""
    with db.tx() as c:
        days = db.settings(c)["image_retention_days"]
        # RETURNING gives the updated row, so read the old paths in a CTE first
        old = db.rows(c, """WITH old AS (SELECT id, image_path FROM gate_events
                                         WHERE image_path IS NOT NULL AND created_at < now() - make_interval(days => :d)
                                         FOR UPDATE)
                            UPDATE gate_events e SET image_path=NULL, image_deleted_at=now() FROM old
                            WHERE e.id = old.id RETURNING old.image_path""", d=days)
    for r in old:
        _drop_image(r["image_path"])
    return len(old)
