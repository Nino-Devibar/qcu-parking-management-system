"""Automated tests. They run only against TEST_DATABASE_URL, never the real database.

Run all:  python -m unittest discover -s tests -v
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402  (loads .env)

if not os.environ.get("TEST_DATABASE_URL"):
    raise RuntimeError("TEST_DATABASE_URL is not set; run python manage.py init-db")
if os.environ["TEST_DATABASE_URL"] == os.environ.get("DATABASE_URL"):
    raise RuntimeError("TEST_DATABASE_URL must differ from DATABASE_URL")
# every module imported after this (db, app, ...) talks to the test database
os.environ["DATABASE_URL"] = config.DATABASE_URL = os.environ["TEST_DATABASE_URL"]
# test images go to a throwaway folder, never the real captures/
import tempfile  # noqa: E402

config.CAPTURE_DIR = tempfile.mkdtemp(prefix="qcu-test-captures-")
config.BACKUP_DIR = tempfile.mkdtemp(prefix="qcu-test-backups-")
config.STATION_KEY = "test-station-key"
