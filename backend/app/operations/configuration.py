"""Explicit non-secret readiness evidence, never environment or driver dumps."""
import os
import subprocess
import sys
from dotenv import dotenv_values
from ..auth.config import AuthSettings
from ..watchlist.config import WatchlistSettings
from ..observations.config import operator_target
from ..database.migrations import load_target

ROUTING_OVERRIDES=('PGHOSTADDR','PGHOST','PGPORT','PGSERVICE','PGSERVICEFILE','PGSYSCONFDIR')


def routing_overrides_present(environ=None):
    values=os.environ if environ is None else environ
    return any(values.get(key) for key in ROUTING_OVERRIDES)


def dependency_consistent():
    try:
        child=subprocess.run([sys.executable,'-m','pip','check'],capture_output=True,timeout=30,check=False)
        return child.returncode==0
    except Exception:return False


def inspect_configuration(*,environ=None,env_file=None):
    values={}
    file_ok=True
    if env_file is not None:
        try:
            with open(env_file,encoding='utf-8') as stream:values=dict(dotenv_values(stream=stream,interpolate=False))
        except (OSError,UnicodeError):file_ok=False
    values.update(os.environ if environ is None else environ)
    checks={};targets=[];missing=False
    definitions=[('application_dev','DATABASE_URL','dev','application'),
        ('application_test','TEST_DATABASE_URL','test','application'),
        ('migration_dev','MIGRATION_DATABASE_URL','dev','migration'),
        ('migration_test','TEST_MIGRATION_DATABASE_URL','test','migration')]
    for label,key,name,purpose in definitions:
        if not values.get(key):missing=True;checks[label]=False;continue
        try:
            target=operator_target(name,environ=values) if purpose=='application' else load_target(name,purpose,environ=values)
            targets.append(target);checks[label]=True
        except Exception:checks[label]=False
    endpoints={(target.settings.url.host,target.settings.url.port or 5432) for target in targets}
    separated=len(targets)==4 and len(endpoints)==1
    limits=True
    try:auth=AuthSettings.from_environment(values);watch=WatchlistSettings.from_environment(values)
    except Exception:limits=False;auth=watch=None
    unsafe=any(values.get(key) for key in ('SMTP_HOST','SMTP_PASSWORD','TELEGRAM_BOT_TOKEN','AMAZON_API_KEY'))
    unsafe=unsafe or str(values.get('AMAZON_PROVIDER_ENABLED','false')).lower() not in {'false','0',''}
    deps=dependency_consistent();python_ok=sys.version_info[:2]==(3,12)
    routing_safe=not routing_overrides_present(values)
    ready=all(checks.values()) and separated and limits and not unsafe and deps and python_ok and routing_safe
    classification='READY_FOR_LOCAL_TESTING' if ready else ('NOT_CONFIGURED' if missing else 'BLOCKED')
    return {'classification':classification,'database_settings':checks,'same_explicit_local_server':separated,
        'local_settings_file_readable':file_ok,'python_supported':python_ok,'dependency_consistency':deps,
        'limits_valid':limits,'auth_session_seconds':auth.session_seconds if auth else None,
        'libpq_routing_overrides_absent':routing_safe,
        'watchlist_capacity':watch.max_items if watch else None,'unexpected_external_configuration':bool(unsafe),
        'external_provider':'DISABLED','external_delivery':'DISABLED',
        'public_fake_verification':'UNAVAILABLE','worker_target_policy':'EXPLICIT_LOCAL_ONLY',
        'scheduler_batch_range':[1,100],'scheduler_poll_seconds_range':[5,3600],
        'notification_lease_seconds_range':[5,300],'production_readiness':'NOT_ASSESSED'}
