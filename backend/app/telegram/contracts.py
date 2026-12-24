"""Pure identities and challenge contracts. No provider authentication is invented."""
from dataclasses import dataclass
import hashlib
import re
import secrets

MAX_ID=2**52-1


def valid_id(value):
    if type(value) is not int or not 1<=value<=MAX_ID:
        raise ValueError('A positive bounded integer identity is required.')


@dataclass(frozen=True,repr=False)
class TelegramUserId:
    value: int
    def __post_init__(self):valid_id(self.value)


@dataclass(frozen=True,repr=False)
class PrivateChatId:
    value: int
    def __post_init__(self):valid_id(self.value)


@dataclass(frozen=True,repr=False)
class FictionalRecipient:
    user: str
    chat: str
    def __post_init__(self):
        for prefix,value in [('TEST_USER_',self.user),('TEST_CHAT_',self.chat)]:
            if not isinstance(value,str) or not re.fullmatch(prefix+r'[1-9][0-9]{0,15}',value):
                raise ValueError('Only reserved fictional private-chat identities are supported.')
            valid_id(int(value[len(prefix):]))


def new_challenge():return secrets.token_urlsafe(32)


def challenge_digest(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}',value):
        raise ValueError('Invalid link challenge.')
    return hashlib.sha256(value.encode('ascii')).hexdigest()
