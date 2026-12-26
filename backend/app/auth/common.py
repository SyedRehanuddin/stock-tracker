"""Passwords that everybody tries first. A new one of these is refused; old ones keep working.

A list of millions would not fit this small server, so the usual patterns are recognised instead:
runs of keys, repeated pieces, and one or two well-known words with numbers or signs around them.
"""
import re

ROWS = ('01234567890', 'abcdefghijklmnopqrstuvwxyz', 'qwertyuiop', 'asdfghjkl', 'zxcvbnm', '1qaz2wsx3edc4rfv5tgb', '1q2w3e4r5t6y7u8i9o0p', 'qazwsxedcrfv', 'q1w2e3r4t5y6')
RUNS = (*ROWS, *(row[::-1] for row in ROWS))
WORDS = ('password', 'passwort', 'passcode', 'pass', 'letmein', 'welcome', 'iloveyou', 'loveyou', 'love', 'admin', 'administrator', 'root', 'user', 'guest',
         'login', 'master', 'secret', 'changeme', 'default', 'test', 'testing', 'hello', 'qwerty', 'qwertyuiop', 'azerty', 'football', 'baseball', 'basketball',
         'cricket', 'monkey', 'dragon', 'sunshine', 'princess', 'shadow', 'superman', 'batman', 'spiderman', 'pokemon', 'starwars', 'computer', 'internet',
         'samsung', 'google', 'facebook', 'instagram', 'whatsapp', 'youtube', 'amazon', 'flipkart', 'buyyet', 'india', 'indian', 'bharat', 'krishna', 'ganesh',
         'michael', 'jordan', 'jennifer', 'charlie', 'liverpool', 'chelsea', 'arsenal', 'trustno', 'whatever', 'freedom', 'forever', 'family', 'my', 'the', 'is')
KNOWN = re.compile('(?:' + '|'.join(sorted(WORDS, key=len, reverse=True)) + '){1,3}')
SIGNS = str.maketrans('@$!013457', 'asioieast')


def loose(text):
    """How many characters are left when runs of three or more keys, or of one character, are taken out."""
    at = left = 0
    while at < len(text):
        end = at + 3
        while end <= len(text) and (len(set(text[at:end])) == 1 or any(text[at:end] in run for run in RUNS)):
            end += 1
        if end > at + 3:
            at = end - 1
        else:
            at, left = at + 1, left + 1
    return left


def is_common(password):
    text = ''.join(password.casefold().split())
    if loose(text) <= 2 or re.fullmatch(r'(.{1,5}?)\1{2,}.{0,3}', text, re.S):
        return True
    words = re.sub(r'^[^a-z]+|[^a-z]+$', '', text)  # Without the numbers and signs around them
    return any(KNOWN.fullmatch(re.sub('[^a-z]', '', word)) for word in (words, words.translate(SIGNS)) if word)
