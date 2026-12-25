"""Real populated restore into a separate disposable cluster; source is synthetic test data."""
from uuid import uuid4
import pytest
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.app.operations.recovery import run_drill

pytestmark=pytest.mark.db_integration


def test_populated_snapshot_actually_restores_with_privileges_and_failure_rollback(watch):
    result=run_drill(watch.databases.app_target,'recovery-pg-'+uuid4().hex[:16],confirm=True)
    assert result['actual_restore']=='VERIFIED' and result['cluster_stopped'] is True
    assert result['source_records']>0 and result['restored']['records']==result['source_records']
    assert result['restored']['revision']=='20261225_0035' and result['restored']['tables']==40
    assert result['restored']['constraints']==300 and result['restored']['non_primary_indexes']==82
    assert result['restored']['both_roles_restricted'] and result['restored']['row_hashes_match']
    assert result['interrupted_restore_rolled_back'] and result['insufficient_privileges_rejected']
    assert result['corrupted_archive_rejected'] and result['live_targets_rejected']
