"""Host-only: after Main accepts a run, upload its result to the team GitHub repository and merge it.

For every accepted direct run that is not published yet, in a dedicated clone (never the developer's checkout):
  1. branch results/run-N from the latest origin/main
  2. export the run (record + Main's integrated result + builder submissions) into test/run-N/
  3. commit, push, open a pull request and merge it with the GitHub CLI (gh)
Progress is kept in the room DB table `publications`, which the dashboard shows next to the result.
"""
import argparse
import json
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

import export_run
from room_paths import room_db

SCHEMA = """CREATE TABLE IF NOT EXISTS publications(
    run_id INTEGER PRIMARY KEY, state TEXT NOT NULL, folder TEXT, pr_url TEXT, merge_commit TEXT,
    error TEXT, updated_at REAL NOT NULL)"""
POLL_SECONDS = 60


def log(message):
    print(time.strftime('[%H:%M:%S] ') + message, flush=True)


def _record(db_path, run, state, **fields):
    with closing(sqlite3.connect(db_path, timeout=10)) as db, db:
        db.execute(SCHEMA)
        db.execute('INSERT INTO publications(run_id,state,folder,pr_url,merge_commit,error,updated_at) VALUES(?,?,?,?,?,?,?) '
                   'ON CONFLICT(run_id) DO UPDATE SET state=excluded.state, folder=COALESCE(excluded.folder,folder), '
                   'pr_url=COALESCE(excluded.pr_url,pr_url), merge_commit=COALESCE(excluded.merge_commit,merge_commit), '
                   'error=excluded.error, updated_at=excluded.updated_at',
                   (run, state, fields.get('folder'), fields.get('pr_url'), fields.get('merge_commit'), fields.get('error'), time.time()))


def pending_runs(db_path):
    """Accepted direct runs that have no finished (merged) publication."""
    with closing(sqlite3.connect(db_path, timeout=10)) as db:
        db.execute(SCHEMA)
        return [row[0] for row in db.execute(
            "SELECT id FROM runs WHERE stage='accepted' AND workflow_version=3 AND id NOT IN "
            "(SELECT run_id FROM publications WHERE state='merged') ORDER BY id")]


def _run(args, cwd, check=True):
    result = subprocess.run(args, cwd=cwd, text=True, encoding='utf-8', errors='replace', capture_output=True, timeout=300)
    if check and result.returncode:
        raise RuntimeError(f"{' '.join(args[:3])} 실패: {(result.stderr or result.stdout).strip()[-300:]}")
    return result.stdout.strip()


def ensure_clone(remote, clone):
    if not (clone / '.git').is_dir():
        clone.parent.mkdir(parents=True, exist_ok=True)
        _run(['git', 'clone', '--quiet', remote, str(clone)], clone.parent)
    _run(['git', 'fetch', '--quiet', 'origin'], clone)


def publish(db_path, run, remote, clone, gh='gh'):
    """Publish one accepted run; returns the merged pull request URL."""
    clone = Path(clone)
    ensure_clone(remote, clone)
    folder = f'test/run-{run}'
    branch = f'results/run-{run}'
    # A retry picks up where the last attempt stopped: a pull request that was opened (or even merged) is reused,
    # never opened again, so a failed merge does not turn into "already exists" on every later try.
    existing = existing_pr(clone, branch, gh)
    if existing and existing['state'] == 'MERGED':
        return _merged(db_path, run, clone, folder, existing['url'])
    if existing and existing['state'] == 'OPEN':
        url = existing['url']
    else:
        _run(['git', 'checkout', '--quiet', '-B', branch, 'origin/main'], clone)
        if (clone / folder).exists():
            shutil.rmtree(clone / folder)  # a retry after a failed push: rebuild the folder from the room DB
        export_run.export(db_path, run, clone / folder)
        _run(['git', 'add', '--', folder], clone)
        if not _run(['git', 'diff', '--cached', '--name-only'], clone):
            return _merged(db_path, run, clone, folder, None)  # main already has exactly this result
        topic = export_run_topic(db_path, run)
        _run(['git', 'commit', '--quiet', '-m', f'Add result of room run #{run}: {topic}\n\nExported by Flowroom after Main accepted the run.'], clone)
        _run(['git', 'push', '--quiet', '--force-with-lease', '-u', 'origin', branch], clone)
        _record(db_path, run, 'publishing', folder=folder)
        url = _run([gh, 'pr', 'create', '--base', 'main', '--head', branch, '--title', f'결과물: 실행 #{run} {topic}',
                    '--body', f'Main이 채택한 실행 #{run}의 결과물입니다. `{folder}/README.md`에 명세·작업·판정 기록이 있고, '
                              f'`{folder}/result/`가 Main 통합본입니다.\n\nFlowroom 호스트가 자동으로 올렸습니다.'], clone)
    _record(db_path, run, 'publishing', folder=folder, pr_url=url)
    _run([gh, 'pr', 'merge', url, '--merge', '--delete-branch'], clone)
    return _merged(db_path, run, clone, folder, url)


def existing_pr(clone, branch, gh='gh'):
    """The latest pull request from this results branch, open or merged, as {'url', 'state'}; None if there is none."""
    found = json.loads(_run([gh, 'pr', 'list', '--head', branch, '--state', 'all', '--json', 'url,state',
                             '--limit', '10'], clone) or '[]')
    for state in ('MERGED', 'OPEN'):
        match = next((pr for pr in found if pr.get('state') == state), None)
        if match:
            return match
    return None


def _merged(db_path, run, clone, folder, url):
    _run(['git', 'fetch', '--quiet', 'origin'], clone)
    commit = _run(['git', 'rev-parse', 'origin/main'], clone)
    _record(db_path, run, 'merged', folder=folder, pr_url=url, merge_commit=commit, error=None)
    return url or f'{folder} (main에 이미 반영됨)'


def export_run_topic(db_path, run):
    with closing(sqlite3.connect(db_path, timeout=10)) as db:
        topic = db.execute('SELECT topic FROM runs WHERE id=?', (run,)).fetchone()[0]
    return topic.splitlines()[0][:60]


def watch(db_path, remote, clone, poll=POLL_SECONDS, rounds=None):
    log(f'채택된 실행의 결과물을 {remote} 의 test/ 폴더로 올립니다. 종료: Ctrl+C')
    while rounds is None or rounds > 0:
        rounds = None if rounds is None else rounds - 1
        for run in pending_runs(db_path):
            try:
                log(f'실행 #{run} 결과물 업로드 시작')
                log(f'실행 #{run} 병합 완료: {publish(db_path, run, remote, clone)}')
            except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
                _record(db_path, run, 'failed', error=str(error)[:300])
                log(f'실행 #{run} 업로드 실패, 다음 확인 때 다시 시도합니다: {error}')
        if rounds != 0:
            time.sleep(poll)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--remote', required=True, help='결과물을 올릴 GitHub 저장소 주소')
    parser.add_argument('--clone', type=Path, default=Path.home() / 'Flowroom' / 'publish' / 'repo', help='전용 작업 사본 위치')
    parser.add_argument('--db', type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        watch(args.db or room_db(), args.remote, args.clone)
    except KeyboardInterrupt:
        log('결과물 업로드를 종료합니다.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
