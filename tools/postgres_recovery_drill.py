"""Explicit local drill. No arbitrary archive, target, password or service control arguments."""
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from backend.app.operations.cli import SafeParser
from backend.app.operations.diagnostics import OperationFailure
from backend.app.operations.recovery import run_drill,retention_plan
from backend.app.observations.config import operator_target


def main(argv=None):
    try:
        p=SafeParser(description='Actual restore into a fresh private disposable cluster only; never dev/test.')
        p.add_argument('action',choices=['drill','retention'])
        p.add_argument('--source',choices=['dev','test'])
        p.add_argument('--name')
        p.add_argument('--confirm-isolated-restore',action='store_true')
        args=p.parse_args(argv)
        if args.action=='retention':
            if args.source or args.name or args.confirm_isolated_restore:raise OperationFailure('INVALID_ARGUMENTS',2)
            result=retention_plan()
        else:
            if not args.source or not args.name or not args.confirm_isolated_restore:raise OperationFailure('EXPLICIT_ISOLATED_RESTORE_REQUIRED',7)
            target=operator_target(args.source,env_file=ROOT/'.env')
            result=run_drill(target,args.name,confirm=True)
        print(json.dumps({'classification':'VERIFIED' if args.action=='drill' else 'READ_ONLY_PLAN','evidence':result},sort_keys=True));return 0
    except OperationFailure as e:print(json.dumps({'classification':'BLOCKED','error':e.error}));return e.code
    except KeyboardInterrupt:print(json.dumps({'classification':'BLOCKED','error':'INTERRUPTED_NOT_CONFIRMED'}));return 130
    except Exception:print(json.dumps({'classification':'BLOCKED','error':'RECOVERY_UNCONFIRMED'}));return 7


if __name__=='__main__':raise SystemExit(main())
