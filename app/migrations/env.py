from alembic import context

from app.db.models import Base
from app.db.session import engine

if context.is_offline_mode():
    context.configure(url=engine.url, literal_binds=True, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
else:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
