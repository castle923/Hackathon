"""Live end-to-end check on this PC: four planner requests -> Main -> Builders -> Tester -> Reviewer -> Main decision.

Runs a separate test room (own DB and port) so the real room and teammates' seats are untouched. Every agent is a real
CLI on this PC (Main and Claude roles: `claude -p`, Codex roles: `codex exec`); the four planner requests are sent
through the planner bridge connections. Writes a Markdown record to tests/records/.

    py -3 -B tests/e2e_live.py --src <folder with server.py> [--minutes 45]
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

PORT = 8797
URL = f'http://127.0.0.1:{PORT}'
TOPIC = ('Python 표준 라이브러리만으로 텍스트 파일의 줄·단어·글자 수를 세는 CLI wordstat.py와 '
         'unittest 시험 test_wordstat.py를 만든다.')
PERSPECTIVES = {
    1: TOPIC,
    2: TOPIC + ' 구현 관점: 인자는 파일 경로 하나이며 결과를 JSON 한 줄로 출력한다.',
    3: TOPIC + ' 시험 관점: 빈 파일, 한글 텍스트, 없는 파일(종료 코드 1)을 시험한다.',
    4: TOPIC + ' 검토 관점: 함수 count(text)를 분리해 시험 가능하게 한다.',
}
# seat -> (role, client) besides the Gemini planner every seat has
ROLES = {1: ('builder', 'codex'), 2: ('builder', 'claude'), 3: ('tester', 'codex'), 4: ('reviewer', 'claude')}
CLOSED = ('accepted', 'blocked', 'cancelled', 'expired')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--src', required=True, type=Path)
    parser.add_argument('--minutes', type=int, default=45)
    parser.add_argument('--record', type=Path, default=Path(__file__).resolve().parent / 'records')
    parser.add_argument('--watch', type=int, default=0, metavar='SECONDS',
                        help='관리자 화면 주소를 출력하고 이 시간만큼 기다린 뒤 요청을 보냄 (대시보드 시연용)')
    args = parser.parse_args()
    src = args.src.resolve()
    sys.path.insert(0, str(src))
    import bridge
    from auth import Auth
    from agy_runtime import prepare_python
    import host_start
    import role_connect

    work = Path(tempfile.mkdtemp(prefix='flowroom-e2e-'))
    db = work / 'room.sqlite3'
    python = str(prepare_python())
    log_lines, children, profiles = [], [], []

    def note(text):
        line = time.strftime('%H:%M:%S ') + text
        print(line, flush=True)
        log_lines.append(line)

    def spawn(name, argv, cwd):
        handle = open(work / f'{name}.log', 'a', encoding='utf-8', errors='replace')
        child = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        children.append((name, child))
        return child

    def pair(profile, code):
        result = subprocess.run([python, '-I', '-B', str(src / 'bridge.py'), 'pair', '--url', URL, '--profile', profile],
                                input=code + '\n', text=True, capture_output=True, timeout=60)
        if result.returncode:
            raise RuntimeError(f'{profile} 연결 실패: {result.stderr.strip()}')
        profiles.append(profile)
        return bridge.load_profile(profile)['token']

    outcome = 'unfinished'
    started = time.time()
    try:
        spawn('server', [sys.executable, '-B', '-X', 'utf8', str(src / 'server.py'), '--db', str(db), 'serve', '--port', str(PORT)], src)
        if not host_start.wait_port(PORT):
            raise RuntimeError('시험 방 서버가 열리지 않았습니다.')
        auth = Auth(db)
        tokens = {}
        for seat in range(1, 5):
            invite = auth.invite(seat, preapproved=True)
            joined = auth.join({'invite': invite, 'name': f'시험{seat}', 'seat': seat})
            auth.exchange(joined)
            actor = {'seat': seat, 'request_id': joined['request_id']}
            role, client = ROLES[seat]
            for r, c in (('planner', 'gemini'), (role, client)):
                with auth.transaction() as conn:
                    code = auth.bridge_code(conn, actor, {'role': r, 'provider': c})['code']
                tokens[(seat, r)] = pair(f'e2e-s{seat}-{r}', code)
        with auth.transaction() as conn:
            code = auth.main_code(conn, 'claude')['code']
        pair('e2e-main', code)
        note('좌석 1~4(Planner + 역할)와 Main 연결 완료')

        main_dir = work / 'main'
        main_dir.mkdir()
        (main_dir / 'CLAUDE.md').write_text(host_start.MAIN_INSTRUCTIONS, encoding='utf-8')
        entry = {'command': python, 'args': ['-I', '-B', str(src / 'bridge.py'), 'serve', '--profile', 'e2e-main']}
        config = role_connect.write_claude_config(main_dir, entry)
        main_argv = [shutil.which('claude'), '-p', '--strict-mcp-config', '--mcp-config', str(config),
                     '--allowedTools', *[f'mcp__team_room__{t}' for t in host_start.MAIN_TOOLS]]
        runner = [sys.executable, '-B', '-X', 'utf8', str(src / 'runner.py'), '--all-runs', '--timeout', '1800']
        spawn('main', runner + ['--profile', 'e2e-main', '--cwd', str(main_dir), '--argv-json', json.dumps(main_argv)], src)
        for seat, (role, client) in ROLES.items():
            profile = f'e2e-s{seat}-{role}'
            role_dir = work / profile
            config, entry = role_connect.prepare_role_dir(role_dir, client, python, profile)
            argv = role_connect.cli_argv(client, role_connect.find_cli(client), role, config, entry, role_dir)
            spawn(profile, runner + ['--profile', profile, '--cwd', str(role_dir), '--argv-json', json.dumps(argv)], src)
        note('Main·Builder 2·Tester·Reviewer 러너 시작')
        if args.watch:
            # One-time local admin entry for watching the test room's dashboard; printed only, never recorded.
            print(f'관리자 화면 {URL}/#admin={auth.admin_code()}', flush=True)
            time.sleep(args.watch)

        runs = set()
        for seat, topic in PERSPECTIVES.items():
            result = bridge.request(URL, '/api/call/start', {'topic': topic, 'request_id': f'e2e-start-{seat}'}, tokens[(seat, 'planner')])
            runs.add(result['run_id'])
            note(f'Planner {seat} 요청 → 실행 #{result["run_id"]}' + (' (병합)' if result.get('merged') else ''))
        run = runs.pop() if len(runs) == 1 else None
        if run is None:
            raise RuntimeError(f'네 요청이 한 실행으로 병합되지 않았습니다: {runs}')

        seen, stage = 0, None
        deadline = time.monotonic() + args.minutes * 60
        while time.monotonic() < deadline:
            state = bridge.request(URL, '/api/call/read', {'run_id': run, 'after': seen, 'limit': 50}, tokens[(1, 'planner')])
            for e in state['events']:
                body = e['body']
                detail = body.get('verdict') or ('passed=' + str(body.get('passed')) if 'passed' in body else '') or body.get('title') or ''
                text = (body.get('sentences') or [body.get('topic', '')])[0][:90]
                note(f'#{e["id"]} {e["kind"]} · {e["seat"]}번 {e["role"]}/{e["provider"]} {detail} · {text}')
            seen = state['next_cursor']
            stage = state['runs'][0]['stage']
            if stage in CLOSED:
                break
            for name, child in children:
                if child.poll() is not None:
                    raise RuntimeError(f'{name} 프로세스가 종료되었습니다 (코드 {child.returncode}).')
            time.sleep(10)
        outcome = stage if stage in CLOSED else f'시간 초과 ({stage})'
        note(f'결과: {outcome}')
        if stage == 'accepted':
            state = bridge.request(URL, '/api/call/read', {'run_id': run}, tokens[(1, 'planner')])
            candidate = state['runs'][0]['candidate']
            files = bridge.request(URL, '/api/call/artifact_get', {'run_id': run, 'artifact': candidate}, tokens[(4, 'reviewer')])['files']
            out = work / 'accepted'
            for path, content in files.items():
                (out / path).parent.mkdir(parents=True, exist_ok=True)
                (out / path).write_text(content, encoding='utf-8')
            check = subprocess.run([sys.executable, '-B', '-m', 'unittest', '-v'], cwd=out, capture_output=True, text=True, timeout=120)
            note(f'채택 결과물 {sorted(files)} 독립 시험: 종료 코드 {check.returncode}')
            log_lines.append('```\n' + (check.stdout + check.stderr).strip()[-1500:] + '\n```')
    except Exception as error:  # record every failure, then clean up
        outcome = f'오류: {error}'
        note(outcome)
    finally:
        for name, child in reversed(children):
            if child.poll() is None:
                child.send_signal(signal.CTRL_BREAK_EVENT)
                try:
                    child.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    note(f'{name} 종료 확인 실패 PID {child.pid}')
        for profile in profiles:
            home = bridge.profile_path(profile).parent
            for leftover in home.glob(profile + '.*'):  # credential, runner state, lock and CLI log
                if leftover.name.endswith('.cli.log'):
                    shutil.copy2(leftover, work / leftover.name)
                leftover.unlink(missing_ok=True)
        args.record.mkdir(parents=True, exist_ok=True)
        record = args.record / time.strftime('E2E-%Y%m%d-%H%M.md')
        minutes = (time.time() - started) / 60
        record.write_text(f'# Flowroom 종단 시험 {time.strftime("%Y-%m-%d %H:%M")}\n\n'
                          f'- 결과: **{outcome}** ({minutes:.1f}분)\n- 시험 방: 격리 DB·포트 {PORT}, 이 PC의 실제 CLI\n'
                          f'- 배치: Main=claude, ' + ', '.join(f'{s}번 {r}={c}' for s, (r, c) in ROLES.items()) +
                          ', 1~4번 Planner 요청은 브리지 연결로 전송\n- 작업 폴더(로그): `' + str(work) + '`\n\n## 사건 기록\n\n'
                          + '\n'.join(('- ' + l) if not l.startswith('```') else l for l in log_lines) + '\n', encoding='utf-8')
        print(f'기록: {record}')
    return 0 if outcome == 'accepted' else 1


if __name__ == '__main__':
    raise SystemExit(main())
