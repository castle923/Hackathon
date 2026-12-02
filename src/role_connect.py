"""Connect one Codex or Claude Code role to the room and start its runner in a single step."""
import argparse
import getpass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

import bridge
from agy_runtime import prepare_python
from antigravity_connect import ROOT, room_address
from room_paths import team_address_file
from runner import Runner, follow_all, print_status


COMMON_TOOLS = ['room_read', 'room_next', 'room_activity', 'room_ask', 'room_wait']
ROLE_TOOLS = {
    'builder': ['room_claim', 'room_delegate', 'room_renew', 'room_artifact_put', 'room_submit'],
    'reviewer': ['room_artifact_get', 'room_post'],
    'tester': ['room_artifact_get', 'room_verify', 'room_test_report'],
    'docs': ['room_artifact_get', 'room_docs_publish'],
}
ROLE_NAMES = {'builder': 'Builder · 구현', 'reviewer': 'Reviewer · 검토', 'tester': 'Tester · 시험', 'docs': 'Docs · 문서'}
CLIENT_NAMES = {'claude': 'Claude Code', 'codex': 'Codex'}
INSTALL_PAGES = {'claude': 'https://code.claude.com/docs/en/quickstart', 'codex': 'https://developers.openai.com/codex/cli/'}
CLOSED_STAGES = ('accepted', 'blocked', 'cancelled', 'expired')
RUNNER_TIMEOUT = 3600


def choose(title, options):
    """Ask for one of the given keys with a numbered menu."""
    keys = list(options)
    print(title)
    for number, key in enumerate(keys, 1):
        print(f'  {number}. {options[key]}')
    while True:
        try:
            answer = input('번호를 입력하세요: ').strip()
        except EOFError:
            raise RuntimeError('입력을 받을 수 없는 환경입니다. --role, --client, --run-id 옵션으로 값을 지정하세요.') from None
        if answer.isdigit() and 1 <= int(answer) <= len(keys):
            return keys[int(answer) - 1]
        print('목록의 번호를 입력하세요.')


def profile_name(origin, client, role):
    return f'{client}-{role}-' + hashlib.sha256(origin.encode('utf-8')).hexdigest()[:16]


def find_cli(client):
    found = shutil.which(client)
    if not found:
        raise RuntimeError(f'{CLIENT_NAMES[client]} CLI({client})를 찾을 수 없습니다. 설치 후 한 번 열어 로그인하세요. '
                           f'{INSTALL_PAGES[client]}')
    path = Path(found).resolve()
    if client == 'codex' and path.suffix.lower() in ('.cmd', '.bat'):
        # cmd.exe re-parses a batch shim's arguments and can mangle the JSON -c overrides; use the real binary.
        native = sorted(path.parent.glob('node_modules/@openai/codex/vendor/*/codex/codex.exe'))
        if native:
            return native[0]
        raise RuntimeError(f'npm 실행 파일({path.name})로는 러너 설정을 안전하게 전달할 수 없습니다. '
                           f'codex.exe를 설치한 뒤 다시 실행하세요. {INSTALL_PAGES[client]}')
    return path


def remember_address(origin):
    """Keep the verified room address so the launchers stop asking for it."""
    path = team_address_file()
    current = path.read_text(encoding='utf-8-sig').strip() if path.is_file() else None
    if current != origin:
        path.write_text(origin + '\n', encoding='utf-8')


def is_lan(origin):
    """True for unencrypted HTTP to a private (non-loopback) IP, which needs explicit trust."""
    parts = urlsplit(origin)
    if parts.scheme != 'http':
        return False
    try:
        return not ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        return False


def lan_trust(origin, profile, flag, *, ask=input):
    if not is_lan(origin):
        return False
    try:
        if bridge.load_profile(profile).get('trusted_lan') is True:
            return True
    except FileNotFoundError:
        pass
    if flag:
        return True
    try:
        answer = ask(f'{origin} 은 암호화되지 않은 LAN 주소입니다. 같은 망을 신뢰하고 연결하려면 y를 입력하세요: ')
    except EOFError:
        raise RuntimeError('LAN 주소는 --trusted-lan 옵션으로 신뢰를 지정해야 합니다.') from None
    if answer.strip().lower() not in ('y', 'yes'):
        raise RuntimeError('LAN 연결을 취소했습니다.')
    return True


def profile_works(origin, profile, lan=False):
    """Return True when a saved token for this room still reads the room."""
    try:
        saved = bridge.load_profile(profile)
    except FileNotFoundError:
        return False
    if saved['url'] != origin:
        return False
    try:
        bridge.request(origin, '/api/call/read', {'after': 0, 'limit': 1}, saved['token'], trusted_lan=lan)
    except bridge.RoomHTTPError as error:
        if error.status in (401, 403):
            return False
        raise
    return True


