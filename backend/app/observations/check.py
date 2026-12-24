"""Run deliberate offline mock checks; explicit restricted local target only."""
import argparse
import sys
from ..providers.models import ProductIdentity,OfferContext
from .config import ROOT,operator_target
from .execution import MockCheckExecutor,CheckExecutionError


class SafeParser(argparse.ArgumentParser):
    def error(self,message):self.exit(2,'Invalid operator arguments; use --help.\n')


def count_value(value):
    try:
        count=int(value)
        if not 1<=count<=10:raise ValueError
        return count
    except ValueError:raise argparse.ArgumentTypeError('Count must be 1 to 10.') from None


def main(argv=None):
    parser=SafeParser(description='SIMULATED offline checks for an existing tracked mock product; no live calls or notifications.')
    parser.add_argument('--target',choices=('dev','test'),required=True)
    parser.add_argument('--product-id',required=True)
    parser.add_argument('--count',type=count_value,default=1)
    args=parser.parse_args(argv)
    try:
        target=operator_target(args.target,env_file=ROOT/'.env')
        executor=MockCheckExecutor(target)
        for _ in range(args.count):
            saved=executor.check(ProductIdentity('mock',args.product_id),OfferContext())
            print(saved.model_dump_json())
        return 0
    except CheckExecutionError as error:
        print(str(error),file=sys.stderr);return 1
    except Exception:
        print('Simulated check command failed; private details withheld.',file=sys.stderr);return 1


if __name__=='__main__':raise SystemExit(main())
