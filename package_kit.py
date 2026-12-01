"""Rebuild the team handoff ZIP from the project files intended for sharing."""
import argparse
import os
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parent
FILES = """
.gitattributes .gitignore AGENT_RELAY_COMPARISON.md DESIGN.md PLAN.md README.md REHEARSAL.json STATUS.md TEAM_SETUP.md TEST_PLAN.md
app.js artifacts.py auth.py bridge.py demo_files.py desktop_room.py engine.py flowroom.ico git_delivery.py index.html ip_share.py ip-share.cmd ip-share-firewall.ps1 open-admin.cmd
package_kit.py project_rehearsal.py rehearsal.py requirements.txt runner.py server.py style.css team_network.py team-network.cmd team_lan.py team_lan_state.py lan_mcp.py team-lan.cmd team-lan-firewall.ps1 verifier.py
test_artifacts.py test_bridge.py test_desktop_room.py test_engine.py test_git_delivery.py test_ip_share.py test_ip_transport.py test_roles.py test_runner.py test_server.py test_team_network.py test_ui.py test_verifier.py
test_team_lan.py test_lan_mcp.py
PUBLIC_RELAY.md public-relay.cmd public_relay.py public-relay.socket public-relay.service test_public_entry.py test_public_relay.py
MANAGED_SHARE.md managed-share.cmd ngrok-host-login.cmd managed_share.py managed_ingress.py managed_auth.py test_managed_share.py test_managed_ingress.py test_managed_auth.py
Antigravity-연결.cmd antigravity_connect.py agy_runtime.py agy_pairing.py test_antigravity_connect.py test_agy_pairing.py test_agy_runtime.py test_agy_browser.py
admin-llm-check.cmd admin_llm_check.py admin_check_room.py test_admin_llm_check.py
csv-verifier/Dockerfile csv-verifier/README.md csv-verifier/test_csv_verifier.py csv-verifier/verify
projects/relay-intake-demo-evidence.json projects/relay-intake-demo/aggregate.py
projects/relay-intake-demo/summary_cli.py projects/relay-intake-demo/test_summary_cli.py
projects/relay-intake-demo/docs/flowroom-run-1.md projects/relay-intake-demo/fixtures/intake.csv
""".split()


CLIENT_FILES = ['Antigravity-연결.cmd', 'antigravity_connect.py', 'agy_runtime.py', 'agy_pairing.py',
                'bridge.py', 'runner.py', 'requirements.txt', 'DESIGN.md']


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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--antigravity', action='store_true', help='현재 호스트 주소가 들어 있는 팀원용 연결 ZIP 생성')
    mode.add_argument('--public', action='store_true', help='호스트 주소 없이 downloads 폴더에 공유용 ZIP 두 개 생성')
    args = parser.parse_args()
    if args.public:
        (ROOT / 'downloads').mkdir(exist_ok=True)
        build_zip('downloads/team-antigravity.zip', 'Flowroom/', CLIENT_FILES,
                  {'README.md': (ROOT / 'TEAM_SETUP.md').read_bytes()})
        build_zip('downloads/team-room-kit.zip', 'hackathon-agent-room/', FILES)
        return
    if not args.antigravity:
        build_zip('team-room-kit.zip', 'hackathon-agent-room/', FILES)
        return
    from bridge import validate_url
    from ip_share import get_saved_origin
    origin, _ = get_saved_origin()
    if not origin or not validate_url(origin).startswith('https://'):
        parser.error('호스트에서 팀 HTTPS 주소를 먼저 등록하세요.')
    build_zip('team-antigravity.zip', 'Flowroom/', CLIENT_FILES, {
        'README.md': (ROOT / 'TEAM_SETUP.md').read_bytes(),
        'team-address.txt': (origin + '\n').encode('utf-8'),
    })


if __name__ == '__main__':
    main()
