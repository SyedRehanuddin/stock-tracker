"""Offline opt-in contracts; no actual owner, quota or executor work."""
from dataclasses import replace
from uuid import uuid4

import pytest

from backend.tests.test_clair_one_shot import approval


def test_canceled_predecessor_requires_explicit_typed_operator_opt_in():
    current=approval()
    assert replace(current, canceled_predecessor_id=uuid4()).canceled_predecessor_id is not None
    assert current.canceled_predecessor_id is None
    with pytest.raises(ValueError):replace(current,canceled_predecessor_id='not-a-uuid')


def test_fresh_control_approval_can_pin_exact_existing_stop_revision():
    from datetime import datetime,UTC,timedelta
    from backend.app.quotas.controls import approve_execution,ExecutionApproval
    value=ExecutionApproval(uuid4(),uuid4(),datetime.now(UTC)+timedelta(minutes=5),True,True)
    with pytest.raises(ValueError):
        approve_execution(None,'clair',value,expected_stopped_revision='not-a-uuid')


@pytest.fixture
def helper_review(monkeypatch):
    """No target construction, database engine, account evidence or HTTP work."""
    from contextlib import contextmanager
    from datetime import datetime, UTC
    from types import SimpleNamespace as NS
    from tools import clair_first_request as helper

    now = datetime.now(UTC)
    args = NS(owner=uuid4(), subscription=uuid4(), stream=uuid4(), evidence=uuid4())
    window = NS(id=uuid4(), evidence_id=uuid4())
    job = NS(id=uuid4(), stream_id=args.stream)
    auth = NS(owner_id=args.owner, subscription_id=args.subscription,
              window_id=window.id, evidence_id=uuid4())
    control = NS(enabled=False, window_id=window.id, revision=uuid4())
    state = NS(debits=0, observations=0, windows=[window], jobs=[job], proof=auth)

    class Session:
        def connection(self): return None
        def scalar(self, statement):
            sql = str(statement)
            if 'count(' not in sql: return now
            return state.debits if 'provider_quota_reservations' in sql else state.observations
        def scalars(self, statement):
            values = state.windows if 'provider_quota_windows' in str(statement) else state.jobs
            return NS(all=lambda: values)
        def get(self, model, identity):
            if model is helper.ProviderExecutionControl: return control
            if model is helper.ClairOneShotAuthorization: return auth
            if model is helper.ProviderQuotaWindow: return window
            raise AssertionError('Unexpected model access')

    @contextmanager
    def readonly(_target): yield Session()

    monkeypatch.setattr(helper, 'readonly', readonly)
    monkeypatch.setattr(helper.m, 'migration_context',
        lambda connection: NS(get_current_heads=lambda: ('20261025_0020',)))
    def verify_schema(connection, *, revision):
        assert connection is None and revision == '20261025_0020'
    monkeypatch.setattr(helper.m, 'verify_schema', verify_schema)
    monkeypatch.setattr(helper, 'owned_tuple', lambda *a: NS(id=args.subscription, next_check_at=now))
    monkeypatch.setattr(helper, 'expired_unsent_authorization', lambda *a: state.proof)
    return NS(helper=helper, args=args, now=now, state=state, auth=auth,
              job=job, window=window, control=control)


def test_helper_accepts_only_reviewed_closed_predecessor(helper_review):
    r = helper_review
    assert r.helper.preflight(None, r.args) == (r.now, r.job.id, r.control.revision)


@pytest.mark.parametrize('fault', ['debit', 'observation', 'two_windows', 'two_jobs',
                                   'owner', 'subscription', 'stream', 'unclosed', 'enabled'])
def test_helper_refuses_unreconciled_or_foreign_history(helper_review, fault):
    r = helper_review
    if fault == 'debit': r.state.debits = 1
    elif fault == 'observation': r.state.observations = 1
    elif fault == 'two_windows': r.state.windows.append(r.window)
    elif fault == 'two_jobs': r.state.jobs.append(r.job)
    elif fault == 'owner': r.auth.owner_id = uuid4()
    elif fault == 'subscription': r.auth.subscription_id = uuid4()
    elif fault == 'stream': r.job.stream_id = uuid4()
    elif fault == 'unclosed': r.state.proof = None
    elif fault == 'enabled': r.control.enabled = True
    with pytest.raises(r.helper.Stop): r.helper.preflight(None, r.args)


def test_helper_forwards_reviewed_stop_and_predecessor_before_any_execution(helper_review, monkeypatch):
    r = helper_review
    calls = []
    new_window, new_revision = uuid4(), uuid4()
    monkeypatch.delenv(r.helper.KEY_NAME, raising=False)
    monkeypatch.setattr(r.helper, 'confirm', lambda message, phrase: calls.append(phrase))
    monkeypatch.setattr(r.helper, 'provision_window', lambda *a: new_window)
    def approve(target, provider, value, *, expected_stopped_revision):
        assert expected_stopped_revision == r.control.revision
        assert value.window_id == new_window
        return new_revision
    def authorize(target, value):
        assert value.canceled_predecessor_id == r.job.id
        assert value.approval_revision == new_revision
        assert value.window_id == new_window
        raise r.helper.Stop('Synthetic interruption before consent/key/executor')
    monkeypatch.setattr(r.helper, 'approve_execution', approve)
    monkeypatch.setattr(r.helper, 'authorize_one_shot', authorize)
    monkeypatch.setattr(r.helper, 'stop_execution', lambda *a: calls.append('STOP'))
    with pytest.raises(r.helper.Stop, match='Synthetic interruption'):
        r.helper.prepare(None, None, r.args)
    assert calls == ['FREE-ONLY', 'REVIEWED', 'REAUTHORIZE CLAIR', 'PROVISION ONE', 'STOP']
