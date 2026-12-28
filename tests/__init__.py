import sys
from pathlib import Path

# The application modules live in src/; tests import them by their plain module names.
SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
