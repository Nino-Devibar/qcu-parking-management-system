"""Setup and maintenance commands.

  python manage.py init-db    create the database user, the app and test databases, and .env
  python manage.py check-db   test the connection the app uses
  python manage.py migrate    create or update the tables (add --test for the test database)
  python manage.py import-sqlite [file]   copy old SQLite test data (default parking.db) into an empty database
  python manage.py restore <file>   replace the database with a backup (asks for confirmation)
"""
import getpass
import os
import secrets
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE, ".env")
APP_USER = "qcu_parking"
DATABASES = ("qcu_parking", "qcu_parking_test")


def read_env():
    env = {}
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
    return env


def add_env(values):
    """Append keys that .env does not have yet; never overwrites an existing value."""
    env = read_env()
    new = {k: v for k, v in values.items() if k not in env}
    if new:
        with open(ENV_PATH, "a", encoding="utf-8") as f:
            if env:
                f.write("\n")
            f.writelines(f"{k}={v}\n" for k, v in new.items())
    return {**values, **env}


def init_db():
    import psycopg
    from psycopg import sql

    host = input("PostgreSQL host [localhost]: ").strip() or "localhost"
    port = input("PostgreSQL port [5432]: ").strip() or "5432"
    admin_pw = getpass.getpass("Password for the 'postgres' superuser (not stored): ")
    if not admin_pw:
        sys.exit("No password entered. Run the command again and type the postgres password.")
    env = read_env()
    # reuse the app password if .env already has one, so re-running is safe
    app_pw = env.get("DB_PASSWORD") or secrets.token_urlsafe(24)

    with psycopg.connect(host=host, port=port, user="postgres", password=admin_pw,
                         dbname="postgres", autocommit=True) as c:
        exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (APP_USER,)).fetchone()
        verb = "ALTER" if exists else "CREATE"
        c.execute(sql.SQL(verb + " ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(APP_USER), sql.Literal(app_pw)))
        print(f"Database user '{APP_USER}': {'password set' if exists else 'created'}")
        for name in DATABASES:
            if c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone():
                print(f"Database '{name}': already exists, left unchanged")
            else:
                c.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8'").format(
                    sql.Identifier(name), sql.Identifier(APP_USER)))
                print(f"Database '{name}': created")

    url = f"postgresql+psycopg://{APP_USER}:{{pw}}@{host}:{port}/{{db}}"
    add_env({
        "DB_PASSWORD": app_pw,
        "DATABASE_URL": url.format(pw=app_pw, db=DATABASES[0]),
        "TEST_DATABASE_URL": url.format(pw=app_pw, db=DATABASES[1]),
        "SECRET_KEY": secrets.token_hex(32),
        "STATION_KEY": secrets.token_urlsafe(24),
    })
    print(f"Connection settings saved to {ENV_PATH} (git-ignored).")
    check_db()


def check_db():
    import config  # loads .env
    from sqlalchemy import create_engine, text

    ok = True
    for label, url in (("app", config.DATABASE_URL), ("test", os.environ.get("TEST_DATABASE_URL"))):
        if not url:
            print(f"{label}: TEST_DATABASE_URL is not set")
            ok = False
            continue
        try:
            with create_engine(url).connect() as c:
                r = c.execute(text("SELECT current_database(), current_user, "
                                   "split_part(version(), ',', 1), current_setting('server_encoding')")).one()
                c.execute(text("CREATE TEMP TABLE _check (x int)"))  # proves we can create objects
            print(f"{label}: OK  database={r[0]} user={r[1]} encoding={r[3]}  {r[2]}")
        except Exception as e:
            print(f"{label}: FAILED  {type(e).__name__}: {str(e).splitlines()[0]}")
            ok = False
    return ok


