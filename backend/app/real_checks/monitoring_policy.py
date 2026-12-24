"""Fixed fictional scheduling/message previews. No job, ledger or sink operations."""
from datetime import UTC,datetime,timedelta
from enum import StrEnum
from typing import Literal
from pydantic import AwareDatetime,Field
from ..tracking_reads.schemas import Contract
from ..scheduler.policy import priority,next_due
from ..email_delivery.template import render_restock as email_restock
from ..telegram.transport import render_restock as telegram_restock
from ..telegram.contracts import FictionalRecipient


class Scenario(StrEnum):
    READY='READY'
    PAUSED='PAUSED'
    BUDGET_EMPTY='BUDGET_EMPTY'
    UNCERTAIN_BILLING='UNCERTAIN_BILLING'
    EXPIRED_APPROVAL='EXPIRED_APPROVAL'
    CONCURRENT_CLAIM='CONCURRENT_CLAIM'
    EMERGENCY_STOP='EMERGENCY_STOP'


class PlannedCheck(Contract):
    owner: str
    product: str
    outcome: Literal['WOULD_CHECK','SHARED_CHECK','BLOCKED']
    reason: str
    next_candidate_at: AwareDatetime | None


class Simulation(Contract):
    synthetic: Literal[True]=True
    dispatch_allowed: Literal[False]=False
    creates_jobs: Literal[False]=False
    external_delivery_enabled: Literal[False]=False
    scenario: Scenario
    clock: AwareDatetime
    planned_checks: int=Field(ge=0,le=2)
    items: list[PlannedCheck]=Field(max_length=3)
    email_subject: str
    email_body: str
    telegram_body: str


def simulate(scenario=Scenario.READY):
    if type(scenario) is not Scenario:raise ValueError('A fixed fictional scenario is required')
    clock=datetime(2000,1,1,tzinfo=UTC)
    # Owner B shares A's exact fictional context; C is a separate product.
    rows=[(1,clock,'Owner B','Fictional shared product'),(0,clock,'Owner A','Fictional shared product'),
          (2,clock,'Owner C','Fictional second product')]
    rows.sort(key=lambda r:priority(r[0],r[1],r[2],r[3]))
    reasons={Scenario.PAUSED:'Monitoring paused',Scenario.BUDGET_EMPTY:'Free budget exhausted',
        Scenario.UNCERTAIN_BILLING:'Uncertain debit retained; no refund or retry',
        Scenario.EXPIRED_APPROVAL:'Approval expired; fresh review required',
        Scenario.CONCURRENT_CLAIM:'A worker already holds the lease',Scenario.EMERGENCY_STOP:'Emergency stop enabled'}
    seen=set();items=[];budget=10
    for _,_,owner,product in rows:
        if scenario!=Scenario.READY:
            items.append(PlannedCheck(owner=owner,product=product,outcome='BLOCKED',reason=reasons[scenario],next_candidate_at=None));continue
        shared=product in seen
        if not shared:
            assert budget>=5
            budget-=5;seen.add(product)
        items.append(PlannedCheck(owner=owner,product=product,outcome='SHARED_CHECK' if shared else 'WOULD_CHECK',
            reason='Same fictional context shares one check' if shared else 'Fair owner turn; synthetic free budget reserved once',
            next_candidate_at=next_due(clock+timedelta(seconds=1),900)))
    email=email_restock(recipient='preview@example.invalid',product_name='[SIMULATED] Fictional shared product',attempt_key='PREVIEW-ONLY')
    telegram=telegram_restock(FictionalRecipient('TEST_USER_1','TEST_CHAT_1'),'[SIMULATED] Fictional shared product','PREVIEW-ONLY')
    return Simulation(scenario=scenario,clock=clock,planned_checks=len(seen),items=items,
        email_subject=email.subject,email_body=email.body,telegram_body=telegram.body)
