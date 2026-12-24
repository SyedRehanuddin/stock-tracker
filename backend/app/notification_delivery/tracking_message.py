"""Plain-text synthetic tracking messages. No recipient verification or sending here."""
from dataclasses import dataclass
from datetime import datetime,UTC
from decimal import Decimal
import re
from ..email_delivery.policy import contact_digest
from ..telegram.contracts import FictionalRecipient


@dataclass(frozen=True,repr=False)
class TrackingMessage:
    recipient:object
    channel:str
    kind:str
    asin:str
    provider:str
    pin:str|None
    previous:Decimal|None
    current:Decimal|None
    target:Decimal|None
    occurred_at:datetime
    attempt_key:str
    subject:str
    body:str


def money(value):
    if value is None:return 'Price not available'
    if (type(value) is not Decimal or not value.is_finite() or not 0<=value<=Decimal('1000000000000')
            or value*1000000!=(value*1000000).to_integral_value()):raise ValueError('Valid exact INR evidence required')
    # Insignificant trailing zeros must not expand an otherwise bounded amount
    # into an arbitrarily large message (including Decimal('0E-1000000')).
    return 'INR '+format(value,f',.{max(2,-value.normalize().as_tuple().exponent)}f')


def render(*,recipient,channel,kind,asin,provider,pin,previous,current,target,occurred_at,attempt_key):
    if channel=='EMAIL':
        contact_digest(recipient)
        if not recipient.endswith('@example.invalid'):raise ValueError('Only fictional test recipients supported')
    elif channel!='TELEGRAM' or type(recipient) is not FictionalRecipient:raise ValueError('Only fictional test recipients supported')
    if (kind not in {'TARGET_PRICE','RESTOCK'} or not isinstance(asin,str) or not re.fullmatch('[A-Z0-9]{10}',asin)
            or provider not in {'clair','amazon-scraper-api'} or (provider=='clair' and (not isinstance(pin,str) or not re.fullmatch('[1-9][0-9]{5}',pin)))
            or (provider=='amazon-scraper-api' and pin is not None)
            or not isinstance(occurred_at,datetime) or occurred_at.utcoffset() is None
            or not isinstance(attempt_key,str) or not re.fullmatch('[A-Za-z0-9:-]{1,100}',attempt_key)):
        raise ValueError('Validated tracking context and receipt timestamp required')
    current_text=money(current);previous_text=money(previous);target_text=money(target)
    if kind=='TARGET_PRICE' and (current is None or previous is None or target is None or not previous>target>=current):
        raise ValueError('A confirmed comparable target crossing is required')
    title='Target price crossed' if kind=='TARGET_PRICE' else 'Confirmed restock'
    context='PIN '+pin if pin else 'GENERAL; delivery location unverified'
    body=('TEST / OFFLINE FIXTURE — not sent\n'+title+'\nAmazon India ASIN '+asin+'\nProvider '+provider+' · '+context+
          '\nSaved check '+occurred_at.astimezone(UTC).isoformat()+'\n'+current_text+
          ('\nPrevious '+previous_text+'\nTarget '+target_text if kind=='TARGET_PRICE' else '\nUNAVAILABLE → AVAILABLE')+
          '\nSynthetic evidence only. Not a genuine Amazon alert or delivered notification.\n')
    return TrackingMessage(recipient,channel,kind,asin,provider,pin,previous,current,target,occurred_at,attempt_key,
        '[TEST] StockTracker · '+title,body)


def validate(message):
    if type(message) is not TrackingMessage:raise ValueError('A typed offline tracking message is required')
    fields={name:getattr(message,name) for name in ('recipient','channel','kind','asin','provider','pin','previous','current','target','occurred_at','attempt_key')}
    if render(**fields)!=message:raise ValueError('Tracking message content changed')
