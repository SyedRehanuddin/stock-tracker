"""Published response-cost evidence only, not a production/auth contract.

Official product/billing docs: https://amazonscraperapi.com/docs/endpoints/product
Native destination/authentication remain unconfigured. No request, secret, rate
limit increase, quota grant or automatic refund is authorized by these headers.
"""
import re

from .transport import HTTPResponse
from .response_diagnostics import ResponseRejection as Rejection


def confirmed_standard_cost(response):
    """Recognize exactly one canonical 5-credit success diagnostic, fail closed.

    Non-2xx is deliberately not refund proof. Provider claims about free errors
    cannot erase a previously committed uncertain debit. Account balances and
    throughput diagnostics remain separate from this per-request credit cost.
    """
    return standard_cost_rejection(response) is None


def standard_cost_rejection(response):
    """Keep global envelope bounds; per-value cost rules apply only to Asa-Cost."""
    if type(response) is not HTTPResponse or type(response.status) is not int or not 200<=response.status<=299:
        return Rejection.STATUS
    if type(response.headers) is not tuple or len(response.headers)>64:return Rejection.HEADER_LIMIT
    costs=[]
    total=0
    for pair in response.headers:
        if type(pair) is not tuple or len(pair)!=2:return Rejection.HEADER_FORMAT
        name,value=pair
        if (type(name) is not str or type(value) is not str
                or re.fullmatch(r'[A-Za-z][A-Za-z0-9-]{0,63}',name,flags=re.ASCII) is None):
            return Rejection.HEADER_FORMAT
        total+=len(name)+len(value)
        if total>8192:return Rejection.HEADER_LIMIT
        if any(not 32<=ord(c)<=126 for c in value):return Rejection.HEADER_FORMAT
        if name.lower()=='asa-cost':costs.append(value)
    if not costs:return Rejection.COST_MISSING
    if len(costs)!=1:return Rejection.COST_DUPLICATE
    return None if costs==['5'] else Rejection.COST_INVALID
