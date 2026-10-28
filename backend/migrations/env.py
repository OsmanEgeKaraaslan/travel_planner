import os

from alembic import context
from sqlalchemy import create_engine, pool

import app.agent_models  # noqa: F401 -- register Phase 4 owned state
import app.knowledge  # noqa: F401 -- register Phase 2 tables
import app.planning_models  # noqa: F401 -- register Phase 5 tables
from app.models import Base

url = os.environ["DATABASE_URL"]
if not url.startswith("postgresql+psycopg://"):
    raise ValueError("PostgreSQL with psycopg is required")
if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()
