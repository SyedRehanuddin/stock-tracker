"""Opt-in local test sink command, never a startup worker or external sender."""
import argparse
import json
import sys
from ..observations.config import ROOT,operator_target
from .processor import LocalEmailProcessor
from .transport import LocalEmailSink,TransportOutcome


class SafeParser(argparse.ArgumentParser):
    def error(self,message):self.exit(2,'Invalid local test arguments; use --help.\n')


def batch_size(value):
    try:
        number=int(value)
        if not 1<=number<=100:raise ValueError()
        return number
    except ValueError:raise argparse.ArgumentTypeError('Test limit must be 1 to 100.') from None


def main(argv=None):
    parser=SafeParser(description='LOCAL TEST ONLY: simulated email sink, no SMTP or external delivery.')
    parser.add_argument('--target',choices=('test',),required=True)
    parser.add_argument('--mode',choices=('local-sink',),required=True)
    parser.add_argument('--confirm-fictional-test-data',action='store_true',required=True)
    parser.add_argument('--limit',type=batch_size,default=20)
    parser.add_argument('--outcome',choices=('ACCEPTED','RETRYABLE_FAILURE','PERMANENT_FAILURE'),default='ACCEPTED')
    args=parser.parse_args(argv)
    try:
        target=operator_target('test',env_file=ROOT/'.env')
        result=LocalEmailProcessor(target,LocalEmailSink((TransportOutcome(args.outcome),)),limit=args.limit).run()
        print(json.dumps({'mode':'LOCAL_TEST_SINK',**result.as_dict()}))
        return 0
    except Exception:
        print('Local sink test not confirmed; private details withheld. Inspect durable state before retry.',file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
