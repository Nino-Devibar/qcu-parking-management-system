"""Dashboard numbers, the three parking record views, and CSV/PDF reports."""
import csv
import io
from datetime import date

from flask import Blueprint, Response, jsonify, request

import db
from auth import admin_only, any_role, err
from gate import OFFLINE_AFTER
from people import CATEGORY_LABEL, plate_key

bp = Blueprint("records", __name__)
PAGE_SIZE = 50
RESULT_LABEL = {
    "ALLOWED": "Allowed", "DENIED_DUPLICATE": "Denied: already inside", "DENIED_CAPACITY": "Denied: parking full",
    "DENIED_NO_SESSION": "Denied: no active parking session", "OVERRIDE_DUPLICATE": "Override: duplicate entry",
    "OVERRIDE_CAPACITY": "Override: capacity", "OVERRIDE_NO_SESSION": "Override: no active session",
}


@bp.get("/api/dashboard")
@any_role
def dashboard():
    with db.tx() as c:
        s = db.settings(c)
        inside = {r["category"]: r["n"] for r in db.rows(c, """SELECT category, count(*) AS n FROM parking_sessions
                                                               WHERE status='INSIDE' GROUP BY category""")}
        today = db.row(c, """SELECT count(*) FILTER (WHERE direction='ENTRY') AS entries,
                                    count(*) FILTER (WHERE direction='EXIT') AS exits
                             FROM gate_events WHERE result NOT LIKE 'DENIED%' AND created_at >= current_date""")
        cams = db.rows(c, """SELECT name, camera_ok,
                                    last_seen IS NOT NULL AND now() - last_seen <= make_interval(secs => :o) AS online
                             FROM stations ORDER BY name""", o=OFFLINE_AFTER)
        hours = {int(r["h"]): r["n"] for r in db.rows(c, """SELECT extract(hour FROM created_at) AS h, count(*) AS n
                                                           FROM gate_events WHERE direction='ENTRY' AND result NOT LIKE 'DENIED%'
                                                           AND created_at >= current_date GROUP BY 1""")}
        recent = db.rows(c, """SELECT e.id, e.plate, e.direction, e.category, e.is_visitor, e.result, e.created_at
                               FROM gate_events e ORDER BY e.created_at DESC, e.id DESC LIMIT 8""")
        return jsonify(
            inside_total=sum(inside.values()),
            motorcycles_inside=inside.get("Motorcycle", 0), motorcycle_capacity=s["capacity_motorcycle"],
            fourwheel_inside=inside.get("FourWheel", 0), fourwheel_capacity=s["capacity_fourwheel"],
            visitors_inside=db.val(c, "SELECT count(*) FROM parking_sessions WHERE status='INSIDE' AND is_visitor"),
            people=db.val(c, "SELECT count(*) FROM people"), vehicles=db.val(c, "SELECT count(*) FROM vehicles"),
            today_entries=today["entries"], today_exits=today["exits"],
            cameras={r["name"]: ("OK" if r["online"] and r["camera_ok"] else "DISCONNECTED" if r["online"] else "OFFLINE")
                     for r in cams},
            single_camera_mode=s["single_camera_mode"], recent=recent,
            hourly=[hours.get(h, 0) for h in range(24)])


# ---------- record views ----------

def _filters(time_col, alias):
    """WHERE clause shared by the views and the reports. Every value is a bound parameter."""
    a = request.args
    where, p = ["true"], {}
    q = a.get("q", "").strip().lower()
    if q:
        where.append(f"""({alias}.plate_key LIKE :qk OR lower({alias}.plate) LIKE :q OR lower(coalesce({alias}.owner_name, '')) LIKE :q
                          OR lower(coalesce({alias}.owner_id_number, '')) LIKE :q
                          OR lower(coalesce(s.visitor_name, '')) LIKE :q)""")
        p.update(q=f"%{q}%", qk=f"%{plate_key(q.upper())}%")
    for key, op in (("from", ">="), ("to", "<")):
        v = a.get(key, "")
        if v:
            try:
                d = date.fromisoformat(v)
            except ValueError:
                raise ValueError(f"Invalid {key} date.")
            # "to" includes the whole day
            where.append(f"{time_col} {op} CAST(:{key}_d AS date)" + (" + 1" if key == "to" else ""))
            p[f"{key}_d"] = d.isoformat()
    cat = a.get("category", "")
    if cat in ("Motorcycle", "FourWheel"):
        where.append(f"{alias}.category = :cat")
        p["cat"] = cat
    kind = a.get("kind", "")
    if kind in ("registered", "visitor"):
        where.append(f"{alias}.is_visitor = :vis")
        p["vis"] = kind == "visitor"
    return " AND ".join(where), p


OWNER = "CASE WHEN {a}.is_visitor THEN coalesce(s.visitor_name, 'Visitor') ELSE {a}.owner_name END"
EVENT_SQL = f"""
    SELECT e.id, e.station, e.plate, {OWNER.format(a='e')} AS owner_name, e.owner_id_number, e.owner_role,
           e.is_visitor, e.category, e.created_at AS time, e.result, e.source, e.reason, e.ocr_plate, e.ocr_confidence,
           e.corrected_plate, e.corrected_by, e.corrected_at, e.image_path, e.session_id, e.account_username,
           s.visitor_name, s.visitor_purpose, s.visitor_visiting, s.status AS session_status
    FROM gate_events e LEFT JOIN parking_sessions s ON s.id = e.session_id
    WHERE e.direction = :direction AND {{where}}"""
