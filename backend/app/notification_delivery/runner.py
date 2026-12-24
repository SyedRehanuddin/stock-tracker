"""Disconnected exact-local-sink execution between durable begin and acknowledgment."""
from datetime import UTC,datetime
from ..email_delivery.transport import LocalEmailSink,TransportResult
from ..telegram.transport import LocalTelegramSink,TestResult,TestOutcome
from .contracts import Outcome,DeliveryFailure,utc_instant


def require_sink(channel,sink):
    from .offline_adapters import OfflineSMTP,OfflineTelegram
    if (channel=='EMAIL' and type(sink) is OfflineSMTP) or (channel=='TELEGRAM' and type(sink) is OfflineTelegram):return
    expected=LocalEmailSink if channel=='EMAIL' else LocalTelegramSink if channel=='TELEGRAM' else None
    if expected is None or type(sink) is not expected:
        raise DeliveryFailure('Only the exact approved local test sink is supported.')


def submit(channel,sink,message):
    try:
        result=sink.submit(message)
        if channel=='EMAIL':
            if type(result) is not TransportResult:raise ValueError()
            return Outcome(result.outcome.value)
        if type(result) is not TestResult:raise ValueError()
        return {TestOutcome.TEST_ACCEPTED:Outcome.ACCEPTED,TestOutcome.TEST_FAILED:Outcome.PERMANENT_FAILURE,
            TestOutcome.TEST_AMBIGUOUS:Outcome.AMBIGUOUS}[result.outcome]
    except Exception:return Outcome.AMBIGUOUS


def run(service,channel,sink,limit):
    require_sink(channel,sink)
    result={'considered':0,'attempted':0,'accepted':0,'retried':0,'failed':0,'suppressed':0,'externally_delivered':0}
    from .offline_adapters import OfflineSMTP,OfflineTelegram
    tickets=service.claim(channel,limit=limit,tracking=type(sink) in {OfflineSMTP,OfflineTelegram})
    result.update(service.last_claim_stats)
    for ticket in tickets:
        dispatch=service.begin(ticket)
        if dispatch is None:
            result['suppressed']+=1;continue
        # begin() has committed and disposed its connection before returning this message.
        now=utc_instant(service.clock() if service.clock is not None else datetime.now(UTC))
        if now>=ticket.expires_at:
            # A suspended worker must not enter the sink on an already expired ticket.
            # The durable start remains conservative ambiguity, even if this worker skipped I/O.
            service.acknowledge(ticket,Outcome.AMBIGUOUS);result['failed']+=1;continue
        outcome=submit(channel,sink,dispatch.message)
        result['attempted']+=1
        receipt=service.acknowledge(ticket,outcome)
        if receipt['status'] in {'ACKNOWLEDGED','DUPLICATE'} and receipt['state']=='TEST_ACCEPTED':result['accepted']+=1
        elif receipt['status'] in {'ACKNOWLEDGED','DUPLICATE'} and receipt['state']=='RETRY':result['retried']+=1
        elif receipt['state']=='CANCELED':result['suppressed']+=1
        else:result['failed']+=1
    return result
