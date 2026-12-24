"""Guarded connections; outer transactions keep fictional data isolated."""
from dataclasses import dataclass,field
from datetime import UTC,datetime
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session
from backend.app.database import migrations as m
from backend.app.database.session import build_engine
from backend.app.database.models import User,Product,UserSubscription,UserSettings


@dataclass
class TestDatabases:
    application: object=field(repr=False)
    migration: object=field(repr=False)
    app_target: m.Target
    migration_target: m.Target


@pytest.fixture(scope='session')
def databases():
    application=migration=None
    try:
        app_target=m.load_target('test','application',env_file=m.ROOT/'.env')
        migration_target=m.load_target('test','migration',env_file=m.ROOT/'.env')
        # execute validates the authenticated test identity/permissions before DDL.
        m.execute('upgrade',migration_target)
        application=build_engine(app_target.settings)
        migration=build_engine(migration_target.settings)
        with application.connect() as connection:
            m.assert_permissions(connection,app_target)
            m.verify_schema(connection)
        yield TestDatabases(application,migration,app_target,migration_target)
    except m.MigrationSafetyError as error:
        pytest.fail('BLOCKED database integration: '+str(error),pytrace=False)
    except Exception:
        pytest.fail('BLOCKED database integration: test database connection/setup failed; private details withheld.',pytrace=False)
    finally:
        if application is not None:application.dispose()
        if migration is not None:migration.dispose()


@pytest.fixture
def db_session(databases):
    with databases.application.connect() as connection:
        with connection.begin() as transaction:
            m.assert_identity(connection,databases.app_target)
            with Session(bind=connection,join_transaction_mode='create_savepoint',expire_on_commit=False) as session:
                try:yield session
                finally:
                    session.close()
                    if transaction.is_active:transaction.rollback()


@pytest.fixture
def graph(db_session):
    suffix=uuid4().hex
    user=User(email=f'sim-{suffix}@example.invalid')
    product=Product(namespace='mock',external_id=f'SIM-{suffix.upper()}',display_name='[SIMULATED] Fictional Test Product',simulated=True)
    subscription=UserSubscription(user=user,product=product)
    settings=UserSettings(user=user)
    db_session.add_all([user,product,subscription,settings])
    db_session.flush()
    return user,product,subscription,settings
