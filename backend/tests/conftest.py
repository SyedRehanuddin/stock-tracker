"""Opt-in isolation for real PostgreSQL integration tests."""
import pytest


def pytest_addoption(parser):
    parser.addoption('--run-db-integration',action='store_true',default=False,
        help='Run real PostgreSQL tests only on the guarded stocktracker_v2_test database')


def pytest_collection_modifyitems(config,items):
    if not config.getoption('--run-db-integration'):
        skip=pytest.mark.skip(reason='PostgreSQL integration is opt-in: --run-db-integration (separate test database required)')
        for item in items:
            if item.get_closest_marker('db_integration'):item.add_marker(skip)
