"""Settings, Activity Logs, captured plate images, and database backups."""
import json
import os
import re
import subprocess
from datetime import date, datetime

from flask import Blueprint, jsonify, request, send_from_directory
from sqlalchemy.engine import make_url

import config
import db
from auth import admin_only, any_role, body, err, me

bp = Blueprint("admin", __name__)
PAGE_SIZE = 50
SETTING_LABELS = {
    "entry_camera": "Entry camera", "exit_camera": "Exit camera", "single_camera_mode": "Single-Camera Mode",
    "capacity_motorcycle": "Motorcycle capacity", "capacity_fourwheel": "Four-wheel capacity",
    "gate_open_seconds": "Gate open duration", "image_retention_days": "Plate image retention",
    "ocr_threshold": "Minimum OCR confidence",
}


def _page():
    try:
        return max(1, int(request.args.get("page", 1)))
    except ValueError:
        return 1


# ---------- settings ----------

@bp.get("/api/settings")
@any_role
def get_settings():
    with db.tx() as c:
        return jsonify(settings={k: v for k, v in db.settings(c).items() if k in db.DEFAULT_SETTINGS})


@bp.put("/api/settings")
@admin_only
def put_settings():
    d = body()
    clean = {}
    for k, v in d.items():
        if k not in db.DEFAULT_SETTINGS:
            return err(f"Unknown setting: {k}")
        if k == "single_camera_mode":
            if not isinstance(v, bool):
                return err("Single-Camera Mode must be on or off.")
        else:
            lo, hi = db.SETTING_RANGES[k]
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                return err(f"{SETTING_LABELS[k]} must be a whole number from {lo} to {hi}.")
        clean[k] = v
    with db.tx() as c:
        cur = db.settings(c)
        changes = {k: [cur[k], v] for k, v in clean.items() if cur[k] != v}
        for k, v in clean.items():
            db.run(c, """INSERT INTO settings (key, value) VALUES (:k, CAST(:v AS jsonb))
                         ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()""", k=k, v=json.dumps(v))
        if changes:
            db.log(c, me(), "Changed settings", ", ".join(SETTING_LABELS[k] for k in changes), changes)
        return jsonify(settings={k: v for k, v in db.settings(c).items() if k in db.DEFAULT_SETTINGS})


# ---------- activity logs (admin, read only; the table itself is append-only) ----------

@bp.get("/api/logs")
@admin_only
def logs():
    a = request.args
    where, p = ["true"], {}
    for key, col in (("account", "account_username"), ("action", "action"), ("target", "target")):
        v = a.get(key, "").strip().lower()
        if v:
            where.append(f"lower(coalesce({col}, 'system')) LIKE :{key}")
            p[key] = f"%{v}%"
    q = a.get("q", "").strip().lower()
    if q:
        where.append("(lower(coalesce(account_username, 'system')) LIKE :q OR lower(action) LIKE :q OR lower(target) LIKE :q)")
        p["q"] = f"%{q}%"
    for key, op in (("from", ">="), ("to", "<")):
        v = a.get(key, "")
        if v:
            try:
                p[key + "_d"] = date.fromisoformat(v).isoformat()
            except ValueError:
                return err(f"Invalid {key} date.")
            where.append(f"created_at {op} CAST(:{key}_d AS date)" + (" + 1" if key == "to" else ""))
    page = _page()
    sql = f"FROM activity_logs WHERE {' AND '.join(where)}"
    with db.tx() as c:
        total = db.val(c, f"SELECT count(*) {sql}", **p)
        rows = db.rows(c, f"""SELECT id, coalesce(account_username, 'System') AS account, action, target, details, created_at
                              {sql} ORDER BY created_at DESC, id DESC LIMIT {PAGE_SIZE} OFFSET {(page - 1) * PAGE_SIZE}""", **p)
    return jsonify(rows=rows, total=total, page=page, page_size=PAGE_SIZE)


# ---------- captured plate images (admin review) ----------

