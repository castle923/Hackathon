"""Compatibility entry point: the bridge moved to src/bridge.py.

MCP settings written before the move still start <repository>/bridge.py. Re-running a launcher from
src/ rewrites them to the new path; until then this file forwards to the real bridge.
"""
import runpy
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / 'src'

if __name__ == '__main__':
    sys.path.insert(0, str(SRC))
    runpy.run_path(str(SRC / 'bridge.py'), run_name='__main__')
