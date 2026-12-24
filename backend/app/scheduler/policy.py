"""Shared Python/SQL fairness ordering and conservative timing policy."""
from datetime import UTC,timedelta


def priority(turn,due,user_id,subscription_id):
    return turn,due,user_id,subscription_id


def next_due(completed,interval):
    if completed.utcoffset() is None or type(interval) is not int or not 1<=interval<=2147483647:
        raise ValueError('Aware time and positive bounded subscription interval required.')
    return completed.astimezone(UTC)+timedelta(seconds=interval)


def backoff_seconds(failures):
    if type(failures) is not int or failures<1:raise ValueError('Positive failure count required.')
    return min(900,30*2**min(failures-1,5))
