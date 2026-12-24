"""Alembic environment: scoped metadata and guarded explicit connections."""
from alembic import context
from backend.app.database.migrations import (
    Base, ROOT, alembic_config, include_name, load_target, prepare_migration,
    verify_schema,
)
from backend.app.database.session import build_engine

config=context.config


def configure(connection=None):
    options=dict(target_metadata=Base.metadata,include_schemas=True,include_name=include_name,
        version_table_schema='stocktracker',compare_type=True,compare_server_default=True)
    if connection is None:
        context.configure(dialect_name='postgresql',literal_binds=True,**options)
    else:
        context.configure(connection=connection,**options)
    with context.begin_transaction():context.run_migrations()


if context.is_offline_mode():
    configure()
else:
    connection=config.attributes.get('connection')
    target=config.attributes.get('target')
    if target is None:
        target=load_target(context.get_x_argument(as_dictionary=True).get('target','dev'),'migration',env_file=ROOT/'.env')
    if connection is not None:
        prepare_migration(connection,target)
        configure(connection)
    else:
        engine=build_engine(target.settings)
        try:
            with engine.begin() as connection:
                prepare_migration(connection,target)
                configure(connection)
        except Exception:
            raise RuntimeError('Alembic operation failed safety/connection/schema checks; private details withheld.') from None
        finally:engine.dispose()
