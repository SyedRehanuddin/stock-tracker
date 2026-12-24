"""Local operator JSON interface. No HTTP route, shell, repair or send action."""
import argparse
import json
from datetime import UTC,datetime
from ..observations.config import ROOT,operator_target
from ..database.migrations import load_target
from .diagnostics import OperationFailure,inspect_target
from .configuration import inspect_configuration


class SafeParser(argparse.ArgumentParser):
    def error(self,message):raise OperationFailure('INVALID_ARGUMENTS',2)


def report(action,target,classification,*,evidence=None,error=None):
    result={'timestamp':datetime.now(UTC).isoformat(),'component':'operations','operation':action,
        'target':target,'classification':classification,'external_provider':'DISABLED','external_delivery':'DISABLED'}
    if evidence is not None:result['evidence']=evidence
    if error is not None:result['error']=error
    print(json.dumps(result,sort_keys=True))


def main(argv=None):
    action='arguments';name=None
    try:
        parser=SafeParser(description='Read-only local diagnostics and guarded empty-test backup drill; no restore or send executor.')
        parser.add_argument('action',choices=('status','database','scheduler','notifications','configuration','retention',
            'backup-plan','backup','verify-backup','recovery-plan'))
        parser.add_argument('--target',choices=('dev','test'),required=True)
        parser.add_argument('--role',choices=('application','migration'),default='application')
        parser.add_argument('--retention-days',type=int,default=30)
        parser.add_argument('--name')
        parser.add_argument('--confirm-empty-test-backup',action='store_true')
        parser.add_argument('--restore-target')
        args=parser.parse_args(argv);action=args.action;name=args.target
        if (not 1<=args.retention_days<=3650 or args.role!='application' and action!='database'
            or args.name is not None and action not in {'backup','verify-backup'}
            or args.confirm_empty_test_backup and action!='backup'
            or args.restore_target is not None and action!='recovery-plan'
            or args.retention_days!=30 and action!='retention'):
            raise OperationFailure('INVALID_ARGUMENTS',2)
        if action=='recovery-plan' and args.restore_target is not None:
            raise OperationFailure('RESTORE_EXECUTION_UNAVAILABLE',7)
        if action in {'backup','verify-backup'} and name!='test':
            raise OperationFailure('BACKUP_TARGET_REJECTED',6)
        if action=='verify-backup':
            from .backup import verify_backup
            report(action,name,'READY_FOR_LOCAL_TESTING',evidence=verify_backup(args.name))
            return 0
        if action=='configuration':
            evidence=inspect_configuration(env_file=ROOT/'.env')
            report(action,name,evidence['classification'],evidence=evidence)
            return 0 if evidence['classification']=='READY_FOR_LOCAL_TESTING' else 3
        try:
            target=operator_target(name,env_file=ROOT/'.env') if args.role=='application' else load_target(name,'migration',env_file=ROOT/'.env')
        except Exception:raise OperationFailure('CONFIGURATION_REJECTED',3) from None
        if action in {'backup-plan','backup','verify-backup','recovery-plan'}:
            from .backup import backup_plan,create_backup,verify_backup,recovery_plan
            if action=='backup-plan':evidence=backup_plan(target)
            elif action=='recovery-plan':evidence=recovery_plan(target)
            elif action=='backup':evidence=create_backup(target,args.name,confirm=args.confirm_empty_test_backup)
            else:evidence=verify_backup(args.name)
        else:evidence=inspect_target(target,action,days=args.retention_days)
        classification='READY_FOR_LOCAL_TESTING'
        if action=='status':
            configuration=inspect_configuration(env_file=ROOT/'.env');evidence['configuration']=configuration
            classification=configuration['classification']
        report(action,name,classification,evidence=evidence)
        return 0 if classification=='READY_FOR_LOCAL_TESTING' else 3
    except OperationFailure as failure:
        report(action,name,'BLOCKED',error=failure.error);return failure.code
    except KeyboardInterrupt:
        report(action,name,'BLOCKED',error='INTERRUPTED_NOT_CONFIRMED');return 130
    except Exception:
        report(action,name,'BLOCKED',error='OPERATION_UNCONFIRMED');return 1
