"""Guarded synthetic persistence only. Never edits historical ASA/Clair evidence."""
from dataclasses import replace
from types import SimpleNamespace
import pytest
from sqlalchemy import select,func
from sqlalchemy.orm import Session

from backend.app.database import models as db
from backend.app.quotas.models import ProviderQuotaReservation as R
from backend.app.real_checks.models import RealCheckJob as J
from backend.tests.integration.test_asa_native_postgresql import asa,raw,run
from backend.tests.integration.test_amazon_onboarding_postgresql import amazon
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_recurring_checks_postgresql import local_database_only,attempts

pytestmark=pytest.mark.db_integration


@pytest.mark.parametrize('case,reason,billing',[
    ('cost','HEADERS:COST_MISSING','UNCERTAIN'),('type','HEADERS:CONTENT_TYPE','UNCERTAIN'),
    ('encoding','HEADERS:CONTENT_ENCODING','UNCERTAIN'),('size','BODY:LIMIT','UNCERTAIN'),
    ('json','DECODE:INVALID_JSON','CHARGED'),('identity','MAPPING:INVALID_EVIDENCE','CHARGED'),
    ('echo','VALIDATION:CREDENTIAL_ECHO','CHARGED'),
])
def test_sanitized_rejection_is_saved_with_correct_billing_and_no_alerts(asa,case,reason,billing,capsys):
    from tools import asa_first_request as helper
    w=asa;job=w.approve();w.consent(job);claim=w.jobs.claim_one_shot(job)
    response=raw(w,cost=None) if case=='cost' else raw(w)
    if case=='type':response=replace(response,content_type='text/html')
    elif case=='encoding':response=replace(response,content_encoding='gzip')
    elif case=='size':response=replace(response,body=b'x'*(512*1024+1))
    elif case=='json':response=replace(response,body=b'{bad')
    elif case=='identity':response=raw(w,asin='B0DRD8D59Z')
    elif case=='echo':response=raw(w,title='OFFLINE_ASA_FIXTURE')
    assert run(w,claim,response).status=='PERSISTED'
    row=attempts(w)[0]
    assert row.availability=='UNKNOWN' and row.price_amount is None and row.source_product_name is None
    assert row.error_details=='ASA_RESPONSE:'+reason and 'OFFLINE_ASA_FIXTURE' not in row.error_details
    with Session(w.databases.application) as s:
        debit=s.scalar(select(R).where(R.request_id==claim.request_id))
        assert debit.state==billing and debit.units==5
        assert s.get(J,job).state==('RECONCILE' if billing=='UNCERTAIN' else 'COMPLETED')
        assert s.get(J,job).source_origin=='OFFLINE_FIXTURE'
        assert s.get(db.UserSubscription,w.sub).status=='PAUSED'
        assert s.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert s.scalar(select(func.count()).select_from(db.StockEvent))==0
    helper.inspect(w.databases.app_target,SimpleNamespace(job=job))
    output=capsys.readouterr().out
    assert 'Response rejection: ASA_RESPONSE:'+reason in output
    assert 'OFFLINE_ASA_FIXTURE' not in output


def test_unrelated_long_header_preserves_validated_stock_and_five_credit_charge(asa):
    w=asa;job=w.approve();w.consent(job);claim=w.jobs.claim_one_shot(job)
    response=replace(raw(w),headers=(('Asa-Cost','5'),('X-Other','x'*768)))
    assert run(w,claim,response).status=='PERSISTED'
    row=attempts(w)[0]
    assert row.availability=='AVAILABLE' and row.error_details is None
    assert w.quota.ledger.reserve('amazon-scraper-api',claim.request_id).state=='CHARGED'


def test_untrusted_error_message_is_replaced_not_persisted(asa,monkeypatch,capsys):
    from backend.app.real_checks import asa_execution as execution
    from backend.app.providers import ProviderError
    from tools import asa_first_request as helper
    w=asa;job=w.approve();w.consent(job);claim=w.jobs.claim_one_shot(job);original=execution.unknown_result
    def malicious(*args,**kwargs):
        result=original(*args,**kwargs)
        return replace(result,error=ProviderError(result.error.code,'https://private.invalid/?api_key=FICTIONAL_SECRET'))
    monkeypatch.setattr(execution,'unknown_result',malicious)
    assert run(w,claim,raw(w,cost=None)).status=='PERSISTED'
    assert attempts(w)[0].error_details=='No confirmed availability from provider evidence.'
    helper.inspect(w.databases.app_target,SimpleNamespace(job=job))
    output=capsys.readouterr().out
    assert 'Response rejection: NOT_RETAINED' in output and 'FICTIONAL_SECRET' not in output
