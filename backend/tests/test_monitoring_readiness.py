"""Fixed previews reuse policy/rendering but can never dispatch or persist."""
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from backend.app.main import create_app
from backend.app.real_checks.monitoring_policy import Scenario,simulate
from backend.app.real_checks.monitoring_readiness import IntervalInput


def test_fictional_fairness_shares_only_one_exact_context_and_schedules_no_jobs():
    plan=simulate()
    assert [i.owner for i in plan.items]==['Owner A','Owner B','Owner C']
    assert [i.outcome for i in plan.items]==['WOULD_CHECK','SHARED_CHECK','WOULD_CHECK']
    assert plan.planned_checks==2 and plan.clock.year==2000
    assert all(i.next_candidate_at>plan.clock for i in plan.items)
    assert plan.dispatch_allowed is plan.creates_jobs is plan.external_delivery_enabled is False
    assert '[SIMULATED]' in plan.email_subject and 'SIMULATED' in plan.telegram_body
    assert 'preview@example.invalid' not in plan.email_body  # recipient is not embedded


@pytest.mark.parametrize('scenario',list(Scenario)[1:])
def test_refusal_previews_never_schedule_retry_or_refund(scenario):
    plan=simulate(scenario)
    assert plan.planned_checks==0
    assert all(i.outcome=='BLOCKED' and i.next_candidate_at is None for i in plan.items)
    assert not plan.dispatch_allowed and not plan.creates_jobs
    if scenario==Scenario.UNCERTAIN_BILLING:
        assert all('no refund or retry' in i.reason for i in plan.items)


def test_simulation_and_interval_reject_untrusted_shapes():
    with pytest.raises(ValueError):simulate('READY')
    for body in ({'interval_seconds':True},{'interval_seconds':'900'},{'interval_seconds':59},
                 {'interval_seconds':900,'paused':False}):
        with pytest.raises(ValidationError):IntervalInput.model_validate(body)


def test_monitoring_routes_are_absent_from_default_application_and_openapi():
    app=create_app()
    assert not any('/monitoring-private' in getattr(r,'path','') for r in app.routes)
    with TestClient(app,base_url='https://localhost:8445') as c:
        assert c.get('/api/monitoring-private/simulation').status_code==404
        assert not any('/monitoring-private' in path for path in c.get('/openapi.json').json()['paths'])
