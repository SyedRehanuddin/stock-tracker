"""Measurement artifacts must work on a configured fresh checkout, without DB access."""
import json
from backend.tests.integration import test_backend_performance as performance


def test_measurements_create_the_ignored_evidence_directory_when_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(performance, 'ROOT', tmp_path)
    assert not (tmp_path / '.day1').exists()
    measured = performance.Measurements()
    assert measured.run('fictional_operation', lambda: 7) == 7
    measured.save('fresh-checkout.json')
    artifact = tmp_path / '.day1' / 'fresh-checkout.json'
    assert artifact.is_file()
    result = json.loads(artifact.read_text(encoding='utf-8'))
    assert result['operation_count'] == 1
    assert result['operations']['fictional_operation']['count'] == 1
