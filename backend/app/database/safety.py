"""Shared read-only local identity/privilege guards; no migration dependency."""
from dataclasses import dataclass, field
from sqlalchemy import text
from .config import DatabaseSettings


class DatabaseSafetyError(RuntimeError):
    """Public static error; no URLs or driver details."""


@dataclass(frozen=True)
class Target:
    settings: DatabaseSettings = field(repr=False)
    database: str
    role: str
    name: str
    purpose: str



def hosted_database(settings: DatabaseSettings, role: str) -> DatabaseSettings:
    """The online database: Neon, its direct address and a checked certificate.

    Runs hold a session lock, which the shared "-pooler" address does not keep.
    """
    url = settings.url
    if (not url.host.endswith('.neon.tech') or '-pooler' in url.host or url.database != 'stocktracker_v2'
            or url.username != role or url.query.get('sslmode') != 'verify-full'):
        raise DatabaseSafetyError('The hosted database address, name, role or sslmode=verify-full is not as expected.')
    return settings


def assert_identity(connection, target: Target) -> None:
    identity = connection.execute(text('SELECT current_database() AS database, current_user AS role, session_user AS session_role')).mappings().one()
    if identity['database'] != target.database or identity['role'] != target.role or identity['session_role'] != target.role:
        raise DatabaseSafetyError('Authenticated database/role differs from the permitted target; no writes allowed.')


def assert_permissions(connection, target: Target) -> None:
    assert_identity(connection,target)
    verify_permissions(connection,target)


def verify_permissions(connection, target: Target) -> None:
    attrs = connection.execute(text('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user')).one()
    if any(attrs):
        raise DatabaseSafetyError('Administrative role attributes are forbidden for this connection.')
    if connection.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname<>current_user AND pg_has_role(current_user,oid,'MEMBER'))")):
        raise DatabaseSafetyError('Unexpected role membership; review permissions manually.')
    if connection.scalar(text("SELECT has_database_privilege(current_user,current_database(),'CREATE') OR has_database_privilege(current_user,current_database(),'TEMP') OR has_schema_privilege(current_user,'public','CREATE')")):
        raise DatabaseSafetyError('Unnecessary database/public-schema creation privileges detected.')
    schema = connection.execute(text("SELECT pg_get_userbyid(nspowner) AS owner, has_schema_privilege(current_user,oid,'USAGE') AS usage, has_schema_privilege(current_user,oid,'CREATE') AS create_objects FROM pg_namespace WHERE nspname='stocktracker'")).mappings().one_or_none()
    if schema is None or not schema['usage']:
        raise DatabaseSafetyError('Dedicated stocktracker schema is missing or inaccessible; administrator setup required.')
    if target.purpose == 'migration':
        if schema['owner'] != 'stocktracker_migrator' or not schema['create_objects']:
            raise DatabaseSafetyError('Migration role must own/manage only the dedicated stocktracker schema.')
        grants = connection.execute(text("SELECT a.privilege_type,a.is_grantable FROM pg_default_acl d JOIN pg_namespace n ON n.oid=d.defaclnamespace CROSS JOIN LATERAL aclexplode(d.defaclacl) a WHERE n.nspname='stocktracker' AND d.defaclrole=(SELECT oid FROM pg_roles WHERE rolname='stocktracker_migrator') AND d.defaclobjtype='r' AND a.grantee=(SELECT oid FROM pg_roles WHERE rolname='stocktracker_app')")).all()
        if set(grants) != {('SELECT',False),('INSERT',False),('UPDATE',False),('DELETE',False)}:
            raise DatabaseSafetyError('Migration-owner future application grants need manual review.')
    elif schema['create_objects'] or schema['owner']=='stocktracker_app':
        raise DatabaseSafetyError('Application role must not own or create schema objects.')
