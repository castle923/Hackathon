"""Offline five-role rehearsal and local Git delivery of the approved CSV fixture."""
import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import anyio
import git_delivery
import rehearsal as base
from artifacts import Artifacts, encode_files
from auth import Auth
from engine import Engine
from server import Hub


PLANNERS = tuple((seat, 'planner', 'gemini') for seat in range(1, 5))
TESTER = (1, 'tester', 'codex')
DOCS = (4, 'docs', 'claude')


def git_command(*args, cwd=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_TERMINAL_PROMPT='0')
    result = subprocess.run(['git', '-c', 'protocol.allow=never', '-c', 'protocol.file.allow=always', *map(str,args)],
                            cwd=cwd, env=env, capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError('Local Git operation failed; delivery paths were preserved.')
    return result.stdout.decode('utf-8').strip()


def delivery(db, *args):
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        code = git_delivery.main(['--db', str(db), *map(str,args)])
    result = json.loads(stdout.getvalue())
    if code:
        raise RuntimeError(f"Local delivery failed: {result.get('error', result.get('state'))}")
    return result


def add_role_profiles(hub, cookies, profiles, credentials):
    with patch.dict(os.environ, TEAM_ROOM_HOME=str(credentials)):
        for seat, role, provider in (TESTER, DOCS):
            status, _, response = base.browser(hub.server_port, '/api/bridge-code', {'role':role, 'provider':provider}, cookies[seat])
            base.check(status == 201, f'Could not issue {role} role.')
            token = base.request(hub.origin, '/api/bridge-exchange', response)['token']
            profile = f'seat-{seat}-{role}-{provider}'
            base.save_profile(profile, hub.origin, token)
            profiles[(seat, role, provider)] = profile


class FiveRoles(base.Rehearsal):
    def __init__(self, profiles, credentials, db, bare):
        super().__init__(profiles, credentials)
        self.db, self.bare, self.binding = db, bare, None

    async def call(self, client, action, **data):
        result = await super().call(client, action, **data)
        if action == 'start' and self.binding is None and result is not None:
            self.binding = delivery(self.db, 'init', result['run_id'], self.bare)
            base.check(self.binding['state'] == 'bound', 'Git target was not bound.')
        return result

    async def review(self, expected_files, round_no, replacement_task):
        if round_no == 1:
            return await super().review(expected_files, round_no, replacement_task)
        async with self.group((base.COORDINATOR, *base.REVIEWERS)) as clients:
            coordinator = clients[base.COORDINATOR]
            digest = (await self.call(coordinator, 'candidate_build'))['artifact']
            base.check(digest == encode_files(expected_files)[0], 'Candidate content mismatch.')
            receipt = await self.call(coordinator, 'verify', artifact=digest)
            base.check(receipt.get('passed') is True and receipt.get('origin') == 'bundled-fixture', 'Fixture verification did not pass.')
            posted = await self.call(coordinator, 'candidate', artifact=digest, evidence=receipt['evidence'])
            reviews, replies = [], []
            for actor in base.REVIEWERS:
                client = clients[actor]
                base.check((await self.call(client, 'artifact_get', artifact=digest))['files'] == expected_files, 'Reviewer saw a different candidate.')
                body = base.prose('수정된 후보 전체를 독립 검토합니다', '제외 접수와 집계 결과를 확인합니다', '같은 해시에 대한 통과 증거를 확인합니다')
                reviews.append((await self.call(client, 'post', kind='review', artifact=digest, verdict='approve', refs=[], sentences=body))['event_id'])
            for index, actor in enumerate(base.REVIEWERS):
                body = base.prose('상대의 검토를 확인했습니다', '정상 집계와 오류 출력을 함께 검토합니다', '같은 후보에 대한 답변을 남깁니다')
                replies.append((await self.call(clients[actor], 'post', kind='reply', artifact=digest, refs=[reviews[1-index]], sentences=body))['event_id'])
            body = base.prose('두 검토와 답변을 모두 확인했습니다', '실제 시험 영수증이 후보와 일치합니다', '시험자와 문서 담당 단계로 전달합니다')
            result = await self.call(coordinator, 'decide', artifact=digest, refs=reviews+replies, verdict='accepted', sentences=body)
            base.check(result['stage'] == 'test', 'Tester gate was skipped.')
            return {'round':posted['round'], 'review_events':reviews, 'reply_events':replies, 'verification':receipt}

    async def complete(self, receipt):
        artifact = receipt['artifact']
        async with self.group((TESTER, DOCS)) as clients:
            tester = clients[TESTER]
            state = await self.call(tester, 'next')
            base.check('test_report' in state['instruction'], 'Tester did not receive its task.')
            body = base.prose('독립 실행의 시험 영수증을 확인했습니다', '정상 CSV와 누락 파일과 단위 시험이 통과했습니다', '동일한 후보 해시의 증거를 보고합니다')
            result = await self.call(tester, 'test_report', artifact=artifact, evidence=receipt['evidence'], passed=True, sentences=body)
            base.check(result['stage'] == 'docs', 'Documentation gate was skipped.')
            markdown = ('# 접수 CSV 집계 사용법\n\n'
                        '합성 접수 CSV를 구역별 처리 완료·대기로 집계합니다. 빈 상태 행은 제외하고 접수 ID를 표준 오류로 알립니다.\n\n'
                        '## 실행\n\n```sh\npython summary_cli.py fixtures/intake.csv\n```\n\n'
                        '표준 출력은 CSV이며, 제공 예제의 제외 접수 T06은 표준 오류에 표시됩니다.\n\n'
                        '## 확인\n\n```sh\npython -m unittest -v test_summary_cli\n```\n\n'
                        '제공 입력은 합성 예제이며 실제 업무 데이터와 운영 환경은 검증하지 않았습니다.\n')
            report = await self.call(clients[DOCS], 'docs_publish', artifact=artifact, markdown=markdown)
            base.check(report['stage'] == 'accepted', 'Documentation was not accepted.')
            return report


async def scenario(hub, cookies, profiles, credentials, db, bare):
    work = FiveRoles(profiles, credentials, db, bare)
    parents, scopes = await work.start_and_delegate()
    await work.build(parents, scopes)
    first = await work.review(base.FIRST_CANDIDATE, 1, parents[0])
    await work.revise(parents[0])
    final = await work.review(base.FILES, 2, parents[0])
    docs = await work.complete(final['verification'])
    state = await work.read_and_revoke(hub, cookies)
    base.check(state['runs'][0]['stage'] == 'accepted' and state['runs'][0]['workflow_version'] == 2, 'v2 final state missing.')
    events = state['events']
    base.check(any(e['kind'] == 'test_report' and e['role'] == 'tester' for e in events), 'Tester event missing.')
    base.check(any(e['kind'] == 'docs_publish' and e['role'] == 'docs' for e in events), 'Docs event missing.')
    return work.run, first, final, docs, len(work.closed_children)


def validate_checkout(directory, run, sync):
    branch = 'main'
    actual = git_command('-C', directory, 'rev-parse', 'HEAD')
    base.check(actual == sync['merge_commit'] == sync['remote_oid'], 'Checkout is not the verified remote merge.')
    base.check(git_command('-C', directory, 'rev-parse', 'HEAD^2') == sync['feature_commit'], 'Merge does not contain the feature commit.')
    base.check(not git_command('-C', directory, 'status', '--porcelain'), 'Checkout is not clean.')
    expected = {**base.FILES, f'docs/flowroom-run-{run}.md': None}
    for name, contents in expected.items():
        path = directory / name
        base.check(path.is_file(), f'Expected file is missing: {name}')
        if contents is not None:
            base.check(path.read_text(encoding='utf-8') == contents, f'File differs: {name}')
    env = {key:value for key,value in os.environ.items() if key.upper() in {'SYSTEMROOT','WINDIR','TEMP','TMP','PATH','LANG'}}
    env['PYTHONIOENCODING'] = 'utf-8'
    def run_python(*args):
        return subprocess.run([sys.executable, '-B', '-X', 'utf8', *args], cwd=directory, env=env, text=True, encoding='utf-8', capture_output=True, timeout=15)
    suite = run_python('-m', 'unittest', '-v', 'test_summary_cli')
    base.check(suite.returncode == 0 and 'test_mixed_status' in suite.stderr, 'Fresh checkout unit tests failed.')
    fixture = run_python('summary_cli.py', 'fixtures/intake.csv')
    base.check(fixture.returncode == 0 and fixture.stdout.splitlines() == ['구역,처리 완료,대기', 'A,1,1', 'B,2,1'] and 'T06' in fixture.stderr, 'Fresh checkout fixture failed.')
    missing = run_python('summary_cli.py', 'missing.csv')
    base.check(missing.returncode != 0 and not missing.stdout and bool(missing.stderr.strip()), 'Missing file check failed.')
    return {'branch':branch, 'head':actual, 'feature_commit':sync['feature_commit'], 'merge_commit':sync['merge_commit'],
            'remote_oid':sync['remote_oid'], 'delivery_state':sync['state'],
            'source_fixture':'passed', 'missing_file':'passed', 'unit_tests':'passed', 'clean_checkout':True}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Five-role offline CSV project delivery')
    parser.add_argument('--project-dir', required=True, type=Path)
    args = parser.parse_args(argv)
    directory = args.project_dir.resolve()
    bare = directory.with_name(directory.name + '-origin.git')
    evidence = directory.with_name(directory.name + '-evidence.json')
    if not directory.parent.is_dir() or directory.exists() and (not directory.is_dir() or any(directory.iterdir())) or bare.exists() or evidence.exists():
        raise ValueError('Use a new or empty project directory and unused sibling origin/evidence paths.')
    base.MAINS = PLANNERS
    base.COORDINATOR = PLANNERS[3]
    with tempfile.TemporaryDirectory(prefix='flowroom-project-rehearsal-') as folder:
        db, credentials = Path(folder) / 'room.db', Path(folder) / 'credentials'
        with Hub(db, 'http://127.0.0.1', 0, Engine(db), Artifacts(db)) as hub:
            hub.origin = hub.local_origin
            hub.host_header = hub.local_host
            worker = threading.Thread(target=hub.serve_forever, args=(0.02,), name='project-rehearsal-hub')
            worker.start()
            try:
                cookies, profiles = base.pair_profiles(hub, db, credentials)
                add_role_profiles(hub, cookies, profiles, credentials)
                run, first, final, docs, bridges = anyio.run(scenario, hub, cookies, profiles, credentials, db, bare)
                sync = delivery(db, 'sync', run)
                base.check(sync['state'] == 'synced', 'Local Git push was not verified.')
                git_command('clone', '--no-local', '--branch', 'main', '--', bare, directory)
                verification = validate_checkout(directory, run, sync)
            finally:
                hub.shutdown()
                worker.join(timeout=3)
                base.check(not worker.is_alive(), 'Rehearsal server did not stop.')
    base.check(not Path(folder).exists(), 'Temporary DB or credentials remain.')
    report = {'mode':'synthetic role messages through local MCP/HTTP; no provider calls', 'run_id':run, 'workflow_version':2,
              'first_candidate':{'artifact':first['verification']['artifact'], 'passed':first['verification']['passed']},
              'final_candidate':{'artifact':final['verification']['artifact'], 'passed':final['verification']['passed'], 'checks':final['verification']['checks']},
              'docs_sha256':docs['docs_sha256'], 'docs_path':docs['path'], 'git':verification,
              'closed_mcp_children':bridges, 'temporary_credentials_removed':True, 'hub_stopped':True}
    with evidence.open('x', encoding='utf-8', newline='\n') as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write('\n')
    print(json.dumps({'result':'passed', 'run_id':run, 'head':verification['head'], 'tests':'passed', 'external_provider_calls':0}))


if __name__ == '__main__':
    main()
