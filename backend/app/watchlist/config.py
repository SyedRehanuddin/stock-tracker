"""Conservative non-secret per-user watchlist capacity."""
from dataclasses import dataclass
import os
from pathlib import Path
from dotenv import dotenv_values


@dataclass(frozen=True)
class WatchlistSettings:
    max_items: int = 5

    def __post_init__(self):
        if type(self.max_items) is not int or not 1 <= self.max_items <= 100:
            raise ValueError('WATCHLIST_MAX_ITEMS must be an integer from 1 to 100.')

    @classmethod
    def from_environment(cls, environ=None, *, env_file: Path | None = None):
        environment = os.environ if environ is None else environ
        if 'WATCHLIST_MAX_ITEMS' in environment:
            value = environment['WATCHLIST_MAX_ITEMS']
        elif env_file is not None and env_file.is_file():
            value = dotenv_values(env_file,interpolate=False).get('WATCHLIST_MAX_ITEMS','5')
        else:
            value = '5'
        try:return cls(int(value))
        except (ValueError,TypeError):
            raise ValueError('WATCHLIST_MAX_ITEMS must be an integer from 1 to 100.') from None
