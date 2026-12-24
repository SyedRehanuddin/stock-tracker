"""Private browser configuration, loaded only by a browser request."""
from dataclasses import dataclass, field
import os
from pathlib import Path
from urllib.parse import urlsplit
from dotenv import dotenv_values


@dataclass(frozen=True)
class BrowserSettings:
    origin: str
    csrf_key: bytes = field(repr=False)

    def __post_init__(self):
        try:
            parsed = urlsplit(self.origin)
            # HTTPS default port is also a valid explicitly configured origin.
            valid = (parsed.scheme == 'https' and parsed.hostname and parsed.netloc
                     and not parsed.username and not parsed.password
                     and not parsed.path and not parsed.query and not parsed.fragment
                     and self.origin == 'https://' + parsed.netloc
                     and not any(c.isspace() or ord(c) < 32 for c in self.origin))
            parsed.port
        except (TypeError, ValueError):
            valid = False
        if not valid or not isinstance(self.csrf_key, bytes) or len(self.csrf_key) < 32:
            raise ValueError('Invalid browser configuration.')

    @classmethod
    def from_environment(cls, environ=None, *, env_file=None):
        environment = os.environ if environ is None else environ
        try:
            values = {} if env_file is None or not env_file.is_file() else dotenv_values(env_file, interpolate=False)
            origin = environment.get('BROWSER_ORIGIN', values.get('BROWSER_ORIGIN'))
            key_path = Path(environment.get('BROWSER_CSRF_KEY_FILE', values.get('BROWSER_CSRF_KEY_FILE')))
            if not key_path.is_absolute():
                raise ValueError()
            key = key_path.read_bytes()
            return cls(origin, key)
        except Exception:
            raise ValueError('Invalid browser configuration.') from None
