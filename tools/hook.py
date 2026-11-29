"""Hook shim for use without `pip install`: python <path>/tools/hook.py  (same as `python -m agentbox hook`)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
try:
    from agentbox.collector import main
except BaseException:  # fail-open even if the package cannot be imported
    raise SystemExit(0) from None
raise SystemExit(main(sys.argv[1:]))
