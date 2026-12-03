"""Compatibility entry point: the runner moved to src/runner.py.

Runner scripts written before the move still start <repository>/runner.py; this file forwards to the real runner.
"""
import runpy
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / 'src'

if __name__ == '__main__':
    sys.path.insert(0, str(SRC))
    runpy.run_path(str(SRC / 'runner.py'), run_name='__main__')
