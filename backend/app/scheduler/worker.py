"""Explicit process worker; no FastAPI import hook, threads or idle DB connection."""
import json,time
from ..observations.check import SafeParser
from ..observations.config import ROOT,operator_target
from .service import Scheduler


def bounded(low,high):
    def parse(value):
        try:
            number=int(value)
            if not low<=number<=high:raise ValueError
            return number
        except ValueError:raise ValueError('Bounded positive integer required.') from None
    return parse


def run_cycles(cycle,*,loop=False,poll_seconds=30,emit=print,sleep=time.sleep):
    failures=0
    try:
        while True:
            try:
                result=cycle();emit(json.dumps(result.as_dict(),sort_keys=True))
                failures=0
                code=3 if result.status=='partial' else 0
            except Exception:
                failures=min(7,failures+1);code=1
                emit(json.dumps({'status':'fatal','error':'cycle_not_confirmed_committed','failures':failures}))
            if not loop:return code
            # No connection survives cycle(). Outages exponentially back off, capped at 300s.
            sleep(max(poll_seconds,min(300,5*2**(failures-1))) if failures else poll_seconds)
    except KeyboardInterrupt:
        emit(json.dumps({'status':'stopped'}));return 0


def main(argv=None):
    parser=SafeParser(description='Offline SIMULATED scheduler; no live calls or notifications.')
    parser.add_argument('--target',choices=('dev','test'),required=True)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--once',action='store_true');mode.add_argument('--loop',action='store_true')
    parser.add_argument('--batch-size',type=bounded(1,100),default=50)
    parser.add_argument('--poll-seconds',type=bounded(5,3600),default=30)
    args=parser.parse_args(argv)
    try:
        target=operator_target(args.target,env_file=ROOT/'.env')
        scheduler=Scheduler(target,batch_size=args.batch_size)
    except Exception:
        print(json.dumps({'status':'fatal','error':'invalid_local_configuration'}));return 1
    return run_cycles(scheduler.cycle,loop=args.loop,poll_seconds=args.poll_seconds)


if __name__=='__main__':raise SystemExit(main())
