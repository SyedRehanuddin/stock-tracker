"""Explicit, redacted PostgreSQL settings; no environment work at import time."""
from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values
from sqlalchemy.engine import URL, make_url


class DatabaseConfigError(ValueError):
    """Connection settings are missing or invalid; never includes their contents."""


@dataclass(frozen=True)
class DatabaseSettings:
    _url: URL = field(repr=False)

    def __post_init__(self) -> None:
        # Also validate direct construction, so callers cannot bypass from_url.
        try:
            url = self._url
            valid = (
                isinstance(url, URL) and url.drivername == "postgresql+psycopg"
                and bool(url.username and url.username.strip())
                and bool(url.password) and bool(url.host and url.host.strip())
                and bool(url.database and url.database.strip())
                and (url.port is None or 1 <= url.port <= 65535)
                and set(url.query) <= {"sslmode"}
                and url.query.get("sslmode", "prefer") in
                    {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
            )
            if not valid:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise DatabaseConfigError(
                "DATABASE_URL must be a complete postgresql+psycopg URL with user, password, host and database; only sslmode is allowed in its query."
            ) from None

    @property
    def url(self) -> URL:
        """For engine construction only; do not log connection settings."""
        return self._url

    @classmethod
    def from_url(cls, value: str) -> "DatabaseSettings":
        try:
            if not isinstance(value, str) or not value.strip() or "#" in value:
                raise ValueError
            url = make_url(value.strip())
            return cls(url)
        except Exception:
            raise DatabaseConfigError("DATABASE_URL is missing or malformed; use a complete postgresql+psycopg connection URL.") from None

    @classmethod
    def from_environment(
        cls, *, environ: Mapping[str, str] | None = None,
        env_file: str | Path | None = None,
    ) -> "DatabaseSettings":
        environment = os.environ if environ is None else environ
        if "DATABASE_URL" in environment:
            return cls.from_url(environment["DATABASE_URL"])
        values = {}
        if env_file is not None:
            try:
                # Read only this explicitly named file; never search parent folders,
                # interpolate inherited values, or mutate the process environment.
                with Path(env_file).open(encoding="utf-8") as stream:
                    values = dotenv_values(stream=stream, interpolate=False)
            except (OSError, UnicodeError):
                raise DatabaseConfigError("Unable to read the explicitly selected database environment file.") from None
        return cls.from_url(values.get("DATABASE_URL"))