def pair(origin, profile, client, role, *, read_code=getpass.getpass, lan=False):
    print(f'협업방 브라우저 왼쪽의 “CLI 연결 코드”에서 역할 {ROLE_NAMES[role]}, 클라이언트 {CLIENT_NAMES[client]}를 고르고 '
          '“일회용 코드 발급”을 누르세요. 코드는 5분 동안 한 번만 쓸 수 있습니다.')
    code = read_code('연결 코드(입력한 글자는 보이지 않습니다): ').strip()
    if not code:
        raise ValueError('연결 코드가 필요합니다.')
    result = bridge.request(origin, '/api/bridge-exchange', {'code': code}, trusted_lan=lan)
    token = result.get('token')
    if not isinstance(token, str) or not token:
        raise ValueError('서버가 유효한 연결 토큰을 반환하지 않았습니다.')
    bridge.save_profile(profile, origin, token, trusted_lan=lan)
    print('역할 연결 코드를 확인했습니다.')


def _write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix='.flowroom-', suffix='.tmp')
    temporary = Path(name)
    try:
        with open(descriptor, 'w', encoding='utf-8', newline='\n') as file:
            file.write(text)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _ours(entry):
    args = entry.get('args') if isinstance(entry, dict) else None
    return isinstance(args, list) and any(isinstance(arg, str) and Path(arg).name.lower() == 'bridge.py' for arg in args)


def write_claude_config(role_dir, entry):
    path = role_dir / '.mcp.json'
    data = {}
    if path.exists():
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict) or not isinstance(data.setdefault('mcpServers', {}), dict):
            raise ValueError(f'MCP 설정 형식을 확인하세요. {path}')
        if 'team_room' in data['mcpServers'] and not _ours(data['mcpServers']['team_room']):
            raise ValueError(f'기존 team_room 설정이 Flowroom 연결이 아닙니다. {path}')
    data.setdefault('mcpServers', {})['team_room'] = entry
    _write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    return path


def write_codex_config(role_dir, entry):
    path = role_dir / '.codex' / 'config.toml'
    section = ('[mcp_servers.team_room]\n'
               f'command = {json.dumps(entry["command"], ensure_ascii=False)}\n'
               f'args = {json.dumps(entry["args"], ensure_ascii=False)}\n')
    text = path.read_text(encoding='utf-8-sig') if path.exists() else ''
    pattern = re.compile(r'^\[mcp_servers\.team_room\]\n(?:(?!\[).*\n?)*', re.MULTILINE)
    if pattern.search(text):
        # A function replacement keeps Windows path backslashes literal.
        text = pattern.sub(lambda match: section + '\n', text, count=1)
    else:
        text = (text.rstrip('\n') + '\n\n' if text.strip() else '') + section
    _write_atomic(path, text)
    return path


def prepare_role_dir(role_dir, client, python, profile):
    role_dir.mkdir(parents=True, exist_ok=True)
    entry = {'command': str(python), 'args': ['-I', '-B', str(ROOT / 'bridge.py'), 'serve', '--profile', profile]}
    if client == 'claude':
        return write_claude_config(role_dir, entry), entry
    if not (role_dir / '.git').exists() and shutil.which('git'):
        subprocess.run(['git', 'init', '-q', str(role_dir)], check=False)
    return write_codex_config(role_dir, entry), entry


def cli_argv(client, executable, role, config_path, entry, role_dir):
    tools = COMMON_TOOLS + ROLE_TOOLS[role]
    if client == 'claude':
        # Headless runs cannot answer permission prompts: allow edits inside the role folder and, for testers, Python.
        local = ['Bash(python:*)', 'Bash(py:*)'] if role == 'tester' else []
        return [str(executable), '-p', '--strict-mcp-config', '--mcp-config', str(config_path), '--permission-mode', 'acceptEdits',
                '--allowedTools', *[f'mcp__team_room__{tool}' for tool in tools], *local]
    # Pass the server explicitly so the runner works even before Codex trusts the role folder.
    # exec never asks, so room tools must be pre-approved or every MCP call is refused.
    argv = [str(executable), 'exec', '--sandbox', 'workspace-write',
            '-c', 'mcp_servers.team_room.command=' + json.dumps(entry['command']),
            '-c', 'mcp_servers.team_room.args=' + json.dumps(entry['args']),
            '-c', 'mcp_servers.team_room.default_tools_approval_mode="approve"']
    if not (role_dir / '.git').exists():
        argv.append('--skip-git-repo-check')
    return argv + ['-']


