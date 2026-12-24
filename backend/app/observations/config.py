"""Explicit named local app-role targets for the deliberate operator CLI."""
import os
from pathlib import Path
from dotenv import dotenv_values
from ..database.config import DatabaseSettings
from ..database.safety import Target

ROOT=Path(__file__).resolve().parents[3]


def operator_target(name: str,*,environ=None,env_file=None) -> Target:
    environment=os.environ if environ is None else environ
    allowed={'dev':('DATABASE_URL','stocktracker_v2'),'test':('TEST_DATABASE_URL','stocktracker_v2_test')}
    try:
        key,database=allowed[name]
        if key in environment:value=environment[key]
        elif env_file is not None:
            with Path(env_file).open(encoding='utf-8') as stream:value=dotenv_values(stream=stream,interpolate=False).get(key)
        else:value=None
        settings=DatabaseSettings.from_url(value)
        if settings.url.host not in {'127.0.0.1','localhost','::1'} or settings.url.database!=database or settings.url.username!='stocktracker_app':raise ValueError
        return Target(settings,database,'stocktracker_app',name,'application')
    except Exception:
        raise ValueError('Explicit dedicated local application target is required; private details withheld.') from None
