"""Non-secret authentication policy; private configuration is loaded explicitly."""
from dataclasses import dataclass
import os
from pathlib import Path
from dotenv import dotenv_values


@dataclass(frozen=True)
class AuthSettings:
    session_seconds: int = 3600

    def __post_init__(self):
        if type(self.session_seconds) is not int or not 60 <= self.session_seconds <= 86400:
            raise ValueError('AUTH_SESSION_SECONDS must be an integer from 60 to 86400.')

    @classmethod
    def from_environment(cls, environ=None, *, env_file: Path | None = None):
        environment = os.environ if environ is None else environ
        value = environment.get('AUTH_SESSION_SECONDS')
        if 'AUTH_SESSION_SECONDS' not in environment and env_file is not None and env_file.is_file():
            value = dotenv_values(env_file, interpolate=False).get('AUTH_SESSION_SECONDS', '3600')
        if value is None and 'AUTH_SESSION_SECONDS' not in environment:
            value = '3600'
        try:
            return cls(int(value))
        except (TypeError, ValueError):
            raise ValueError('AUTH_SESSION_SECONDS must be an integer from 60 to 86400.') from None
