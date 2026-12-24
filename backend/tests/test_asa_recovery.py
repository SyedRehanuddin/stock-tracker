"""Offline ASA recovery admission and operator timing regressions."""
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4
import pytest


def test_asa_has_a_separate_never_claimed_recovery_proof():
    from backend.app.real_checks import asa_one_shot
    assert callable(getattr(asa_one_shot, 'expired_asa_predecessor', None))


def test_read_only_claim_timing_prints_ist_and_remaining_safe_time(monkeypatch, capsys):
    from tools import asa_first_request as helper
    now = datetime(2026, 10, 26, 1, tzinfo=UTC)
    auth = SimpleNamespace(expires_at=now+timedelta(seconds=240), consented_at=now)
    job = SimpleNamespace(state='READY', generation=0)
    @contextmanager
    def readonly(*args):
        yield SimpleNamespace(get=lambda model, key: auth if model is helper.Authorization else job,
                              scalar=lambda query: now)
    monkeypatch.setattr(helper, 'readonly', readonly)
    helper.claim_time(None, uuid4())
    output = capsys.readouterr().out
    assert 'IST' in output and '+05:30' in output and '150' in output


@pytest.mark.parametrize('offset', [0,1])
def test_helper_refuses_elapsed_safe_claim_cutoff_without_key_or_claim(monkeypatch,offset):
    from tools import asa_first_request as helper
    now=datetime(2026,10,26,1,tzinfo=UTC)
    auth=SimpleNamespace(expires_at=now+timedelta(seconds=90)-timedelta(microseconds=offset),consented_at=now)
    @contextmanager
    def readonly(*args):
        yield SimpleNamespace(get=lambda model,key:auth if model is helper.Authorization else SimpleNamespace(state='READY',generation=0),scalar=lambda q:now)
    monkeypatch.setattr(helper,'readonly',readonly)
    with pytest.raises(helper.Stop,match='insufficient lease'):helper.claim_time(None,uuid4())


def test_changed_stop_revision_aborts_before_provisioning_and_clears_synthetic_key(monkeypatch):
    from tools import asa_first_request as helper
    predecessor=uuid4();first=uuid4();second=uuid4();calls=[];cleared=[]
    def preflight(*args):
        calls.append(True)
        return predecessor,first if len(calls)==1 else second
    monkeypatch.setattr(helper,'preflight',preflight)
    phrases=[]
    monkeypatch.setattr(helper,'confirm',lambda message,phrase:phrases.append(phrase))
    monkeypatch.setattr(helper.sys.stdin,'isatty',lambda:True)
    monkeypatch.setattr(helper.sys.stdout,'isatty',lambda:True)
    monkeypatch.setattr(helper.getpass,'getpass',lambda prompt:'SYNTHETIC_ONLY')
    class Credential:
        def __init__(self,value):assert value=='SYNTHETIC_ONLY'
        def resolve(self,provider):return None
        def clear(self):cleared.append(True)
    monkeypatch.setattr(helper,'ASAOperatorCredential',Credential)
    answers=iter(['5000','4990'])
    monkeypatch.setattr('builtins.input',lambda prompt:next(answers))
    @contextmanager
    def readonly(*args):yield SimpleNamespace(scalar=lambda q:datetime(2026,10,26,1,tzinfo=UTC))
    monkeypatch.setattr(helper,'readonly',readonly)
    monkeypatch.setattr(helper,'provision_window',lambda *args:pytest.fail('Stale stop review provisioned a window'))
    with pytest.raises(helper.Stop,match='revision changed'):helper.prepare(None,None,SimpleNamespace())
    assert 'REAUTHORIZE ASA '+str(first) in phrases and cleared==[True]
