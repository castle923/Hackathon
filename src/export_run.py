"""Export one room run (record and result files) into a repository folder, e.g. test/run-7/.

Host-only, read-only on the room DB. Writes:
  <out>/README.md       topic, outcome, timeline, spec, tasks, peer reviews
  <out>/result/         Main's integrated result (accepted artifact, else the latest candidate)
  <out>/builders/N/     each builder task's last submission, for comparison
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import time

from artifacts import safe_path
from room_paths import room_db

STAGES = {'spec': '명세 대기', 'work': '구현', 'review': '판정', 'accepted': '채택', 'blocked': '미채택 종료',
          'cancelled': '취소', 'expired': '만료'}
KINDS = {'start': '주제', 'input': '주제 병합', 'spec': '명세', 'delegate': '배정', 'claim': '작업 시작', 'renew': '임대 연장',
         'submit': '제출', 'peer_review': '상호 검토', 'peer_done': '상호 검토 완료', 'candidate': '통합 후보', 'revise': '재작업 지시',
         'decide': '판정', 'ask': '질문', 'answer': '답변', 'cancel': '취소', 'test_report': '시험 보고', 'review': '검토'}


def _when(value):
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(value)) if value else ''


def _files(db, run, digest, slot=None):
    if not digest:
        return None
    query, args = 'SELECT files FROM snapshots WHERE run_id=? AND artifact=?', [run, digest]
    if slot is not None:
        query += ' AND task_id=?'
        args.append(slot)
    row = db.execute(query, args).fetchone()
    return json.loads(row[0]) if row else None


def _write(folder, files):
    for name, text in sorted(files.items()):
        target = folder / safe_path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8', newline='\n')


def export(db_path, run, out):
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError(f'{out} 폴더가 비어 있지 않습니다. 다른 이름을 쓰세요.')
    uri = Path(db_path).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute('SELECT * FROM runs WHERE id=?', (run,)).fetchone()
        if not row:
            raise ValueError(f'실행 #{run}이 없습니다.')
        events = [dict(e) for e in db.execute('SELECT * FROM events WHERE run_id=? ORDER BY id', (run,))]
        for e in events:
            e['body'] = json.loads(e['body'])
        tasks = [dict(t) for t in db.execute('SELECT * FROM tasks WHERE run_id=? ORDER BY id', (run,))]
        decision = next((e for e in reversed(events) if e['kind'] == 'decide'), None)
        accepted = row['stage'] == 'accepted' and decision and decision['body'].get('artifact')
        digest = accepted or row['candidate']
        result = _files(db, run, digest, 0)
        builders = {t['id']: _files(db, run, t['artifact'], t['id']) for t in tasks if t['artifact']}

    out.mkdir(parents=True, exist_ok=True)
    if result:
        _write(out / 'result', result)
    for task in tasks:
        if builders.get(task['id']):
            _write(out / 'builders' / f"{task['assignee']}-task{task['id']}", builders[task['id']])

    spec = next((e for e in events if e['kind'] == 'spec'), None)
    lines = [f"# 실행 #{run} · {row['topic'].splitlines()[0]}", '',
             f"- 결과: **{STAGES.get(row['stage'], row['stage'])}** · 라운드 {row['round']}",
             f"- 결과물: {'채택본' if accepted else '마지막 후보(미채택)' if result else '없음'}"
             + (f" `{digest[:12]}` → `result/` ({len(result)}개 파일)" if result else ''),
             f"- 기간: {_when(events[0]['created_at']) if events else ''} ~ {_when(events[-1]['created_at']) if events else ''}",
             f"- 내보낸 시각: {_when(time.time())}", '', '## 주제', '', row['topic'], '']
    if spec:
        lines += ['## Main 명세', ''] + [f'- {s}' for s in spec['body'].get('sentences', [])] + ['']
    if tasks:
        lines += ['## 작업', '', '| 작업 | 좌석 | 모델 | 상태 | 경로 |', '|---|---|---|---|---|']
        lines += [f"| #{t['id']} {t['title']} | {t['assignee']} | {t['provider']} | {t['status']} | "
                  f"{', '.join(json.loads(t['paths']))} |" for t in tasks] + ['']
    reviews = [e for e in events if e['kind'] == 'peer_review']
    if reviews:
        lines += ['## Builder 상호 검토', '']
        for e in reviews:
            lines += [f"- 좌석 {e['seat']} → 작업 #{e['body'].get('task_id')}: " + ' '.join(e['body'].get('sentences', []))]
        lines.append('')
    if decision:
        lines += ['## Main 판정', '', f"- {decision['body'].get('verdict')}: " + ' '.join(decision['body'].get('sentences', [])), '']
    lines += ['## 기록', '', '| 시각 | 좌석 | 역할 | 사건 |', '|---|---|---|---|']
    lines += [f"| {_when(e['created_at'])[11:]} | {e['seat']} | {e['role']} · {e['provider']} | {KINDS.get(e['kind'], e['kind'])} |"
              for e in events if e['kind'] != 'renew']
    (out / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', type=int)
    parser.add_argument('out', type=Path, help='내보낼 폴더 (비어 있어야 함)')
    parser.add_argument('--db', type=Path, default=None, help='방 DB 경로 (기본: 이 폴더의 .room-state)')
    args = parser.parse_args(argv)
    try:
        print(export(args.db or room_db(), args.run_id, args.out))
    except (ValueError, OSError, sqlite3.Error) as error:
        print(f'내보내기 실패: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
