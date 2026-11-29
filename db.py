"""PostgreSQL access: one connection pool, short transactions, plain SQL."""
import json

from sqlalchemy import create_engine, text

import config

engine = create_engine(
    config.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=10,
    connect_args={"options": f"-c timezone={config.APP_TIMEZONE}"},
)


def tx():
    """`with tx() as c:` runs everything inside one transaction (commit or rollback)."""
    return engine.begin()


def rows(c, sql, /, **p):
    return [dict(r._mapping) for r in c.execute(text(sql), p)]


def row(c, sql, /, **p):
    r = c.execute(text(sql), p).first()
    return dict(r._mapping) if r else None


def val(c, sql, /, **p):
    return c.execute(text(sql), p).scalar()


def run(c, sql, /, **p):
    return c.execute(text(sql), p)


def log(c, account, action, target="", details=None):
    """Activity log entry. account: a username, or None for system events."""
    run(c, """INSERT INTO activity_logs (account_username, action, target, details)
              VALUES (:a, :act, :t, CAST(:d AS jsonb))""",
        a=account, act=action, t=str(target or ""), d=json.dumps(details) if details is not None else None)


DEFAULT_SETTINGS = {
    "entry_camera": 0,
    "exit_camera": 1,
    "single_camera_mode": False,
    "capacity_motorcycle": 50,
    "capacity_fourwheel": 20,
    "gate_open_seconds": 10,
    "image_retention_days": 30,
    "ocr_threshold": 85,
}
# (min, max) for integer settings; validated on every save
SETTING_RANGES = {
    "entry_camera": (0, 9),
    "exit_camera": (0, 9),
    "capacity_motorcycle": (1, 2000),
    "capacity_fourwheel": (1, 2000),
    "gate_open_seconds": (3, 120),
    "image_retention_days": (1, 365),
    "ocr_threshold": (30, 99),
}


def settings(c):
    s = dict(DEFAULT_SETTINGS)
    s.update({r["key"]: r["value"] for r in rows(c, "SELECT key, value FROM settings")})
    return s
