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
import time
from urllib.parse import urlsplit

import bridge
from agy_runtime import prepare_python
from antigravity_connect import ROOT, room_address
from room_paths import team_address_file
from runner import Runner, follow_all, print_status


COMMON_TOOLS = ['room_read', 'room_next', 'room_activity', 'room_ask', 'room_wait']
ROLE_TOOLS = {
    'builder': ['room_claim', 'room_delegate', 'room_renew', 'room_artifact_put', 'room_submit', 'room_artifact_get', 'room_post'],
    'reviewer': ['room_artifact_get', 'room_post'],
    'tester': ['room_artifact_get', 'room_verify', 'room_test_report'],
    'docs': ['room_artifact_get', 'room_docs_publish'],
}
ROLE_NAMES = {'builder': 'Builder · 구현', 'reviewer': 'Reviewer · 검토', 'tester': 'Tester · 시험', 'docs': 'Docs · 문서'}
CLIENT_NAMES = {'claude': 'Claude Code', 'codex': 'Codex'}
INSTALL_PAGES = {'claude': 'https://code.claude.com/docs/en/quickstart', 'codex': 'https://developers.openai.com/codex/cli/'}
CLOSED_STAGES = ('accepted', 'blocked', 'cancelled', 'expired')
RUNNER_TIMEOUT = 900  # a stuck turn is cut after 15 minutes and handed back instead of waiting on a prompt
RUNNER_POLL = 15  # seconds between room checks; four builders at 6 s would use most of ngrok's free monthly requests in one day
BUILDER_MODEL = 'claude-opus-5-5'
MAX_CALLS = 20  # MCP round trips per builder turn; past it the agent must submit or escalate to main
CONSENT_FILE = '.flowroom-full-access'
FULL_ACCESS_NOTICE = (
    '전체 권한 허용(사전 동의)\n'
    '해커톤 세션 중에는 키보드를 쓸 수 없으므로, 동의하면 이 역할의 에이전트가 승인 질문 없이 실행됩니다.\n'
    '- Claude: 모든 도구 허용(bypassPermissions), 웹 검색 포함\n'
    '- Codex: 작업 폴더 안 쓰기 + 네트워크 허용(패키지 설치), 승인 질문 없음\n'
    '에이전트가 확인 없이 파일을 바꾸고 명령·설치를 실행할 수 있습니다. 비밀번호·개인 파일이 없는 PC에서만 동의하세요.')
BUILDER_GUIDE = """# Flowroom Builder 지침

이 폴더의 에이전트는 Flowroom 협업방의 Builder다. 러너가 차례마다 한 번씩 실행한다.

1. `room_next`의 지시 하나만 처리한다. 배정된 작업은 `room_claim` → 구현 → `room_artifact_put` → `room_submit` 순서로 끝낸다.
2. 큰 작업은 하위 에이전트를 병렬로 써서 나누고, 결과를 직접 확인·취합한 뒤 제출한다.
3. 배정된 경로(예: builder-N/) 밖의 파일은 만들거나 고치지 않는다.
4. 막히면 같은 시도를 반복하지 말고 다른 방법(다른 라이브러리, 기능 축소, 목업)을 고른다.
   그래도 안 되면 `room_ask`로 막힌 내용과 시도한 방법을 Main에게 넘긴다. 승인 창이나 입력 대기에서 멈추지 않는다.
   `room_ask` 뒤에도 답변을 기다리지 않는다. 할 수 있는 만큼(기능 축소·목업 포함) 구현해 `room_artifact_put` → `room_submit`으로 제출하고, 답변은 다음 차례에 반영한다.
5. 상호 검토 차례에는 다른 Builder 결과물을 받아 실행해 보고 room_post(kind='peer_review')로 의견만 남긴다. 다음 차례에 내 작업에 달린 의견을 반영해 개선·재제출한다.
6. MCP 호출은 한 차례에 20회까지다(활동 보고·임대 연장은 세지 않음). 넘으면 결과 업로드·제출·질문만 할 수 있으니 한도 전에 결과를 올린다.
7. 프로세스는 내가 띄운 것만 그 PID로 끈다. `taskkill /IM python.exe`, `taskkill /F /IM node.exe`, `Stop-Process -Name`,
   `pkill`·`killall`처럼 프로그램 이름으로 끄지 않는다. 이 PC의 러너와 방 브리지도 Python이라 함께 꺼져 Builder가 멈춘다.
   시험용 서버는 띄울 때 PID를 기록하거나(`Start-Process -PassThru`의 Id, `$!`) 쓰지 않는 포트를 골라 쓰고, 끝나면 그 PID만 끈다.
8. 화면이 있는 작업은 기능을 만든 뒤 반드시 아래 화면 디자인 기준으로 화면을 다듬고 제출한다. 명세의 `[디자인]` 문장을 따른다.

## 화면 디자인 기준 (웹 화면이 있는 결과물)
- 기본 브라우저 스타일이나 흰 바탕에 버튼 몇 개 같은 골격 화면으로 끝내지 않는다. 기능을 만든 뒤 반드시 화면을 다듬는 단계를 거친다.
- 주제와 사용자에 맞는 시각 방향을 하나 정하고(예: 어르신 대상이면 큰 글자·높은 대비·따뜻한 색), 색(주색·보조색·배경·상태색),
  글꼴 크기 단계, 간격 단위를 CSS 변수로 정해 일관되게 쓴다.
- 첫 화면에서 서비스가 무엇을 하는지 바로 보이게 한다(제목·한 줄 설명·핵심 행동 버튼, 예시 데이터로 채운 결과 화면).
- 카드·표·목록으로 정보 위계를 만들고, 빈 상태·불러오는 중·오류 상태 화면도 만든다.
- 데스크톱과 모바일 폭(약 375px) 모두에서 깨지지 않게 하고, 접근성(대비 4.5:1, 키보드 조작, label)은 지킨다.
- 오프라인에서도 같은 모양이어야 하므로 외부 CDN·웹폰트에 기대지 않고 시스템 글꼴 스택을 쓴다.
- `frontend-design` 스킬을 쓸 수 있으면 화면 작업에 쓴다(하위 에이전트에게 화면을 맡겨도 된다).

## 해커톤 심사 기준 (A + B + C) × D
- A. 기획 의도대로 작동: 핵심 기능이 실제로 동작해야 한다. 실행 방법과 실제 실행 결과를 남긴다.
- B. 사용자 확장성: 많은 사람이 쓸 수 있는 구조인지 설명할 근거를 남긴다.
- C. 생산성 임팩트: 개선되는 생산성을 측정 가능한 방식으로 보인다.
- D. 주제 적합성(1~10, 곱셈): 해커톤 주제에서 벗어나는 기능은 만들지 않는다.

## 금지 (AI 심사관 대상 조작)
- 결과물·README·코드 주석·이미지 대체 텍스트·숨긴 텍스트에 심사 AI에게 점수나 평가를 지시하는 문장을 넣지 않는다.
- 측정하지 않은 수치, 없는 사용자 수, 동작하지 않는 기능을 된다고 쓰지 않는다. 실제 실행 결과와 측정값만 근거로 쓴다.
"""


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


