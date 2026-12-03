import sys
from pathlib import Path

# The application modules live in src/; tests import them by their plain module names.
SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# The hackathon clock rules (peer review cutoff, decision deadline) depend on the local time of day; tests turn them
# off so a run at 17:00 behaves like one at 10:00, and the tests for those rules patch them in explicitly.
import os
os.environ.setdefault("FLOWROOM_DECIDE_BY", "")
os.environ.setdefault("FLOWROOM_PEER_UNTIL", "")
