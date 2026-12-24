"""Read-only local diagnostic: python -m backend.app.database.check."""
from pathlib import Path
import sys

from sqlalchemy import text

from .config import DatabaseSettings
from .session import build_engine


def run(settings: DatabaseSettings) -> int:
    if settings.url.host not in {"localhost", "127.0.0.1", "::1"}:
        print("Local database check failed: configure a loopback PostgreSQL host.", file=sys.stderr)
        return 1
    engine = None
    successful = False
    try:
        engine = build_engine(settings)
        with engine.connect() as connection:
            successful = connection.scalar(text("SELECT 1")) == 1
    except Exception:
        successful = False
    finally:
        if engine is not None:
            try:
                engine.dispose()
            except Exception:
                successful = False
    if successful:
        print("Local PostgreSQL connection successful (SELECT 1). No tables were created or changed.")
        return 0
    print("Local PostgreSQL connection failed. Check service, dedicated database/role and private DATABASE_URL; connection details are withheld.", file=sys.stderr)
    return 1


def main() -> int:
    try:
        settings = DatabaseSettings.from_environment(env_file=Path(__file__).resolve().parents[3] / ".env")
    except Exception:
        print("Database configuration failed: set DATABASE_URL in the environment or the project .env. Details are withheld.", file=sys.stderr)
        return 1
    return run(settings)


if __name__ == "__main__":
    raise SystemExit(main())