@bp.get("/api/images")
@admin_only
def images():
    q = request.args.get("q", "").strip().upper()
    corrected = request.args.get("corrected") == "1"
    where = ["e.image_path IS NOT NULL"]
    p = {}
    if q:
        where.append("(e.plate_key LIKE :q OR coalesce(e.ocr_plate, '') LIKE :q)")
        p["q"] = f"%{re.sub(r'[^A-Z0-9]', '', q)}%"
    if corrected:
        where.append("e.corrected_at IS NOT NULL")
    page = _page()
    sql = f"FROM gate_events e WHERE {' AND '.join(where)}"
    with db.tx() as c:
        total = db.val(c, f"SELECT count(*) {sql}", **p)
        rows = db.rows(c, f"""SELECT e.id, e.station, e.direction, e.plate, e.ocr_plate, e.ocr_confidence, e.corrected_plate,
                                     e.corrected_by, e.corrected_at, e.result, e.source, e.image_path, e.created_at,
                                     e.created_at + make_interval(days => :days) AS delete_after
                              {sql} ORDER BY e.created_at DESC LIMIT {PAGE_SIZE} OFFSET {(page - 1) * PAGE_SIZE}""",
                       days=db.settings(c)["image_retention_days"], **p)
    return jsonify(rows=rows, total=total, page=page, page_size=PAGE_SIZE)


# ---------- backups ----------

BACKUP_RE = re.compile(r"qcu-\d{8}-\d{6}(-\d+)?\.dump")


def pg_tool(name):
    exe = os.path.join(config.PG_BIN, name + ".exe") if config.PG_BIN else name
    return exe if os.path.exists(exe) else name


def pg_args(url):
    """Connection options for pg_dump / pg_restore. The password goes in the environment,
    never on the command line where other programs could see it."""
    u = make_url(url)
    env = dict(os.environ, PGPASSWORD=u.password or "")
    return ["-h", u.host or "localhost", "-p", str(u.port or 5432), "-U", u.username, "-d", u.database], env


def create_backup(url=None, label=None):
    """pg_dump custom format (all tables: people, vehicles, accounts, sessions, events, logs, settings)."""
    os.makedirs(config.BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    n = 0
    while True:
        name = f"qcu-{stamp}{f'-{n}' if n else ''}.dump"
        path = os.path.join(config.BACKUP_DIR, name)
        try:
            open(path, "xb").close()  # never overwrite an existing backup
            break
        except FileExistsError:
            n += 1
    args, env = pg_args(url or config.DATABASE_URL)
    r = subprocess.run([pg_tool("pg_dump"), "-Fc", "-f", path, *args], env=env, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        os.remove(path)
        raise RuntimeError((r.stderr or "pg_dump failed").strip().splitlines()[-1])
    return name, os.path.getsize(path)


@bp.get("/api/backups")
@admin_only
def list_backups():
    os.makedirs(config.BACKUP_DIR, exist_ok=True)
    files = []
    for f in os.listdir(config.BACKUP_DIR):
        if BACKUP_RE.fullmatch(f):
            st = os.stat(os.path.join(config.BACKUP_DIR, f))
            files.append({"name": f, "size": st.st_size, "created_at": datetime.fromtimestamp(st.st_mtime).astimezone()})
    return jsonify(backups=sorted(files, key=lambda x: x["name"], reverse=True))


@bp.post("/api/backups")
@admin_only
def backup_now():
    try:
        name, size = create_backup()
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        return err(f"Backup failed: {e}", 500)
    with db.tx() as c:
        db.log(c, me(), "Created backup", name, {"size": size})
    return jsonify(backup={"name": name, "size": size}), 201


@bp.get("/api/backups/<name>")
@admin_only
def download_backup(name):
    if not BACKUP_RE.fullmatch(name):
        return err("Backup not found.", 404)
    return send_from_directory(config.BACKUP_DIR, name, as_attachment=True)