def open_runs(origin, token, lan=False):
    runs = bridge.request(origin, '/api/call/read', {'after': 0, 'limit': 1}, token, trusted_lan=lan).get('runs')
    if not isinstance(runs, list):
        raise ValueError('협업방 실행 목록을 읽을 수 없습니다.')
    return [run for run in runs if isinstance(run, dict) and type(run.get('id')) is int
            and run.get('stage') not in CLOSED_STAGES]


ALL_RUNS = 0


def choose_run(runs):
    if not runs:
        print('진행 중인 실행이 없어 새 요청을 기다리며 모든 실행을 따라갑니다.')
        return ALL_RUNS
    options = {ALL_RUNS: '진행 중인 모든 실행 따라가기 (직접 요청 방식 권장)'}
    for run in sorted(runs, key=lambda item: item['id'], reverse=True):
        topic = str(run.get('topic') or '').strip().splitlines()
        options[run['id']] = f'#{run["id"]} · {run.get("stage")} · {(topic[0] if topic else "")[:40]}'
    return choose('팀이 정한 실행 번호를 고르세요.', options)


def check_actor(origin, token, run_id, client, role, lan=False):
    actor = bridge.request(origin, '/api/call/next', {'run_id': run_id, 'after': 0}, token, trusted_lan=lan).get('actor')
    if not isinstance(actor, dict) or actor.get('role') != role or actor.get('provider') != client:
        raise RuntimeError(f'이 연결 코드는 다른 역할로 발급되었습니다(서버 응답: {actor}). '
                           '--reconnect로 다시 실행해 올바른 역할의 코드를 입력하세요.')
    return actor


def start(args):
    role = args.role or choose('맡을 역할을 고르세요.', ROLE_NAMES)
    client = args.client or choose('사용할 CLI를 고르세요.', CLIENT_NAMES)
    origin = room_address(args.room, trusted_lan=True)
    executable = find_cli(client)
    profile = profile_name(origin, client, role)
    lan = lan_trust(origin, profile, args.trusted_lan)
    if args.reconnect or not profile_works(origin, profile, lan):
        pair(origin, profile, client, role, lan=lan)
    remember_address(origin)
    token = bridge.load_profile(profile)['token']
    python = prepare_python()
    role_dir = Path.home() / 'Flowroom' / profile
    config_path, entry = prepare_role_dir(role_dir, client, python, profile)
    runs = open_runs(origin, token, lan)
    run_id = ALL_RUNS if args.all_runs else (args.run_id or choose_run(runs))
    probe = run_id or max((run['id'] for run in runs), default=None)
    if probe is not None:
        actor = check_actor(origin, token, probe, client, role, lan)
        print(f'{actor.get("seat")}번 좌석 {CLIENT_NAMES[client]} {ROLE_NAMES[role]} · 역할 폴더 {role_dir}')
    else:
        print(f'{CLIENT_NAMES[client]} {ROLE_NAMES[role]} · 역할 폴더 {role_dir} (실행이 생기면 역할을 확인합니다)')
    print(f'처음 쓰는 PC라면 {CLIENT_NAMES[client]}에 로그인되어 있어야 합니다. 로그인하지 않았다면 Ctrl+C로 멈추고 '
          f'터미널에서 {client}를 한 번 열어 로그인한 뒤 다시 실행하세요.')
    argv = cli_argv(client, executable, role, config_path, entry, role_dir)
    if run_id == ALL_RUNS:
        follow_all(profile, argv, str(role_dir), timeout=RUNNER_TIMEOUT, log=print_status)
    else:
        Runner(profile, run_id, argv, str(role_dir), timeout=RUNNER_TIMEOUT, log=print_status).run()
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--role', choices=sorted(ROLE_TOOLS))
    parser.add_argument('--client', choices=sorted(CLIENT_NAMES))
    parser.add_argument('--room', help='팀 HTTPS 주소')
    parser.add_argument('--run-id', type=int, help='실행 번호')
    parser.add_argument('--all-runs', action='store_true', help='진행 중인 모든 실행을 따라감 (직접 요청 방식)')
    parser.add_argument('--trusted-lan', action='store_true', help='사설망 HTTP 주소(예: http://192.168.0.99:7410)를 신뢰')
    parser.add_argument('--reconnect', action='store_true', help='저장된 연결 대신 새 연결 코드를 입력')
    args = parser.parse_args()
    try:
        return start(args)
    except (KeyboardInterrupt, EOFError):
        print('실행기를 종료했습니다.', file=sys.stderr)
        return 130
    except (RuntimeError, ValueError, OSError, json.JSONDecodeError, subprocess.SubprocessError) as error:
        print(f'역할 연결을 완료하지 못했습니다. {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
