from alembic import context
from sqlalchemy import create_engine, pool

from app.db import database_url
from app.models import Base

metadata = Base.metadata

if context.is_offline_mode():
    context.configure(url=database_url(), target_metadata=metadata, literal_binds=True,
                      dialect_opts={"paramstyle": "named"}, compare_server_default=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata,
                          compare_server_default=True)
        with context.begin_transaction():
            context.run_migrations()
