"""Configuration from environment variables, or a local .env file (never committed).

Create .env with:  python manage.py init-db
"""
import os

BASE = os.path.dirname(os.path.abspath(__file__))


def _load_env(path=os.path.join(BASE, ".env")):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql+psycopg://qcu_parking@localhost:5432/qcu_parking")
SECRET_KEY = os.environ.get("SECRET_KEY", "")
# Shared secret the gate station processes send in X-Station-Key.
STATION_KEY = os.environ.get("STATION_KEY", "")
HOST = os.environ.get("HOST", "127.0.0.1")  # 0.0.0.0 to accept stations on other laptops
PORT = int(os.environ.get("PORT", "5000"))
APP_TIMEZONE = os.environ.get("APP_TIMEZONE", "Asia/Manila")
CAPTURE_DIR = os.environ.get("CAPTURE_DIR", os.path.join(BASE, "captures"))
BACKUP_DIR = os.environ.get("BACKUP_DIR", os.path.join(BASE, "backups"))


def _find_pg_bin():
    root = r"C:\Program Files\PostgreSQL"
    versions = sorted((d for d in os.listdir(root) if d.isdigit()), key=int) if os.path.isdir(root) else []
    return os.path.join(root, versions[-1], "bin") if versions else ""


# folder with pg_dump / pg_restore (used for backups)
PG_BIN = os.environ.get("PG_BIN") or _find_pg_bin()
