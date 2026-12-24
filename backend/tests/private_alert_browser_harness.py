"""Existing guarded test-only owned graph, permitting bounded empty-stream preferences."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.tests.amazon_onboarding_browser_harness import run

if __name__ == '__main__':
    try:
        import json
        print(json.dumps(run(sys.argv[1], sys.argv[2], allow_preferences=True)))
    except Exception:
        print('Guarded private alert fixture rejected; details withheld.', file=sys.stderr)
        raise SystemExit(1) from None
