"""Public preference controls integrated with actual event-time/channel policies."""
import pytest
from sqlalchemy import select,update
from backend.app.database.models import User,TelegramBinding,NotificationOutbox,StockCheckAttempt,StockEvent
from backend.tests.integration.test_telegram_postgresql import (
    telegram_graph,email_graph,observations,watch,link,consent,restock,rows,tg_process)
from backend.tests.integration.test_email_postgresql import process
from backend.app.email_delivery.transport import LocalEmailSink
from backend.tests.integration.test_settings_postgresql import settings,tracking

pytestmark=pytest.mark.db_integration


def ready(w):
    assert link(w)=='TEST_ONLY_LINKED';consent(w)
    settings(w,telegram_enabled=True)


def change(w,a,mode,on=False):
    if mode=='individual':tracking(w,a,paused=not on)
    elif mode=='global':settings(w,paused=not on)
    else:settings(w,**{{'notifications':'notifications_enabled','email':'email_enabled','telegram':'telegram_enabled'}[mode]:on})


@pytest.mark.parametrize('mode',['global','individual','notifications','email','telegram'])
def test_public_controls_gate_fresh_recipient_selection_without_backfill(telegram_graph,mode):
    from backend.app.events.storage import record_restock
    from sqlalchemy.orm import Session
    w,a,b=telegram_graph;ready(w);change(w,a,mode);restock(w)
    own={r.channel for r in rows(w) if r.recipient_id==w.users[0]}
    assert own==({'INTERNAL','TELEGRAM'} if mode=='email' else {'INTERNAL','EMAIL'} if mode=='telegram' else set())
    assert {r.channel for r in rows(w) if r.recipient_id==w.users[1]}=={'INTERNAL','EMAIL'}
    saved={r.id for r in rows(w)};change(w,a,mode,on=True)
    with Session(w.databases.application) as session:
        attempts=session.scalars(select(StockCheckAttempt).order_by(StockCheckAttempt.mock_sequence)).all()
        assert record_restock(session,attempts[1],attempts[2]) is None;session.commit()
    assert {r.id for r in rows(w)}==saved
    assert len(rows(w,StockEvent))==1


@pytest.mark.parametrize('mode',['global','individual','notifications','email','telegram'])
def test_public_preference_changes_suppress_current_pending_work_without_rewriting_history(telegram_graph,mode):
    w,a,b=telegram_graph;ready(w);restock(w);saved={r.id for r in rows(w)}
    change(w,a,mode)
    internal=w.call('get','/api/notifications').json()['items']
    assert len(internal)==1 and internal[0]['state']=='PENDING'
    email=process(w,LocalEmailSink());telegram=tg_process(w)
    assert email.accepted==(2 if mode=='telegram' else 1)
    assert telegram['accepted']==(1 if mode=='email' else 0) and telegram['externally_delivered']==0
    assert all(r.delivered_at is None for r in rows(w))
    assert next(r for r in rows(w) if r.channel=='INTERNAL' and r.recipient_id==w.users[0]).state=='PENDING'
    change(w,a,mode,on=True)
    assert process(w,LocalEmailSink()).attempted==0 and tg_process(w)['attempted']==0
    assert {r.id for r in rows(w)}==saved


def test_enabling_preferences_does_not_create_missing_or_restore_revoked_channel_proof(telegram_graph):
    w,a,b=telegram_graph;ready(w)
    with w.databases.application.begin() as c:
        c.execute(update(User).where(User.id==w.users[0]).values(email_verified_at=None,email_verified_digest=None,
            email_consented_at=None,email_authorization_id=None))
    assert w.call('post','/api/telegram/link/revoke',json={}).status_code==200
    settings(w,email_enabled=False,telegram_enabled=False)
    settings(w,email_enabled=True,telegram_enabled=True)
    restock(w)
    assert {r.channel for r in rows(w) if r.recipient_id==w.users[0]}=={'INTERNAL'}
    with w.databases.application.connect() as c:
        assert c.execute(select(User.email_verified_at,User.email_authorization_id).where(User.id==w.users[0])).one()==(None,None)
        assert c.scalar(select(TelegramBinding.id).where(TelegramBinding.user_id==w.users[0],TelegramBinding.revoked_at.is_(None))) is None


def test_preference_patches_preserve_existing_authorization_and_accept_only_same_channel_contracts(telegram_graph):
    w,a,b=telegram_graph;ready(w)
    with w.databases.application.connect() as c:
        email_before=c.execute(select(User.email_verified_digest,User.email_verified_at,User.email_consented_at,User.email_authorization_id).where(User.id==w.users[0])).one()
        telegram_before=c.execute(select(TelegramBinding.id,TelegramBinding.authorization_id,TelegramBinding.consented_at).where(TelegramBinding.user_id==w.users[0])).one()
    for enabled in (False,True):settings(w,notifications_enabled=enabled,email_enabled=enabled,telegram_enabled=enabled,paused=not enabled)
    with w.databases.application.connect() as c:
        assert c.execute(select(User.email_verified_digest,User.email_verified_at,User.email_consented_at,User.email_authorization_id).where(User.id==w.users[0])).one()==email_before
        assert c.execute(select(TelegramBinding.id,TelegramBinding.authorization_id,TelegramBinding.consented_at).where(TelegramBinding.user_id==w.users[0])).one()==telegram_before
    restock(w)
    assert len(rows(w))==5 and tg_process(w)['accepted']==1 and process(w,LocalEmailSink()).accepted==2


def test_quick_temporary_pause_does_not_claim_consent_revocation_or_rewrite_saved_work(telegram_graph):
    w,a,b=telegram_graph;ready(w);restock(w)
    settings(w,paused=True);settings(w,paused=False)
    assert process(w,LocalEmailSink()).accepted==2 and tg_process(w)['accepted']==1
    assert all(r.state=='PENDING' for r in rows(w) if r.channel=='INTERNAL')
