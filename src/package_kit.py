"""Rebuild the shared ZIPs: the member kit and the host package."""
import argparse
import os
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
# Published name inside the ZIP -> source file in the repository. The ZIP stays flat.
CLIENT_FILES = {name: ROOT / name for name in
                ['Antigravity-연결.cmd', 'antigravity_connect.py', 'CLI-역할-연결.cmd', 'role_connect.py',
                 'agy_runtime.py', 'agy_pairing.py', 'bridge.py', 'runner.py', 'room_paths.py', 'requirements.txt']}
CLIENT_FILES['README.md'] = REPO / 'README.md'
# Host package: every shipped file in src/ plus the guide. Runtime state, caches and local secrets never go in.
HOST_SKIP_DIRS = {'.room-state', '__pycache__', '.venv', 'venv'}
HOST_SKIP_SUFFIXES = {'.pyc', '.sqlite3', '.log', '.tmp', '.credential', '.zip'}
HOST_SKIP_NAMES = {'team-address.txt'}


def host_files():
    files = {}
    for path in sorted(ROOT.rglob('*')):
        parts = path.relative_to(ROOT).parts
        skipped = (set(parts) & HOST_SKIP_DIRS or any(p.startswith('.') for p in parts)
                   or path.suffix in HOST_SKIP_SUFFIXES or '.sqlite3-' in path.name or path.name in HOST_SKIP_NAMES)
        if path.is_file() and not skipped:
            files[path.relative_to(ROOT).as_posix()] = path
    files['README.md'] = REPO / 'README.md'
    return files


def build_zip(target, prefix, files):
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.kit-', suffix='.tmp', delete=False) as temp:
        scratch = Path(temp.name)
    try:
        with ZipFile(scratch, 'w', ZIP_DEFLATED) as archive:
            for name, source in files.items():
                archive.write(source, prefix + name)
        with ZipFile(scratch) as archive:
            if archive.testzip() or len(set(archive.namelist())) != len(files):
                raise ValueError('배포 ZIP의 항목을 검증하지 못했습니다.')
            for name, source in files.items():
                if archive.read(prefix + name) != source.read_bytes():
                    raise ValueError(f'배포 중 원본이 변경되었습니다. 다시 실행하세요: {name}')
        os.replace(scratch, target)
        print(f'{target.relative_to(REPO).as_posix()} · {len(files)}개 파일 검증')
    finally:
        scratch.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public', action='store_true', help='주소와 자격 증명이 없는 팀원용 ZIP 생성 (기본 동작)')
    parser.parse_args()
    (REPO / 'downloads').mkdir(exist_ok=True)
    build_zip(REPO / 'downloads' / 'team-antigravity.zip', 'Flowroom/', CLIENT_FILES)
    build_zip(REPO / 'downloads' / 'flowroom-host.zip', 'Flowroom-host/', host_files())


if __name__ == '__main__':
    main()
