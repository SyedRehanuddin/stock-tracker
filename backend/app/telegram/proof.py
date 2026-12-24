"""Trusted-proof seam with ONLY an explicit isolated fictional source today.

This Python capability is not provider authentication. No HTTP/JSON route constructs
it. Future real bot authentication and real recipient contracts are unavailable.
"""
from dataclasses import dataclass,field
from datetime import UTC,datetime,timedelta
from uuid import UUID,uuid4
from sqlalchemy import select,func,or_,text
from ..database.models import User,TelegramLinkChallenge,TelegramBinding
from ..database.safety import assert_permissions
from ..database.session import build_engine,build_session_factory,session_scope
from ..notifications.coordination import coordinate
from ..observations.execution import validate_target
from .contracts import FictionalRecipient,challenge_digest
from .service import active_binding,cancel_pending

_TEST_SEAL=object()


class TestProofError(RuntimeError):
    __test__=False


def require_test_target(target):
    validate_target(target)
    if target.name!='test' or target.database!='stocktracker_v2_test':
        raise TestProofError('Only the dedicated isolated test target is supported.')


@dataclass(frozen=True,repr=False)
class _TestUpdate:
    account_id: UUID
    challenge: str
    recipient: FictionalRecipient
    occurred_at: datetime
    update_id: UUID
    chat_type: str
    forwarded: bool
    seal: object=field(repr=False)
    provenance: str=field(default='TEST_ONLY',init=False)


def consume_in_session(session,proof):
    if type(proof) is not _TestUpdate or proof.seal is not _TEST_SEAL or proof.provenance!='TEST_ONLY':
        raise TestProofError('A sealed fictional update is required; no JSON proof is accepted.')
    identity=session.execute(text('SELECT current_database(),current_user,session_user')).one()
    if tuple(identity)!=('stocktracker_v2_test','stocktracker_app','stocktracker_app'):
        raise TestProofError('Fictional proof mutation requires the authenticated isolated test identity.')
    coordinate(session)
    owner=session.scalar(select(TelegramLinkChallenge.user_id).where(TelegramLinkChallenge.digest==challenge_digest(proof.challenge)))
    if owner is None or owner!=proof.account_id:return 'REJECTED'
    user=session.scalar(select(User).where(User.id==owner).with_for_update())
    challenge=session.get(TelegramLinkChallenge,owner,populate_existing=True)
    now=session.scalar(select(func.clock_timestamp()))
    if challenge.state!='PENDING':return 'REJECTED'
    valid=(user.status=='ACTIVE' and challenge.expires_at>now and proof.chat_type=='private' and not proof.forwarded
        and isinstance(proof.occurred_at,datetime) and proof.occurred_at.utcoffset() is not None
        and challenge.created_at<=proof.occurred_at<=now and now-proof.occurred_at<=timedelta(minutes=2))
    conflict=session.scalar(select(TelegramBinding.id).where(or_(TelegramBinding.proof_update_id==proof.update_id,
        (TelegramBinding.revoked_at.is_(None)) & (TelegramBinding.user_id!=owner) &
        or_(TelegramBinding.private_chat==proof.recipient.chat,TelegramBinding.telegram_user==proof.recipient.user))))
    if not valid or conflict is not None:
        challenge.state='FAILED';return 'REJECTED'
    old=active_binding(session,owner)
    if old is not None:old.revoked_at=now
    cancel_pending(session,owner)
    session.flush()  # Revoke partial unique identities before inserting replacement.
    session.add(TelegramBinding(user_id=owner,telegram_user=proof.recipient.user,private_chat=proof.recipient.chat,
        chat_type='private',provenance='TEST_ONLY',proof_update_id=proof.update_id,verified_at=now))
    challenge.state='CONSUMED';session.flush()
    return 'TEST_ONLY_LINKED'


class IsolatedTestUpdateSource:
    def __init__(self,target):require_test_target(target);self.target=target

    def issue(self,*,account_id,challenge,recipient,occurred_at=None,chat_type='private',forwarded=False):
        require_test_target(self.target)
        if type(account_id) is not UUID or type(recipient) is not FictionalRecipient or type(forwarded) is not bool:
            raise TestProofError('Only explicit fictional update contracts are supported.')
        challenge_digest(challenge)
        return _TestUpdate(account_id,challenge,recipient,datetime.now(UTC) if occurred_at is None else occurred_at,
            uuid4(),chat_type,forwarded,_TEST_SEAL)

    def consume(self,proof):
        require_test_target(self.target)
        if type(proof) is not _TestUpdate or proof.seal is not _TEST_SEAL or proof.provenance!='TEST_ONLY':
            raise TestProofError('A sealed fictional update is required; no JSON proof is accepted.')
        engine=None
        try:
            engine=build_engine(self.target.settings)
            with engine.begin() as connection:
                assert_permissions(connection,self.target)
                with session_scope(build_session_factory(connection)) as session:result=consume_in_session(session,proof)
            return result
        except Exception:
            raise TestProofError('Test proof transaction not confirmed; private details withheld. Inspect durable state before retry.') from None
        finally:
            if engine is not None:
                try:engine.dispose()
                except Exception:raise TestProofError('Local test cleanup uncertain; private details withheld. Inspect durable state before retry.') from None