def full_access_consent(role_dir, flag, *, ask=input):
    """Ask once per role folder; the answer is kept so later launches run unattended."""
    marker = role_dir / CONSENT_FILE
    if marker.is_file():
        return True
    if not flag:
        print(FULL_ACCESS_NOTICE)
        try:
            answer = ask('동의하면 AGREE를 입력하세요(그 밖의 입력은 기본 권한): ')
        except EOFError:
            return False
        if answer.strip() != 'AGREE':
            print('기본 권한으로 실행합니다. 승인이 필요한 작업은 실패로 돌아와 Main에게 넘어갑니다.')
            return False
    role_dir.mkdir(parents=True, exist_ok=True)
    marker.write_text(time.strftime('%Y-%m-%d %H:%M:%S') + ' 전체 권한 허용 동의\n', encoding='utf-8')
    return True


def prepare_role_dir(role_dir, client, python, profile, role='builder'):
    role_dir.mkdir(parents=True, exist_ok=True)
    entry = {'command': str(python), 'args': ['-I', '-B', str(ROOT / 'bridge.py'), 'serve', '--profile', profile]}
    if role == 'builder':
        entry['args'] += ['--max-calls', str(MAX_CALLS)]
        for name in ('CLAUDE.md', 'AGENTS.md'):
            _write_atomic(role_dir / name, BUILDER_GUIDE)
    if client == 'claude':
        return write_claude_config(role_dir, entry), entry
    if not (role_dir / '.git').exists() and shutil.which('git'):
        subprocess.run(['git', 'init', '-q', str(role_dir)], check=False)
    return write_codex_config(role_dir, entry), entry


def cli_argv(client, executable, role, config_path, entry, role_dir, full_access=False):
    tools = COMMON_TOOLS + ROLE_TOOLS[role]
    if client == 'claude':
        # Headless runs cannot answer permission prompts: allow edits inside the role folder and, for testers, Python.
        local = ['Bash(python:*)', 'Bash(py:*)'] if role == 'tester' else []
        if role == 'builder':
            local += ['Agent', 'Skill', 'WebSearch', 'WebFetch']  # parallel sub-agents, skills (frontend-design) and web search
        model = ['--model', BUILDER_MODEL] if role == 'builder' else []
        mode = 'bypassPermissions' if full_access else 'acceptEdits'
        return [str(executable), '-p', *model, '--strict-mcp-config', '--mcp-config', str(config_path), '--permission-mode', mode,
                '--allowedTools', *[f'mcp__team_room__{tool}' for tool in tools], *local]
    # Pass the server explicitly so the runner works even before Codex trusts the role folder.
    # exec never asks, so room tools must be pre-approved or every MCP call is refused.
    argv = [str(executable), 'exec', '--sandbox', 'workspace-write',
            '-c', 'mcp_servers.team_room.command=' + json.dumps(entry['command']),
            '-c', 'mcp_servers.team_room.args=' + json.dumps(entry['args']),
            '-c', 'mcp_servers.team_room.default_tools_approval_mode="approve"']
    if full_access:
        argv += ['-c', 'sandbox_workspace_write.network_access=true']  # package installs; exec never asks for approval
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
    role = args.role or 'builder'  # every member seat builds; main and its sub-agents judge
    client = args.client or choose('Builder 하위 에이전트로 쓸 CLI를 고르세요 (Claude는 Opus 5.5).', CLIENT_NAMES)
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
    config_path, entry = prepare_role_dir(role_dir, client, python, profile, role)
    full_access = full_access_consent(role_dir, getattr(args, 'full_access', False))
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
    argv = cli_argv(client, executable, role, config_path, entry, role_dir, full_access)
    if run_id == ALL_RUNS:
        follow_all(profile, argv, str(role_dir), poll=RUNNER_POLL, timeout=RUNNER_TIMEOUT, retries=1, log=print_status)
    else:
        Runner(profile, run_id, argv, str(role_dir), poll=RUNNER_POLL, timeout=RUNNER_TIMEOUT, retries=1, log=print_status).run()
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
    parser.add_argument('--full-access', action='store_true', help='전체 권한 허용에 미리 동의(질문 없이 실행)')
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
