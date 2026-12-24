"""Explicit local-sink runner over short durable claim/begin/ack transactions."""
from dataclasses import dataclass,asdict
from ..database.models import EmailTestAttempt
from ..database.session import build_engine,build_session_factory,session_scope
from ..database.safety import assert_permissions
from ..observations.execution import validate_target
from .transport import LocalEmailSink
from ..notification_delivery.service import LeaseService
from ..notification_delivery.runner import run,require_sink


class EmailProcessingError(RuntimeError):
    """Static operator boundary; no contact, credentials or raw transport/driver detail."""


@dataclass
class TestCycleResult:
    considered: int=0
    attempted: int=0
    accepted: int=0
    retried: int=0
    failed: int=0
    suppressed: int=0
    externally_delivered: int=0

    def as_dict(self):return asdict(self)


def record_attempt(session,job,number,now,outcome):
    session.add(EmailTestAttempt(outbox_id=job.id,attempt_number=number,attempted_at=now,
        outcome='TEST_'+outcome.value,simulated=True))
    session.flush()


class LocalEmailProcessor:
    def __init__(self,target,sink,*,limit=20,clock=None):
        if type(limit) is not int or not 1<=limit<=100:raise ValueError('Test batch must be 1 to 100.')
        self.target=target;self.sink=sink;self.limit=limit;self.clock=clock

    def _process(self):
        service=LeaseService(self.target,clock=self.clock,engine_factory=build_engine)
        return TestCycleResult(**run(service,'EMAIL',self.sink,self.limit))

    def run(self):
        try:
            validate_target(self.target)
            if self.target.name!='test' or self.target.database!='stocktracker_v2_test':
                raise EmailProcessingError('Only the isolated test database is permitted.')
            require_sink('EMAIL',self.sink)
            return self._process()
        except EmailProcessingError:raise
        except Exception:
            raise EmailProcessingError('Local test transaction not confirmed; private details withheld. Inspect durable state before retry.') from None
