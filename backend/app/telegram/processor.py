"""One-attempt local Telegram runner with durable leases and disconnected sink calls."""
from ..database.session import build_engine,build_session_factory,session_scope
from ..database.safety import assert_permissions
from .proof import require_test_target
from ..notification_delivery.service import LeaseService
from ..notification_delivery.runner import run,require_sink


class TelegramProcessingError(RuntimeError):pass


class LocalTelegramProcessor:
    def __init__(self,target,sink,*,limit=20):
        if type(limit) is not int or not 1<=limit<=100:raise ValueError('Test batch must be 1 to 100.')
        self.target=target;self.sink=sink;self.limit=limit

    def _process(self):
        result=run(LeaseService(self.target,engine_factory=build_engine),'TELEGRAM',self.sink,self.limit)
        result.pop('retried')
        return result

    def run(self):
        try:
            require_test_target(self.target);require_sink('TELEGRAM',self.sink)
            return self._process()
        except Exception:
            raise TelegramProcessingError('Local test transaction not confirmed; private details withheld. Inspect durable state before retry.') from None