def migrate(url=None):
    """Bring the database schema up to date (safe to run repeatedly)."""
    from alembic import command
    from alembic.config import Config

    cfg = Config(os.path.join(BASE, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(BASE, "migrations"))
    if url or "--test" in sys.argv:
        import config  # noqa: F401  (loads .env)
        cfg.attributes["url"] = url or os.environ["TEST_DATABASE_URL"]
    command.upgrade(cfg, "head")
    print("Schema is up to date.")


def import_sqlite():
    """Copy the old SQLite test data (accounts, people, vehicles, records, threshold)
    into an EMPTY PostgreSQL database. The SQLite file is opened read-only."""
    import re
    import sqlite3

    import db

    path = next((a for a in sys.argv[2:] if not a.startswith("--")), os.path.join(BASE, "parking.db"))
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    cat = {"Motorcycle": "Motorcycle", "FourWheeler": "FourWheel"}
    norm = lambda p: " ".join(str(p).upper().split())  # noqa: E731

    with db.tx() as c:
        used = [t for t in ("accounts", "people", "vehicles", "parking_sessions", "gate_events")
                if db.val(c, f"SELECT EXISTS (SELECT 1 FROM {t})")]
        if used:
            sys.exit(f"Not imported: PostgreSQL already has data in {', '.join(used)}.")

        for a in src.execute("SELECT * FROM accounts"):
            db.run(c, """INSERT INTO accounts (username, password_hash, role, active)
                         VALUES (:u, :h, :r, :a)""",
                   u=a["username"], h=a["password_hash"], r=a["role"], a=bool(a["active"]))
        people = {}
        for u in src.execute("SELECT * FROM users"):
            people[u["id"]] = dict(u)
            db.run(c, "INSERT INTO people (id_number, name, role) VALUES (:i, :n, :r)",
                   i=u["id"].strip(), n=u["name"].strip(), r=u["role"])
        vehicles = {}
        for v in src.execute("SELECT * FROM vehicles"):
            plate = norm(v["plate"])
            vehicles[re.sub(r"[^A-Z0-9]", "", plate)] = dict(v)
            db.run(c, """INSERT INTO vehicles (plate, person_id, category)
                         VALUES (:p, (SELECT id FROM people WHERE id_number = :o), :c)""",
                   p=plate, o=v["user_id"], c=cat.get(v["vehicle_type"]))

        skipped = 0
        for r in src.execute("SELECT * FROM records ORDER BY id"):
            if r["result"] == "denied":  # the new system has no guard denial of visitors
                skipped += 1
                continue
            plate = norm(r["plate"])
            key = re.sub(r"[^A-Z0-9]", "", plate)
            v = vehicles.get(key)
            visitor = r["type"] == "Visitor" or not v
            owner_id = None if visitor else people.get(v["user_id"], {}).get("id")
            snap = dict(plate=plate, vis=visitor, cat=cat.get(r["vehicle_type"]),
                        on=None if visitor else r["owner"], oi=owner_id, orl=None if visitor else r["type"],
                        src="MANUAL" if r["result"] == "manual" else "CAMERA", note=r["note"] or None)
            if r["entry"]:
                sid = db.val(c, """INSERT INTO parking_sessions (plate, vehicle_id, is_visitor, category, owner_name,
                                     owner_id_number, owner_role, visitor_purpose, status, entered_at, exited_at)
                                   VALUES (:plate, (SELECT id FROM vehicles WHERE plate_key = :k), :vis, :cat, :on, :oi, :orl,
                                     CASE WHEN :vis THEN :note END, :st, :en, :ex) RETURNING id""",
                             k=key, st="COMPLETED" if r["exit"] else "INSIDE", en=r["entry"], ex=r["exit"], **snap)
                db.run(c, """INSERT INTO gate_events (station, direction, plate, source, result, session_id, is_visitor,
                               category, owner_name, owner_id_number, owner_role, reason, created_at)
                             VALUES ('ENTRY','ENTRY', :plate, :src, 'ALLOWED', :sid, :vis, :cat, :on, :oi, :orl, :note, :t)""",
                       sid=sid, t=r["entry"], **snap)
            else:
                sid = None
            if r["exit"]:
                db.run(c, """INSERT INTO gate_events (station, direction, plate, source, result, session_id, is_visitor,
                               category, owner_name, owner_id_number, owner_role, reason, created_at)
                             VALUES ('EXIT','EXIT', :plate, :src, :res, :sid, :vis, :cat, :on, :oi, :orl, :note, :t)""",
                       res="ALLOWED" if sid else "OVERRIDE_NO_SESSION", sid=sid, t=r["exit"], **snap)

        th = src.execute("SELECT value FROM settings WHERE key='threshold'").fetchone()
        if th:
            db.run(c, "INSERT INTO settings (key, value) VALUES ('ocr_threshold', CAST(:v AS jsonb))", v=th[0])
        counts = {t: db.val(c, f"SELECT count(*) FROM {t}")
                  for t in ("accounts", "people", "vehicles", "parking_sessions", "gate_events", "settings")}
        db.log(c, None, "Imported SQLite data", path, {**counts, "skipped_denied_records": skipped})
    src.close()
    print("Imported:", counts, "| skipped denied records:", skipped)


def restore_file(path, url):
    """Replace the database contents with a backup, all-or-nothing (pg_restore --single-transaction)."""
    import subprocess

    import admin
    args, env = admin.pg_args(url)
    r = subprocess.run([admin.pg_tool("pg_restore"), "--clean", "--if-exists", "--no-owner", "--single-transaction",
                        *args, path], env=env, capture_output=True, text=True, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "pg_restore failed").strip())


def restore():
    """python manage.py restore backups/qcu-....dump   (stop the app first)"""
    import config
    from sqlalchemy.engine import make_url

    import admin
    import db
    path = next((a for a in sys.argv[2:] if not a.startswith("--")), None)
    if not path or not os.path.isfile(path):
        sys.exit("Usage: python manage.py restore <backup file>  (see the backups folder)")
    name = make_url(config.DATABASE_URL).database
    print(f"This REPLACES everything in the database '{name}' with the contents of:\n  {path}")
    print("Stop the app (python app.py / run.py) before continuing. A backup of the current data is made first.")
    if input(f"Type the database name ({name}) to continue: ").strip() != name:
        sys.exit("Cancelled. Nothing was changed.")
    before, _ = admin.create_backup()
    print(f"Current data saved to backups/{before}")
    restore_file(path, config.DATABASE_URL)
    with db.tx() as c:
        db.log(c, None, "Restored backup", os.path.basename(path), {"backup_of_previous_data": before})
    print("Restore complete.")


COMMANDS = {"init-db": init_db, "check-db": check_db, "migrate": migrate, "import-sqlite": import_sqlite,
            "restore": restore}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(1)
    result = COMMANDS[sys.argv[1]]()
    sys.exit(0 if result is not False else 1)
