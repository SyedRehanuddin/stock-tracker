"""Explicit isolated local-simulation operations; no public or real delivery path."""
import argparse
import json
import sys
from ..observations.config import ROOT,operator_target
from ..email_delivery.transport import LocalEmailSink,TransportOutcome
from ..telegram.transport import LocalTelegramSink,TestOutcome
from .contracts import validate_lease_seconds
from .service import LeaseService,bounded_limit
from .ops import inspect_work,plan_retention
from .runner import run


class SafeParser(argparse.ArgumentParser):
    def error(self,message):self.exit(2,'Invalid local simulation arguments; use --help.\n')


def integer(low,high):
    def parse(value):
        try:
            number=int(value)
            if not low<=number<=high:raise ValueError()
            return number
        except (ValueError,TypeError):raise argparse.ArgumentTypeError('Bounded integer required.') from None
    return parse


def main(argv=None):
    parser=SafeParser(description='LOCAL TEST ONLY delivery claims, recovery and aggregate inspection; no network sender.')
    parser.add_argument('action',choices=('inspect','recover','retention','run'))
    parser.add_argument('--target',choices=('test',),required=True)
    parser.add_argument('--mode',choices=('local-sink',),required=True)
    parser.add_argument('--confirm-fictional-test-data',action='store_true',required=True)
    parser.add_argument('--channel',choices=('EMAIL','TELEGRAM'))
    parser.add_argument('--limit',type=integer(1,100),default=20)
    parser.add_argument('--lease-seconds',type=integer(5,300),default=30)
    parser.add_argument('--retention-days',type=integer(1,3650),default=30)
    parser.add_argument('--outcome',choices=('ACCEPTED','RETRYABLE_FAILURE','PERMANENT_FAILURE','AMBIGUOUS'),default='ACCEPTED')
    args=parser.parse_args(argv)
    if args.action=='run' and (args.channel is None or args.channel=='TELEGRAM' and args.outcome=='RETRYABLE_FAILURE'):
        parser.error('Explicit supported channel policy required.')
    try:
        service=LeaseService(operator_target('test',env_file=ROOT/'.env'),lease_seconds=args.lease_seconds)
        if args.action=='inspect':result=inspect_work(service,channel=args.channel)
        elif args.action=='retention':result=plan_retention(service,days=args.retention_days)
        elif args.action=='recover':result=service.recover(limit=args.limit,channel=args.channel)
        else:
            if args.channel=='EMAIL':sink=LocalEmailSink((TransportOutcome(args.outcome),))
            else:sink=LocalTelegramSink(({'ACCEPTED':TestOutcome.TEST_ACCEPTED,
                'PERMANENT_FAILURE':TestOutcome.TEST_FAILED,'AMBIGUOUS':TestOutcome.TEST_AMBIGUOUS}[args.outcome],))
            result=run(service,args.channel,sink,args.limit)
        print(json.dumps({'mode':'LOCAL_TEST_SINK','externally_delivered':0,**result},sort_keys=True))
        return 0
    except Exception:
        print('Local simulation operation not confirmed; private details withheld. Inspect durable state before retry.',file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
