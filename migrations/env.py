import os
import sys

from alembic import context
from sqlalchemy import create_engine

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402  (loads .env)

# manage.py can pass another URL (the test database) through attributes
url = context.config.attributes.get("url") or config.DATABASE_URL
engine = create_engine(url)
with engine.begin() as conn:
    context.configure(connection=conn, transactional_ddl=True)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
