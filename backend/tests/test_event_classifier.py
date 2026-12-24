"""Conservative adjacent saved evidence classification, all state combinations."""
from dataclasses import replace
from datetime import UTC,datetime
from itertools import product
from uuid import uuid4
import pytest
from backend.app.providers.models import Availability,ErrorCode


def evidence(state,sequence=1,**changes):
    from backend.app.events.types import ObservationEvidence
    return ObservationEvidence(product_id=changes.pop('product_id',uuid4()),id=uuid4(),sequence=sequence,
        availability=state,observed_at=None if state==Availability.UNKNOWN else datetime(2026,10,17,tzinfo=UTC),
        error_code=ErrorCode.UNKNOWN_AVAILABILITY if state==Availability.UNKNOWN else None,simulated=True,**changes)


@pytest.mark.parametrize('before,after',list(product(Availability,repeat=2)))
def test_every_adjacent_state_pair(before,after):
    from backend.app.events.classifier import classify
    previous=evidence(before);current=evidence(after,2,product_id=previous.product_id)
    result=classify(previous,current)
    assert (result is not None)==(before==Availability.UNAVAILABLE and after==Availability.AVAILABLE)
    if result is not None:assert result.value=='RESTOCK'


@pytest.mark.parametrize('state',list(Availability))
def test_initial_observation_is_only_a_baseline(state):
    from backend.app.events.classifier import classify
    assert classify(None,evidence(state)) is None


@pytest.mark.parametrize('states,expected',[
    ('UAA',1),('U?A',0),('?UA',1),('AUA',1),('UAUA',2),('AAA',0),('UUUA',1)])
def test_repeated_real_transitions_and_unknown_gaps(states,expected):
    from backend.app.events.classifier import classify
    mapping={'U':Availability.UNAVAILABLE,'A':Availability.AVAILABLE,'?':Availability.UNKNOWN}
    product_id=uuid4();previous=None;count=0
    for sequence,state in enumerate(states,1):
        current=evidence(mapping[state],sequence,product_id=product_id)
        count+=classify(previous,current) is not None;previous=current
    assert count==expected


@pytest.mark.parametrize('change',[{'product_id':uuid4()},{'sequence':3},{'simulated':False},
    {'provider_id':'other-provider'},{'error_code':ErrorCode.TEMPORARY_FAILURE},{'observed_at':None}])
def test_product_context_gap_and_unconfirmed_evidence_are_never_inferred(change):
    from backend.app.events.classifier import classify
    previous=evidence(Availability.UNAVAILABLE)
    current=evidence(Availability.AVAILABLE,2,product_id=previous.product_id)
    # A different canonical Product UUID also represents a different offer context.
    assert classify(previous,replace(current,**change)) is None
    assert classify(replace(previous,**change),current) is None


def test_classifier_is_pure_and_does_not_invent_price_or_event_identity():
    from backend.app.events.classifier import classify
    previous=evidence(Availability.UNAVAILABLE);current=evidence(Availability.AVAILABLE,2,product_id=previous.product_id)
    assert classify(previous,current)==classify(previous,current)
    assert not hasattr(classify(previous,current),'price')
