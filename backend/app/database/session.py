"""Lazy engines and synchronous transaction scopes with sanitized DB errors."""
from contextlib import contextmanager
from collections.abc import Callable, Iterator
import logging
import os

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from .config import DatabaseConfigError, DatabaseSettings


class DatabaseOperationError(RuntimeError):
    """Safe boundary error. Raw driver messages/SQL must not reach callers/logs."""


class _SafeDatabaseLog(logging.Filter):
    """Redact before propagation to handlers, including DBAPI pool tracebacks."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = "StockTracker database diagnostic (details withheld)."
        record.args = ()
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        return True


def build_engine(settings: DatabaseSettings) -> Engine:
    try:
        # A URL host does not override libpq's independent hostaddr/service
        # defaults. Reject unapproved routing before any engine/credential use.
        if any(os.environ.get(key) for key in (
            'PGHOSTADDR', 'PGHOST', 'PGPORT', 'PGSERVICE', 'PGSERVICEFILE', 'PGSYSCONFDIR',
        )):
            raise ValueError('Inherited PostgreSQL routing is not permitted.')
        engine = create_engine(
            settings.url, echo=False, hide_parameters=True, pool_pre_ping=True,
            logging_name="stocktracker", pool_logging_name="stocktracker",
            connect_args={"connect_timeout": 5, "options": "-c timezone=UTC"},
        )
        # Dedicated logger names scope redaction to this application's engines.
        # echo=False alone still allows externally enabled SQLAlchemy logging.
        for logger in (engine.logger, engine.pool.logger):
            if not any(isinstance(item, _SafeDatabaseLog) for item in logger.filters):
                logger.addFilter(_SafeDatabaseLog())
        return engine
    except Exception:
        raise DatabaseConfigError("Unable to configure the PostgreSQL engine; check the database settings and installed driver.") from None


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


@contextmanager
def session_scope(factory: Callable[[], Session]) -> Iterator[Session]:
    """Own one session: commit success, rollback failure, always close.

    Callers leave transaction ownership here rather than committing inside the
    body. Domain exceptions propagate; SQLAlchemy/driver failures are redacted.
    """
    try:
        session = factory()
    except SQLAlchemyError:
        raise DatabaseOperationError("Database session could not be opened.") from None
    try:
        yield session
        session.commit()
    except BaseException as exc:
        try:
            session.rollback()
        except SQLAlchemyError:
            pass
        if isinstance(exc, SQLAlchemyError):
            raise DatabaseOperationError("Database transaction failed; rollback was attempted. Check local database availability and configuration.") from None
        raise
    finally:
        try:
            session.close()
        except SQLAlchemyError:
            raise DatabaseOperationError("Database session cleanup failed.") from None
