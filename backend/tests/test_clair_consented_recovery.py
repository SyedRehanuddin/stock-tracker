"""Offline contracts and deadline display; no credentials or database targets."""
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from backend.tests.test_clair_one_shot import approval
from backend.tests.test_clair_one_shot_recovery import helper_review


def test_consented_abandonment_is_distinct_explicit_typed_review():
    from backend.app.real_checks import one_shot
    review = one_shot.ConsentedAbandonmentReview(uuid4(), uuid4())
    assert replace(approval(), consented_abandonment=review).canceled_predecessor_id is None
    with pytest.raises(ValueError):
        replace(approval(), consented_abandonment=review, canceled_predecessor_id=uuid4())
    with pytest.raises(ValueError):
        one_shot.ConsentedAbandonmentReview(review.first_job_id, review.first_job_id)
    with pytest.raises(ValueError):
        replace(approval(), consented_abandonment='unreviewed')


@pytest.mark.parametrize('offset_us,allowed', [(1, True), (0, True), (-1, False)])
def test_deadline_display_uses_database_clock_and_preserves_exact_cutoff(helper_review, capsys, monkeypatch, offset_us, allowed):
    from contextlib import contextmanager
    from types import SimpleNamespace
    r = helper_review
    r.job.state = 'READY'
    r.auth.consented_at = r.now - timedelta(seconds=1)
    r.auth.expires_at = r.now + timedelta(seconds=90, microseconds=offset_us)
    original = r.helper.readonly
    @contextmanager
    def readonly(target):
        with original(target) as session:
            yield SimpleNamespace(scalar=session.scalar, get=lambda model, identity:
                r.job if model is r.helper.RealCheckJob else session.get(model, identity))
    monkeypatch.setattr(r.helper, 'readonly', readonly)
    if allowed:
        assert r.helper.show_claim_deadline(None, r.job.id) == (r.auth.expires_at, r.now)
    else:
        with pytest.raises(r.helper.Stop, match='deadline'):
            r.helper.show_claim_deadline(None, r.job.id)
    output = capsys.readouterr().out
    assert 'Latest claim-start UTC:' in output and 'IST:' in output
    assert 'Remaining until claim cutoff' in output


def test_helper_requires_separate_review_and_forwards_both_predecessors(helper_review, monkeypatch):
    from backend.app.real_checks.one_shot import ConsentedAbandonmentReview
    r=helper_review
    review=ConsentedAbandonmentReview(uuid4(),r.job.id)
    monkeypatch.setattr(r.helper,'preflight',lambda *a:(r.now,review,r.control.revision))
    monkeypatch.delenv(r.helper.KEY_NAME,raising=False)
    confirmations=[]
    monkeypatch.setattr(r.helper,'confirm',lambda message,phrase:confirmations.append(phrase))
    new_window,new_revision=uuid4(),uuid4()
    monkeypatch.setattr(r.helper,'provision_window',lambda *a:new_window)
    def approve(target,provider,value,*,expected_stopped_revision):
        assert expected_stopped_revision==r.control.revision
        return new_revision
    def authorize(target,value):
        assert value.consented_abandonment==review and value.canceled_predecessor_id is None
        assert value.window_id==new_window and value.approval_revision==new_revision
        raise r.helper.Stop('Synthetic authorization boundary')
    monkeypatch.setattr(r.helper,'approve_execution',approve)
    monkeypatch.setattr(r.helper,'authorize_one_shot',authorize)
    monkeypatch.setattr(r.helper,'stop_execution',lambda *a:confirmations.append('STOP'))
    with pytest.raises(r.helper.Stop,match='Synthetic authorization'):
        r.helper.prepare(None,None,r.args)
    assert confirmations==['FREE-ONLY','REVIEWED','ABANDON CONSENTED ONCE','REAUTHORIZE CLAIR','PROVISION ONE','STOP']


@pytest.mark.parametrize('expired_stage',['prekey','postkey','postconfirm'])
def test_human_delay_stops_before_executor_and_clears_only_synthetic_key(helper_review,monkeypatch,expired_stage):
    from contextlib import contextmanager
    from types import SimpleNamespace
    r=helper_review
    h=r.helper
    monkeypatch.setattr(h,'preflight',lambda *a:(r.now,None,None))
    monkeypatch.delenv(h.KEY_NAME,raising=False)
    calls=[]
    monkeypatch.setattr(h,'confirm',lambda message,phrase:calls.append(phrase))
    monkeypatch.setattr(h,'provision_window',lambda *a:uuid4())
    monkeypatch.setattr(h,'approve_execution',lambda *a,**k:uuid4())
    monkeypatch.setattr(h,'authorize_one_shot',lambda *a:r.job.id)
    monkeypatch.setattr('builtins.input',lambda *a:'')
    def hidden(*args):
        calls.append('SYNTHETIC_KEY')
        return 'FICTIONAL-OFFLINE-ONLY'
    monkeypatch.setattr(h.getpass,'getpass',hidden)
    monkeypatch.setattr(h,'stop_execution',lambda *a:calls.append('STOP'))
    def forbidden(*args):pytest.fail('Expired helper reached provider executor')
    monkeypatch.setattr(h,'ClairProviderExecutor',forbidden)
    r.auth.consented_at=r.now
    r.auth.expires_at=r.now+timedelta(seconds=300)
    r.job.state='READY'
    offsets={'prekey':[0,211],'postkey':[0,100,211],'postconfirm':[0,100,120,211]}[expired_stage]
    times=iter(r.now+timedelta(seconds=n) for n in offsets)
    @contextmanager
    def readonly(target):
        yield SimpleNamespace(scalar=lambda statement:next(times),get=lambda model,key:
            r.job if model is h.RealCheckJob else r.auth)
    monkeypatch.setattr(h,'readonly',readonly)
    with pytest.raises(h.Stop,match='deadline'):
        h.prepare(None,None,r.args)
    assert h.KEY_NAME not in h.os.environ and calls[-1]=='STOP'
    assert ('SYNTHETIC_KEY' in calls)==(expired_stage!='prekey')
    assert any(c.startswith('SEND ONE ') for c in calls)==(expired_stage=='postconfirm')
