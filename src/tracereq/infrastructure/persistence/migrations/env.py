"""Соединение и транзакцию предоставляет команда TraceReq."""

from alembic import context

from tracereq.infrastructure.persistence.models import Base

connection = context.config.attributes['connection']
context.configure(connection=connection, target_metadata=Base.metadata)
with context.begin_transaction():
    context.run_migrations()
