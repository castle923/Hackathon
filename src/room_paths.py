"""Locations of the room's local state, carried over from before the move into src/."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_REPO = ROOT.parent


def _in_repository():
    # Only a git checkout had state beside the scripts at the repository root; an extracted member ZIP did not.
    return ROOT.name == 'src' and (_REPO / 'tests').is_dir()


def _carried(name):
    """Return ROOT/name, moving a pre-reorganisation ROOT/../name there once if needed."""
    current, legacy = ROOT / name, _REPO / name
    if _in_repository() and not current.exists() and legacy.exists():
        try:
            os.replace(legacy, current)
        except OSError:
            # e.g. an older server still holds the database open: keep using it where it is.
            return legacy
    return current


def state_dir():
    return _carried('.room-state')


def room_db():
    return state_dir() / 'room.sqlite3'


def team_address_file():
    return _carried('team-address.txt')