SESSION_SQL = f"""
    SELECT s.id, s.plate, {OWNER.format(a='s')} AS owner_name, s.owner_id_number, s.owner_role, s.is_visitor,
           s.category, s.entered_at, s.exited_at, extract(epoch FROM s.exited_at - s.entered_at)::bigint AS duration_seconds,
           s.status, s.visitor_name, s.visitor_purpose, s.visitor_visiting
    FROM parking_sessions s
    WHERE s.status = 'COMPLETED' AND {{where}}"""


def _query(kind):
    if kind in ("entries", "exits"):
        where, p = _filters("e.created_at", "e")
        p["direction"] = "ENTRY" if kind == "entries" else "EXIT"
        return EVENT_SQL.format(where=where), p, "time DESC, id DESC"
    where, p = _filters("s.exited_at", "s")
    return SESSION_SQL.format(where=where), p, "exited_at DESC, id DESC"


@bp.get("/api/records/<kind>")
@any_role
def records(kind):
    if kind not in ("entries", "exits", "completed"):
        return err("Unknown record view.", 404)
    try:
        sql, p, order = _query(kind)
    except ValueError as e:
        return err(str(e))
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    with db.tx() as c:
        total = db.val(c, f"SELECT count(*) FROM ({sql}) t", **p)
        rows = db.rows(c, f"{sql} ORDER BY {order} LIMIT {PAGE_SIZE} OFFSET {(page - 1) * PAGE_SIZE}", **p)
    return jsonify(rows=rows, total=total, page=page, page_size=PAGE_SIZE)


# ---------- reports ----------

def _fmt_time(t):
    return t.strftime("%Y-%m-%d %I:%M %p") if t else ""


def _duration(sec):
    if sec is None:
        return ""
    h, m = divmod(int(sec) // 60, 60)
    return f"{h}h {m}m" if h else f"{m}m"


def _type(r):
    return "Visitor" if r["is_visitor"] else (r["owner_role"] or "Registered")


REPORT_COLUMNS = {
    "entries": ("Entry Records", ["Plate Number", "Owner Name", "ID Number", "Type", "Category", "Entry", "Status"],
                lambda r: [r["plate"], r["owner_name"], r["owner_id_number"] or "", _type(r), CATEGORY_LABEL.get(r["category"]),
                           _fmt_time(r["time"]), RESULT_LABEL[r["result"]] + (" (manual)" if r["source"] == "MANUAL" else "")]),
    "exits": ("Exit Records", ["Plate Number", "Owner Name", "ID Number", "Type", "Category", "Exit", "Status"],
              lambda r: [r["plate"], r["owner_name"], r["owner_id_number"] or "", _type(r), CATEGORY_LABEL.get(r["category"]),
                         _fmt_time(r["time"]), RESULT_LABEL[r["result"]] + (" (manual)" if r["source"] == "MANUAL" else "")]),
    "completed": ("Completed Records", ["Plate Number", "Owner Name", "ID Number", "Type", "Category", "Entry", "Exit",
                                        "Duration", "Status"],
                  lambda r: [r["plate"], r["owner_name"], r["owner_id_number"] or "", _type(r), CATEGORY_LABEL.get(r["category"]),
                             _fmt_time(r["entered_at"]), _fmt_time(r["exited_at"]), _duration(r["duration_seconds"]), "Completed"]),
}


@bp.get("/api/reports/<kind>.<fmt>")
@admin_only
def report(kind, fmt):
    if kind not in REPORT_COLUMNS or fmt not in ("csv", "pdf"):
        return err("Unknown report.", 404)
    try:
        sql, p, order = _query(kind)
    except ValueError as e:
        return err(str(e))
    with db.tx() as c:
        rows = db.rows(c, f"{sql} ORDER BY {order} LIMIT 50000", **p)
    title, header, line = REPORT_COLUMNS[kind]
    table = [[("" if v is None else str(v)) for v in line(r)] for r in rows]
    stamp = date.today().isoformat()
    name = f"qcu-{kind}-{stamp}.{fmt}"
    if fmt == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(header)
        w.writerows(table)
        # BOM so Excel opens it as UTF-8
        return Response("﻿" + out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    return Response(_pdf(title, header, table, _filter_text()), mimetype="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _filter_text():
    a = request.args
    parts = []
    if a.get("from") or a.get("to"):
        parts.append(f"Dates: {a.get('from') or 'start'} to {a.get('to') or 'today'}")
    if a.get("category") in ("Motorcycle", "FourWheel"):
        parts.append("Category: " + CATEGORY_LABEL[a["category"]])
    if a.get("kind") in ("registered", "visitor"):
        parts.append("Type: " + a["kind"].title())
    if a.get("q"):
        parts.append(f"Search: {a['q']}")
    return "; ".join(parts) or "All records"


def _pdf(title, header, table, filters):
    from fpdf import FPDF

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(True, 12)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, f"Quezon City University - {title}", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(0, 6, f"{filters}. Generated {date.today().isoformat()}. {len(table)} record(s).", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.set_font("Helvetica", "", 8)
    safe = [[v.encode("latin-1", "replace").decode("latin-1") for v in row] for row in table]  # core fonts are Latin-1
    with pdf.table(text_align="LEFT", line_height=5, first_row_as_headings=True) as t:
        for row in [header] + safe:
            r = t.row()
            for v in row:
                r.cell(v)
    return bytes(pdf.output())
