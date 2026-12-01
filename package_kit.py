"""Rebuild the team handoff ZIP from the project files intended for sharing."""
import argparse
import os
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parent
CLIENT_FILES = ['Antigravity-연결.cmd', 'antigravity_connect.py', 'CLI-역할-연결.cmd', 'role_connect.py',
                'agy_runtime.py', 'agy_pairing.py', 'bridge.py', 'runner.py', 'requirements.txt', 'DESIGN.md']


def build_zip(filename, prefix, files, extras=None):
    extras = extras or {}
    with tempfile.NamedTemporaryFile(dir=ROOT, prefix='.kit-', suffix='.tmp', delete=False) as temp:
        scratch = Path(temp.name)
    try:
        with ZipFile(scratch, 'w', ZIP_DEFLATED) as archive:
            for name in files:
                archive.write(ROOT / name, prefix + name)
            for name, data in extras.items():
                archive.writestr(prefix + name, data)
        with ZipFile(scratch) as archive:
            if archive.testzip() or len(set(archive.namelist())) != len(files) + len(extras):
                raise ValueError('배포 ZIP의 항목을 검증하지 못했습니다.')
            for name in files:
                if archive.read(prefix + name) != (ROOT / name).read_bytes():
                    raise ValueError(f'배포 중 원본이 변경되었습니다. 다시 실행하세요: {name}')
            for name, data in extras.items():
                if archive.read(prefix + name) != data:
                    raise ValueError(f'배포 자료를 검증하지 못했습니다: {name}')
        os.replace(scratch, ROOT / filename)
        print(f'{filename} · {len(files) + len(extras)}개 파일 검증')
    finally:
        scratch.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public', action='store_true', help='주소와 자격 증명이 없는 팀원용 ZIP 생성 (기본 동작)')
    parser.parse_args()
    (ROOT / 'downloads').mkdir(exist_ok=True)
    build_zip('downloads/team-antigravity.zip', 'Flowroom/', CLIENT_FILES,
              {'README.md': (ROOT / 'TEAM_SETUP.md').read_bytes()})


if __name__ == '__main__':
    main()
