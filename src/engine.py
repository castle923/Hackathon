import hashlib
from contextlib import closing
import json
import os
import re
import secrets
import sqlite3
import time
from artifacts import Artifacts, safe_path, encode_files

ACTIVITY_TTL = 90
DIRECT_ROUNDS = 10  # main may re-order rework this many times in a direct run before it must decide.
MAX_SEATS = 10  # member seats 1..10; seat 0 is the central main agent
MERGE_SECONDS = int(os.environ.get('FLOWROOM_MERGE_SECONDS', '0'))  # 0: main writes the spec as soon as a topic arrives; >0 waits to merge more topics.
FREEZE_AT = os.environ.get('FLOWROOM_FREEZE_AT', '17:00')  # local HH:MM after which main converges; '' turns it off.
DECIDE_BY = os.environ.get('FLOWROOM_DECIDE_BY', '16:45')  # local HH:MM after which main must close with what it has; '' turns it off.
PEER_UNTIL = os.environ.get('FLOWROOM_PEER_UNTIL', '16:00')  # local HH:MM after which builders skip peer review; '' keeps it all day.
PEER_WAIT_SECONDS = 20 * 60  # peer review is dropped if it is not finished this long after the last builder submitted.
BUILDER_WAIT_SECONDS = int(os.environ.get('FLOWROOM_BUILDER_WAIT_MINUTES', '40') or 0) * 60  # after a round's first submission main stops waiting for the rest; 0 waits for all
LIMIT_SEEN_SECONDS = 120  # a runner that reported a plan limit this recently is treated as out of service
SILENT_SECONDS = 5 * 60  # a builder runner (it reports every poll, ~15 s) that has said nothing this long has left the room
EVENT_DATE = os.environ.get('FLOWROOM_EVENT_DATE', '')  # YYYY-MM-DD: the clock rules above apply only that day; '' applies them every day.


def _past(clock, now=None):
    """True once the local time reaches clock (HH:MM); an empty or malformed clock is never reached.
    With EVENT_DATE set the rules hold only on that day, so an evening rehearsal before it runs the normal flow."""
    if not clock:
        return False
    try:
        hour, minute = (int(part) for part in clock.split(':'))
    except ValueError:
        return False
    local = time.localtime(now if now is not None else time.time())
    if EVENT_DATE and time.strftime('%Y-%m-%d', local) != EVENT_DATE:
        return False
    return (local.tm_hour, local.tm_min) >= (hour, minute)


def decision_due(now=None):
    """Past the decision deadline: main closes the run with its best result so the team has something to submit."""
    return _past(DECIDE_BY, now)


def decide_note(now=None):
    if not decision_due(now):
        return ''
    return (f' 판정 마감({DECIDE_BY})이 지났습니다. 새 작업을 배정하거나 revise하지 말고 지금까지의 결과(제출된 Builder 결과물과 workspace/)로 '
            '바로 통합 후보를 내고 decide하세요. 의도대로 작동하면 accepted, 아니면 blocked로 끝내도 대시보드에서 마지막 후보를 받을 수 있습니다.')


def waited_out(db, run, now=None):
    """In a direct run, some builders submitted this round but the rest are still out after BUILDER_WAIT_SECONDS.
    Main then integrates without them, so one stalled seat (plan limit, sleeping laptop, lost network) cannot hold the run."""
    if not BUILDER_WAIT_SECONDS:
        return False
    row = db.execute('SELECT workflow_version,stage FROM runs WHERE id=?', (run,)).fetchone()
    if not row or row[0] != 3 or row[1] != 'work':
        return False
    statuses = [r[0] for r in db.execute('SELECT status FROM tasks WHERE run_id=?', (run,))]
    if not statuses or all(s == 'done' for s in statuses):
        return False
    last = db.execute("SELECT id,kind,created_at FROM events WHERE run_id=? AND kind IN ('spec','revise','peer_done') ORDER BY id DESC LIMIT 1", (run,)).fetchone()
    since = last[0] if last else 0
    first = db.execute("SELECT MIN(created_at) FROM events WHERE run_id=? AND kind='submit' AND id>?", (run, since)).fetchone()[0]
    if first is None and last and last[1] in ('revise', 'peer_done'):
        # Reopened work already has a submitted version, so the clock starts at the reopening: if no builder
        # resubmits at all (every seat left or hit its limit), main still integrates the earlier submissions.
        first = last[2]
    now = time.time() if now is None else now
    return first is not None and now - first >= BUILDER_WAIT_SECONDS


def freeze_note(now=None):
    """Extra instruction for main once the submission freeze time has passed (hackathon deadline 17:30)."""
    if not _past(FREEZE_AT, now):
        return ''
    return (f' 제출 동결 시각({FREEZE_AT})이 지났습니다. 새 기능을 배정하지 말고 통합·버그 수정·README 근거 정리만 하세요.'
            ' 의도대로 작동하는 후보가 있으면 이번 라운드에 decide(accepted)하세요.')


class Engine:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        with closing(self.connect()) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, topic TEXT NOT NULL, stage TEXT NOT NULL, candidate TEXT, round INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, seat INTEGER NOT NULL, role TEXT NOT NULL, provider TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, parent_id INTEGER, title TEXT NOT NULL, paths TEXT NOT NULL, assignee INTEGER NOT NULL, provider TEXT NOT NULL, status TEXT NOT NULL, lease TEXT, expires REAL, artifact TEXT);
                CREATE TABLE IF NOT EXISTS requests(seat INTEGER NOT NULL, request_id TEXT NOT NULL, digest TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(seat, request_id));
                CREATE TABLE IF NOT EXISTS activities(run_id INTEGER NOT NULL, seat INTEGER NOT NULL, role TEXT NOT NULL, provider TEXT NOT NULL, state TEXT NOT NULL, expires REAL NOT NULL, PRIMARY KEY(run_id,seat,role,provider));
                CREATE TABLE IF NOT EXISTS run_documents(run_id INTEGER PRIMARY KEY, candidate TEXT NOT NULL, path TEXT NOT NULL, markdown TEXT NOT NULL, sha256 TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS questions(id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, seat INTEGER NOT NULL, role TEXT NOT NULL, provider TEXT NOT NULL, stage TEXT NOT NULL, round INTEGER NOT NULL, question TEXT NOT NULL, answer TEXT, answer_event INTEGER, action_key TEXT);
            ''')
            if 'deadline' not in {r['name'] for r in db.execute('PRAGMA table_info(runs)')}:
                db.execute('ALTER TABLE runs ADD COLUMN deadline REAL')
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='clear_legacy_run_deadline'").fetchone():
                # A running host or LAN listener may still insert its old 45-minute deadline.
                db.executescript('''
                    BEGIN IMMEDIATE;
                    CREATE TRIGGER IF NOT EXISTS clear_legacy_run_deadline AFTER INSERT ON runs
                    WHEN NEW.deadline IS NOT NULL AND NEW.stage NOT IN ('accepted','blocked','cancelled')
                    BEGIN
                        UPDATE runs SET deadline=NULL WHERE id=NEW.id;
                    END;
                    UPDATE runs SET deadline=NULL
                    WHERE deadline IS NOT NULL AND stage NOT IN ('accepted','blocked','cancelled');
                    COMMIT;
                ''')
            if 'created_at' not in {r['name'] for r in db.execute('PRAGMA table_info(events)')}:
                db.execute('ALTER TABLE events ADD COLUMN created_at REAL')
            if 'base_artifact' not in {r['name'] for r in db.execute('PRAGMA table_info(runs)')}:
                db.execute('ALTER TABLE runs ADD COLUMN base_artifact TEXT')
            if 'workflow_version' not in {r['name'] for r in db.execute('PRAGMA table_info(runs)')}:
                db.execute('ALTER TABLE runs ADD COLUMN workflow_version INTEGER NOT NULL DEFAULT 1')
            if 'action_key' not in {r['name'] for r in db.execute('PRAGMA table_info(questions)')}:
                db.execute('ALTER TABLE questions ADD COLUMN action_key TEXT')
            if 'hidden' not in {r['name'] for r in db.execute('PRAGMA table_info(runs)')}:
                db.execute('ALTER TABLE runs ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0')

    @staticmethod
    def _coordinator(db, row, seat, role, provider):
        # v3 (direct requests) is led by the central Main Agent (seat 0); v1/v2 keep the fixed 4th Gemini seat.
        if row is not None and row['workflow_version'] == 3:
            return seat == 0 and role == 'main'
        return seat == 4 and role in ('main', 'planner') and provider == 'gemini'

    def connect(self):
        db = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=10000')
        return db

    @staticmethod
    def sentences(data, minimum=15):
        values = data.get('sentences')
        if not isinstance(values, list) or not minimum <= len(values) <= 20 or any(not isinstance(s, str) or not 1 <= len(s.strip()) <= 500 or '\n' in s or '\r' in s or not re.search(r'[.!?。！？]$', s.strip()) or re.search(r'[.!?。！？]\s+\S', s.strip()) for s in values):
            raise ValueError(f'실질 발언은 마침표가 있는 문장 {minimum}~20개가 필요합니다.')
        return values

    @staticmethod
    def sha(value):
        if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
            raise ValueError('산출물은 소문자 SHA-256이어야 합니다.')
        return value

    def call(self, seat, role, provider, action, data, *, guard=None):
        if type(seat) is int and (seat, role, provider) == (0, 'host', 'host'):
            if action not in ('start', 'read', 'answer'):
                raise PermissionError('이 작업에는 팀원 역할이 필요합니다.')
        elif type(seat) is int and seat == 0 and role == 'main' and provider in ('gemini', 'codex', 'claude'):
            pass  # central Main Agent, outside the four member seats
        elif (type(seat) is not int or seat not in range(1, MAX_SEATS + 1)
              or role not in ('main', 'planner', 'builder', 'reviewer', 'tester', 'docs')
              or provider not in (('gemini',) if role in ('main', 'planner') else ('codex', 'claude'))):
            raise PermissionError('유효하지 않은 참여자 또는 역할입니다.')
        if not isinstance(data, dict) or not isinstance(action, str):
            raise ValueError('요청 형식이 잘못되었습니다.')
        with closing(self.connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                if action in ('read', 'next', 'runner_next'):
                    if action == 'runner_next':
                        result = self._runner_next(db, seat, role, provider, data)
                    else:
                        result = self._read(db, data, include_hidden=role == 'host')
                    if action == 'next':
                        job = self._runner_next(db, seat, role, provider, data)
                        result.update({'instruction': job['instruction'], 'actor': job['actor'], 'next_action': job})
                else:
                    request_id = data.get('request_id')
                    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
                        raise ValueError('request_id가 필요합니다.')
                    try:
                        encoded = json.dumps([role, provider, action, data], sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
                    except (TypeError, ValueError):
                        raise ValueError('요청은 JSON 형식이어야 합니다.') from None
                    if len(encoded) > 32000:
                        raise ValueError('요청 크기 한도를 초과했습니다.')
                    digest = hashlib.sha256(encoded).hexdigest()
                    old = db.execute('SELECT digest,result FROM requests WHERE seat=? AND request_id=?', (seat, request_id)).fetchone()
                    if old:
                        if old['digest'] != digest:
                            raise RuntimeError('request_id가 다른 요청에 사용되었습니다.')
                        result = json.loads(old['result'])
                    else:
                        checked = guard(seat, role, provider, action, data) if guard else data
                        result = self._change(db, seat, role, provider, action, checked)
                        db.execute('INSERT INTO requests VALUES(?,?,?,?)', (seat, request_id, digest, json.dumps(result, ensure_ascii=False)))
                db.commit()
                return result
            except Exception:
                db.rollback()
                raise

    def set_hidden(self, run_id, hidden):
        """Host-only: hide a run from every list (agents stop following it) or show it again. Nothing is deleted."""
        if type(run_id) is not int or run_id < 1 or type(hidden) is not bool:
            raise ValueError('run_id와 hidden(true/false)이 필요합니다.')
        with closing(self.connect()) as db:
            if not db.execute('UPDATE runs SET hidden=? WHERE id=?', (int(hidden), run_id)).rowcount:
                raise ValueError('실행을 찾을 수 없습니다.')
        return {'run_id': run_id, 'hidden': hidden}

    def _read(self, db, data, include_hidden=False):
        after = data.get('after', 0)
        limit = data.get('limit', 30)
        run_id = data.get('run_id')
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 50 or (run_id is not None and (type(run_id) is not int or run_id < 1)):
            raise ValueError('조회 커서 또는 run_id가 잘못되었습니다.')
        where = ' WHERE id=?' if run_id is not None else ''
        params = (run_id,) if run_id is not None else ()
        # Hidden runs are left out for agents and members; only the host sees them (flagged) to show them again.
        shown = '' if include_hidden else (' AND' if where else ' WHERE') + ' hidden=0'
        runs = [dict(r) for r in db.execute('SELECT id,topic,stage,deadline,round,candidate,base_artifact,workflow_version,hidden FROM runs' + where + shown, params)]
        for r in runs:
            if r['stage'] not in ('accepted', 'blocked', 'cancelled') and r['deadline'] is not None and r['deadline'] <= time.time():
                r['stage'] = 'expired'
        events = [dict(r) for r in db.execute('SELECT * FROM events WHERE id>?' + (' AND run_id=?' if run_id is not None else '')
                                               + ('' if include_hidden else ' AND run_id NOT IN (SELECT id FROM runs WHERE hidden=1)')
                                               + ' ORDER BY id LIMIT ?', (after,) + params + (limit,))]
        for e in events:
            e['body'] = json.loads(e['body'])
        tasks = [dict(r) for r in db.execute('SELECT id,run_id,parent_id,title,paths,assignee,provider,status,expires,artifact FROM tasks' + (' WHERE run_id=?' if run_id is not None else ''), params)]
        for t in tasks:
            t['paths'] = json.loads(t['paths'])
        now = time.time()
        questions = []
        for q in db.execute('SELECT q.id,q.run_id,q.seat,q.role,q.provider,q.question,q.answer,q.stage,q.round,r.stage AS current_stage,r.round AS current_round,r.deadline FROM questions q JOIN runs r ON r.id=q.run_id' + (' WHERE q.run_id=?' if run_id is not None else '') + ' ORDER BY q.id', params):
            item = {key:q[key] for key in ('id','run_id','seat','role','provider','question','answer')}
            stale = q['stage'] != q['current_stage'] or q['round'] != q['current_round'] or q['current_stage'] in ('accepted','blocked','cancelled') or (q['deadline'] is not None and q['deadline'] <= now)
            item['status'] = 'answered' if q['answer'] is not None else 'stale' if stale else 'pending'
            questions.append(item)
        activities = [dict(a) for a in db.execute("SELECT a.run_id,a.seat,a.role,a.provider,a.state,a.expires FROM activities a JOIN runs r ON r.id=a.run_id WHERE a.expires>? AND r.stage NOT IN ('accepted','blocked','cancelled') AND (r.deadline IS NULL OR r.deadline>?)" + (' AND a.run_id=?' if run_id is not None else '') + ' ORDER BY a.run_id,a.seat,a.role,a.provider', (now, now) + params)]
        return {'runs': runs, 'events': events, 'tasks': tasks, 'activities': activities, 'questions': questions, 'next_cursor': events[-1]['id'] if events else after}

    def _runner_next(self, db, seat, role, provider, data):
        run = data.get('run_id')
        if type(run) is not int or run < 1:
            raise ValueError('next에는 run_id가 필요합니다.')
        row = db.execute('SELECT * FROM runs WHERE id=?', (run,)).fetchone()
        if not row:
            raise ValueError('작업을 찾을 수 없습니다.')
        stage = row['stage']
        now = time.time()
        active = stage not in ('accepted', 'blocked', 'cancelled') and (row['deadline'] is None or row['deadline'] > now)
        instruction = f'현재 단계: {stage}. 다른 참여자를 기다리세요.' if active else '실행이 종료되었거나 시간이 만료되었습니다.'
        action, task_id, discriminator = None, None, ''
        prepared_candidate = None
        prepared_receipt = None
        coordinator = self._coordinator(db, row, seat, role, provider)
        allowed_planner = role == 'main' or (role == 'planner' and row['workflow_version'] in (2, 3))
        direct = row['workflow_version'] == 3
        if seat == 0 and role == 'main' and not direct:
            active = False  # the central Main Agent only leads direct runs; older runs keep their own seats.
            instruction = '중앙 Main Agent는 직접 요청 실행만 처리합니다.'
        if active and direct and stage == 'spec' and coordinator:
            inputs = list(db.execute("SELECT seat,created_at FROM events WHERE run_id=? AND kind IN ('start','input')", (run,)))
            last = max((e['created_at'] or 0) for e in inputs) if inputs else 0
            if len({e['seat'] for e in inputs}) >= MAX_SEATS or now - last >= MERGE_SECONDS:
                action, discriminator = 'spec', str(len(inputs))
                instruction = ('references의 start·input 요청을 모두 읽고 하나의 명세로 병합하세요. 목표·범위·파일·완료 기준과 '
                               'Builder·Tester·Reviewer 각각에게 전달할 내용을 구분해 spec으로 작성하세요.')
            else:
                instruction = f'다른 팀원의 요청을 모으는 중입니다. 마지막 요청 후 {MERGE_SECONDS}초가 지나거나 {MAX_SEATS}개 좌석이 모두 요청하면 명세를 작성합니다.'
        elif active and direct and stage == 'work' and coordinator:
            tasks = list(db.execute('SELECT id,status,provider,parent_id FROM tasks WHERE run_id=?', (run,)))
            orphaned = self._orphaned_tasks(db, run)
            limited = [i for i in self._limited_tasks(db, run, now) if i not in orphaned]
            silent = [i for i in self._silent_tasks(db, run, now) if i not in orphaned and i not in limited]
            due = decision_due(now)
            waited = waited_out(db, run, now)
            if (orphaned or limited or silent) and not due and not waited:
                stalled = sorted(orphaned + limited + silent)
                action, discriminator = 'delegate', 'reassign-' + '-'.join(map(str, stalled))
                reasons = []
                if orphaned:
                    reasons.append(f'연결이 끊긴 좌석의 작업 {", ".join("#" + str(i) for i in orphaned)}')
                if limited:
                    reasons.append(f'사용량 한도에 걸린 Builder의 작업 {", ".join("#" + str(i) for i in limited)}')
                if silent:
                    reasons.append(f'러너 신호가 {SILENT_SECONDS // 60}분 넘게 끊긴 Builder의 작업 {", ".join("#" + str(i) for i in silent)}')
                instruction = (' / '.join(reasons) + '을 room_delegate(run_id, request_id, task_id, assignee, provider)로 '
                               '한도에 걸리지 않고 러너가 응답하는 다른 Builder에게 다시 배정하세요. 맡길 Builder가 없으면 배정하지 말고 기다리세요.')
            elif not tasks and due:
                action, instruction, discriminator = 'candidate', ('판정 마감이 지나 Builder에게 배정하지 않습니다. 하위 에이전트로 workspace/에서 '
                                                                   '명세의 핵심 기능만 구현·실행 확인한 뒤 room_main_put(files)으로 올리고 room_candidate를 제출하세요.'
                                                                   + freeze_note(now) + decide_note(now)), 'due-empty'
            elif not tasks:
                action, instruction, discriminator = 'delegate', ('명세를 연결된 모든 Builder에게 각자의 폴더 경로(예: builder-1/)로 배정해 '
                                                                  '같은 주제를 병렬로 구현하게 하세요.' + freeze_note(now)), 'empty'
            elif not due and not waited and not all(t['status'] == 'done' for t in tasks) and not self._reference_done(db, run, row['round']):
                action, discriminator = 'reference', f"round-{row['round']}"
                instruction = ('Builder가 구현하는 동안 하위 에이전트로 같은 명세를 준비하세요: sonnet-coder는 workspace/에 기준 구현을, '
                               'opus-worker는 완료 기준·심사 기준(A~D)별 시험 항목과 실행 스크립트를 만듭니다. 기준 구현을 실제로 실행해 확인한 뒤 '
                               "room_post(kind='reference', sentences=[무엇을 만들었고 시험 결과가 어땠는지])로 보고하세요. "
                               'Builder 결과물이 모두 오면 통합 차례가 옵니다.' + freeze_note(now))
            elif all(t['status'] == 'done' for t in tasks) and self._peer_pending(db, row, now):
                instruction = 'Builder들이 서로의 결과물을 검토하고 있습니다. 검토와 개선 재제출이 끝나면 통합 차례가 옵니다.'
            elif all(t['status'] == 'done' for t in tasks) or due or waited:
                action, instruction = 'candidate', ('Builder 결과물(room_artifact_get)과 workspace/ 기준 구현을 비교해 좋은 부분만 골라 '
                                                    '하나의 프로젝트로 통합하세요(통합은 sonnet-coder, 실행 확인은 opus-worker). '
                                                    'builder-N/ 폴더 구조는 남기지 말고 최종 프로젝트 하나만 room_main_put(files)으로 올린 뒤 '
                                                    '받은 artifact로 room_candidate를 제출하세요.' + freeze_note(now) + decide_note(now))
                if (due or waited) and not all(t['status'] == 'done' for t in tasks):
                    pending = ', '.join('#' + str(t['id']) for t in tasks if t['status'] != 'done')
                    instruction += (f' 아직 제출하지 않은 작업({pending})은 기다리지 말고 제출된 결과와 workspace/ 기준 구현으로 통합하세요.'
                                    ' 상호 검토나 수정 요청으로 다시 열린 작업은 그 전에 제출한 결과물(작업의 artifact)을 씁니다.')
                if row['round'] == 0 and not self._peer_state(db, run, 0)[0] and db.execute(
                        "SELECT 1 FROM events WHERE run_id=? AND kind='peer_review'", (run,)).fetchone():
                    # Peer review was cut short: builders never got to apply it, so main uses it while integrating.
                    instruction += ' 상호 검토가 끝나지 못했습니다. references의 peer_review 의견을 통합에 반영하세요.'
                discriminator = ('due-' if due else 'waited-' if waited and not all(t['status'] == 'done' for t in tasks) else '') + hashlib.sha256(json.dumps([dict(t) for t in tasks], sort_keys=True).encode()).hexdigest()[:16]
        elif active and direct and stage == 'review':
            current = [dict(e) for e in db.execute("SELECT id,seat,provider,kind,body FROM events WHERE run_id=? AND kind IN ('review','test_report')", (run,)) if json.loads(e['body']).get('round') == row['round']]
            reviews = [e for e in current if e['kind'] == 'review']
            reports = [e for e in current if e['kind'] == 'test_report']
            independent = not db.execute('SELECT 1 FROM tasks WHERE run_id=? AND assignee=?', (run, seat)).fetchone()
            if role == 'tester' and independent:
                if len(reports) < 2 and not any(e['seat'] == seat and e['provider'] == provider for e in reports):
                    action, instruction = 'test_report', ('room_artifact_get으로 현재 후보를 받아 명세의 완료 기준대로 시험하고, '
                                                          'passed(true/false)와 결과 문장을 test_report로 제출하세요.')
            elif role == 'reviewer' and independent:
                if not reports:
                    instruction = 'Tester의 시험 보고를 기다리세요.'
                elif len(reviews) < 2 and not any(e['seat'] == seat and e['provider'] == provider for e in reviews):
                    action, instruction = 'review', ('Builder 제출, Tester 시험 보고, 현재 후보를 취합해 명세와 다른 점을 정리하고 '
                                                     'review(approve 또는 block)로 main에게 보고하세요. refs에 test_report ID를 넣으세요.')
                    discriminator = str(max(e['id'] for e in reports))
            elif coordinator:
                action, instruction = 'decide', ('Builder들의 제출물과 내 하위 에이전트 결과를 room_artifact_get으로 받아 직접 실행·시험하고 '
                                                 '요청 목표와 심사 기준(A~D)에 대조하세요. 일치하면 decide(accepted, refs=현재 라운드 보고 전부), '
                                                 '허점이 있으면 revise로 고칠 점을 구체적으로 적어 다시 배정하세요.' + freeze_note(now) + decide_note(now))
                discriminator = str(max((e['id'] for e in current), default=0))
        elif active and direct and stage == 'work' and role == 'builder' and (peer := self._peer_job(db, row, seat, provider)):
            action, discriminator = 'peer_review', str(peer['target'])
            instruction = (f"상호 검토 차례입니다. 다른 Builder의 작업 {peer['target']} 결과물을 room_artifact_get(artifact={peer['artifact']})으로 받아 "
                           f"직접 실행해 보고, 잘된 점과 고칠 점을 room_post(kind='peer_review', task_id={peer['target']}, sentences)로 남기세요. "
                           '남의 파일은 고치지 않습니다.')
        elif active and direct and not (stage == 'work' and role == 'builder'):
            pass
        elif active and stage in ('proposal', 'rebuttal') and allowed_planner:
            if not db.execute('SELECT 1 FROM events WHERE run_id=? AND seat=? AND kind=?', (run, seat, stage)).fetchone():
                action, instruction = stage, f'{stage} 발언을 작성하세요.'
        elif active and stage == 'spec' and coordinator and allowed_planner:
            action, instruction = 'spec', '종합안 spec을 작성하세요.'
        elif active and stage == 'work' and role == 'builder' and direct and decision_due(now):
            instruction = '판정 마감이 지나 Main이 지금까지 제출된 결과로 통합합니다. 새 작업을 시작하지 마세요.'
        elif active and stage == 'work' and role == 'builder':
            tasks = list(db.execute("SELECT * FROM tasks WHERE run_id=? AND assignee=? AND provider=? AND status!='done' ORDER BY id", (run, seat, provider)))
            for task in tasks:
                claimed = task['status'] == 'claimed' and task['expires'] is not None and task['expires'] > now
                if db.execute("SELECT 1 FROM tasks WHERE parent_id=? AND status!='done'", (task['id'],)).fetchone():
                    instruction = f"작업 {task['id']}의 하위 작업을 기다리세요."
                    continue
                task_id = task['id']
                last = db.execute("SELECT COALESCE(MAX(id),0) FROM events WHERE run_id=? AND kind='claim' AND json_extract(body,'$.task_id')=?", (run, task_id)).fetchone()[0]
                if claimed:
                    instruction = f"작업 {task_id}은 기존 임대가 유효합니다. 기존 세션의 lease를 사용하거나 기존 claim request_id를 재시도하고, 없다면 만료까지 기다리세요."
                    continue
                action = 'claim'
                discriminator = str(last)
                instruction = f"작업 {task_id}을 room_claim으로 획득한 뒤 반환된 lease를 보관하고 할당된 파일만 구현·제출하세요."
                if direct and self._peer_state(db, run, row['round'])[0]:
                    instruction += ' references의 peer_review 중 이 작업에 대한 의견을 반영해 개선한 뒤 다시 제출하세요.'

                break
        elif active and stage == 'work' and coordinator and allowed_planner:
            tasks = list(db.execute('SELECT status,provider,parent_id FROM tasks WHERE run_id=?', (run,)))
            if not tasks:
                action, instruction, discriminator = 'delegate', 'room_read의 명세를 확인하고 서로 겹치지 않는 작업을 배정하세요. 두 제공자와 하위 작업이 필요합니다.', 'empty'
            elif all(task['status'] == 'done' for task in tasks):
                if {task['provider'] for task in tasks} == {'codex', 'claude'} and any(task['parent_id'] is not None for task in tasks):
                    action, instruction = 'candidate', 'room_candidate_build → room_verify → room_candidate 순서로 진행하세요. 독립 검증이 필요하다는 결과면 운영자에게 검증을 요청하세요.'
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='snapshots'").fetchone():
                        try:
                            digest = encode_files(Artifacts.candidate_files(db, run))[0]
                            if db.execute('SELECT 1 FROM snapshots WHERE run_id=? AND task_id=0 AND artifact=?', (run, digest)).fetchone():
                                prepared_candidate = digest
                                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='receipts'").fetchone():
                                    prepared_receipt = db.execute('SELECT evidence,passed,origin,detail FROM receipts WHERE run_id=? AND artifact=?', (run, digest)).fetchone()
                        except (ValueError, RuntimeError):
                            pass
                else:
                    action, instruction = 'delegate', '두 제공자와 하위 작업이 포함되도록 추가 배정하세요.'
                discriminator = hashlib.sha256(json.dumps([dict(t) for t in tasks], sort_keys=True).encode()).hexdigest()[:16]
                if action == 'candidate' and prepared_receipt:
                    discriminator += ':receipt-' + prepared_receipt['evidence'][:16]
        elif active and stage == 'review':
            current = [dict(e) for e in db.execute("SELECT id,seat,provider,kind,body FROM events WHERE run_id=? AND kind IN ('review','reply')", (run,)) if json.loads(e['body']).get('round') == row['round']]
            reviews = [e for e in current if e['kind'] == 'review']
            replies = [e for e in current if e['kind'] == 'reply']
            if role == 'reviewer' and not db.execute('SELECT 1 FROM tasks WHERE run_id=? AND assignee=?', (run, seat)).fetchone():
                mine = next((e for e in reviews if e['seat'] == seat and e['provider'] == provider), None)
                if mine and len(reviews) == 2 and not any(e['seat'] == seat and e['provider'] == provider for e in replies):
                    action, instruction, discriminator = 'reply', '상대 review를 참조해 reply를 작성하세요.', str(mine['id'])
                elif not mine and len(reviews) < 2 and not any(e['seat'] == seat or e['provider'] == provider for e in reviews):
                    action, instruction = 'review', '현재 후보를 확인하고 독립 review를 작성하세요.'
            elif coordinator and allowed_planner and len(reviews) == 2 and len(replies) == 2:
                action, instruction = 'decide', '두 검토와 답변을 확인하고 decide 또는 revise를 선택하세요.'
        elif active and row['workflow_version'] == 2 and stage == 'test' and role == 'tester':
            action, instruction = 'test_report', '현재 후보의 room_verify로 기존 시험 영수증을 읽고 일치하는 artifact, evidence, passed와 검증 결과를 test_report에 제출하세요.'
        elif active and row['workflow_version'] == 2 and stage == 'docs' and role == 'docs':
            action, instruction = 'docs_publish', '현재 후보에 대한 문서를 docs_publish로 제출하세요.'
        pending = db.execute('SELECT id,question FROM questions WHERE run_id=? AND seat=? AND role=? AND provider=? AND stage=? AND round=? AND answer IS NULL ORDER BY id DESC LIMIT 1', (run, seat, role, provider, stage, row['round'])).fetchone()
        answered = db.execute('SELECT id,question,answer_event,answer,stage,round,action_key FROM questions WHERE run_id=? AND seat=? AND role=? AND provider=? AND answer IS NOT NULL ORDER BY id DESC LIMIT 1', (run, seat, role, provider)).fetchone()
        if active and pending:
            # A question never pauses the room: the host answers between sessions, so the agent keeps working.
            # The new discriminator starts one fresh turn after the agent asked, instead of counting it as no progress.
            if action is not None:
                discriminator += f':asked-{pending["id"]}'
                instruction += (f" 질문 #{pending['id']}은 호스트 대기열에 남았습니다. 답변을 기다리지 말고 스스로 판단해"
                                " (다른 방법·범위 축소·목업) 이 차례를 끝까지 진행하세요. 답변이 오면 다음 차례에 반영합니다.")
        elif active and answered and answered['stage'] == stage and answered['round'] == row['round']:
            if action is None and answered['action_key'] is None:
                action = 'resume_answer'
                instruction = f"질문 #{answered['id']}에 대한 답변을 확인하고 기존 역할 범위에서 이어가세요. 유효한 임대는 기존 claim request_id로 복구하거나 만료를 기다리세요."
            if action is not None:
                discriminator += f':answer-{answered["answer_event"]}'
        key = f'{run}:{seat}:{role}:{provider}:{stage}:{row["round"]}:{action}:{task_id or ""}:{discriminator}' if action else None
        references = []
        for e in db.execute("SELECT id,seat,role,provider,kind,body FROM events WHERE run_id=? AND kind IN ('start','input','proposal','rebuttal','spec','review','reply','test_report','peer_review') ORDER BY id", (run,)):
            body = json.loads(e['body'])
            if e['kind'] in ('start', 'input', 'test_report') and not direct:
                continue
            if e['kind'] in ('review', 'reply', 'test_report', 'peer_review') and body.get('round') != row['round']:
                continue
            item = {'id':e['id'], 'seat':e['seat'], 'role':e['role'], 'provider':e['provider'], 'kind':e['kind'], 'verdict':body.get('verdict'), 'refs':body.get('refs', []), 'excerpt':(body.get('sentences') or [body.get('topic', '')])[0]}
            if e['kind'] in ('start', 'input'):
                item['excerpt'] = body.get('topic', '')
            if e['kind'] == 'test_report':
                item['passed'] = body.get('passed')
            if e['kind'] == 'peer_review':
                item['task_id'] = body.get('task_id')
            references.append(item)
        own_tasks = [dict(t) for t in db.execute("SELECT id,parent_id,title,paths,assignee,provider,status,expires,artifact FROM tasks WHERE run_id=? AND assignee=? AND provider=? ORDER BY id", (run, seat, provider))] if role == 'builder' else []
        for task in own_tasks:
            task['paths'] = json.loads(task['paths'])
        receipt = None
        receipt_candidate = prepared_candidate if stage == 'work' and action == 'candidate' else row['candidate']
        if receipt_candidate and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='receipts'").fetchone():
            found = db.execute('SELECT evidence,passed,origin,detail FROM receipts WHERE run_id=? AND artifact=?', (run,receipt_candidate)).fetchone()
            if found:
                receipt = {'artifact':receipt_candidate, 'evidence':found['evidence'], 'passed':bool(found['passed']), 'origin':found['origin'], 'checks':json.loads(found['detail'])}
        return {'run_id':run, 'runnable':bool(action), 'action_key':key, 'instruction':instruction, 'active':active, 'deadline':row['deadline'], 'task_id':task_id,
                'actor':{'seat':seat, 'role':role, 'provider':provider}, 'context':{'topic':row['topic'], 'stage':stage, 'round':row['round'], 'candidate':row['candidate'], 'prepared_candidate':prepared_candidate, 'base_artifact':row['base_artifact'], 'receipt':receipt, 'references':references, 'own_tasks':own_tasks, 'question':dict(pending) if pending else (dict(answered) if answered and answered['stage'] == stage and answered['round'] == row['round'] else None)}}

    def _event(self, db, run, seat, role, provider, kind, body):
        allowed = {'start': {'topic'}, 'input': {'topic'}, 'proposal': {'sentences','refs'}, 'rebuttal': {'sentences','refs'}, 'spec': {'sentences','refs'}, 'review': {'sentences','refs','artifact','verdict','round'}, 'reply': {'sentences','refs','artifact','round'}, 'delegate': {'task_id','parent_id','title','paths','assignee','provider','reassigned'}, 'revoke': {'seat','task_ids'}, 'claim': {'task_id','expires'}, 'renew': {'task_id','expires'}, 'submit': {'task_id','artifact','sentences'}, 'candidate': {'artifact','evidence','checks_passed','round'}, 'decide': {'artifact','refs','sentences','verdict'}, 'test_report': {'artifact','evidence','passed','sentences','round'}, 'docs_publish': {'artifact','path','docs_sha256'}, 'ask': {'question_id'}, 'answer': {'question_id'}, 'revise': {'task_ids'}, 'peer_review': {'sentences','refs','task_id','round'}, 'reference': {'sentences','refs','round'}, 'peer_done': {'round'}, 'cancel': set(), 'stop': set()}
        payload = {k: v for k, v in body.items() if k in allowed.get(kind, set())}
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        if len(canonical.encode()) > 24000:
            raise ValueError('이벤트 크기 한도를 초과했습니다.')
        payload['body_sha256'] = hashlib.sha256(canonical.encode()).hexdigest()
        cursor = db.execute('INSERT INTO events(run_id,seat,role,provider,kind,body,created_at) VALUES(?,?,?,?,?,?,?)', (run, seat, role, provider, kind, json.dumps(payload, ensure_ascii=False), time.time()))
        return cursor.lastrowid

    def _change(self, db, seat, role, provider, action, data):
        if action == 'start':
            if role not in ('main', 'planner', 'host'):
                raise PermissionError('호스트 관리자와 Gemini 메인이 주제를 시작할 수 있습니다.')
            topic = data.get('topic')
            if not isinstance(topic, str) or not topic.strip() or len(topic) > 1000:
                raise ValueError('주제가 필요합니다.')
            mode = data.get('mode')
            if mode not in (None, 'direct', 'proposal'):
                raise ValueError("mode는 생략하거나 'direct' 또는 'proposal'이어야 합니다.")
            # Default (direct): one member's request goes straight to the central Main Agent.
            # 'proposal' keeps the older four-seat proposal/rebuttal flow and is opt-in.
            if mode == 'proposal' and not (seat == 0 and role == 'main'):
                version, stage = (1 if role == 'main' else 2), 'proposal'
            else:
                version, stage = 3, 'spec'
                # Planners usually send the same topic; requests that arrive before main writes the spec are merged.
                # mode='direct' always opens a separate run.
                waiting = db.execute("SELECT id FROM runs WHERE workflow_version=3 AND stage='spec' AND hidden=0 AND (deadline IS NULL OR deadline>?) ORDER BY id DESC LIMIT 1", (time.time(),)).fetchone() if mode is None else None
                if waiting:
                    event = self._event(db, waiting['id'], seat, role, provider, 'input', {'topic': topic.strip()})
                    return {'run_id': waiting['id'], 'event_id': event, 'merged': True}
            run = db.execute('INSERT INTO runs(topic,stage,workflow_version) VALUES(?,?,?)', (topic.strip(), stage, version)).lastrowid
            event = self._event(db, run, seat, role, provider, 'start', {'topic': topic.strip()})
            return {'run_id': run, 'event_id': event}
        run = data.get('run_id')
        if type(run) is not int:
            raise ValueError('run_id가 필요합니다.')
        row = db.execute('SELECT * FROM runs WHERE id=?', (run,)).fetchone()
        if not row:
            raise ValueError('작업을 찾을 수 없습니다.')
        coordinator = self._coordinator(db, row, seat, role, provider)
        direct = row['workflow_version'] == 3
        if role == 'planner' and row['workflow_version'] == 1 and action not in ('activity',):
            raise PermissionError('기존 실행에는 기존 main 역할을 사용하세요.')
        if row['stage'] in ('accepted', 'blocked', 'cancelled'):
            raise RuntimeError('종료된 작업입니다.')
        if row['deadline'] is not None and row['deadline'] <= time.time():
            raise RuntimeError('작업 시간이 만료되었습니다.')
        if action in ('ask', 'answer'):
            text = data.get('text')
            fields = {'run_id', 'request_id', 'text'} | ({'question_id'} if action == 'answer' else set())
            if set(data) != fields or row['workflow_version'] not in (2, 3) or not isinstance(text, str) or not text.strip() or len(text) > 2000 or '\x00' in text:
                raise ValueError('2,000자 이하의 질문 또는 답변이 필요합니다.')
            if action == 'ask':
                job = self._runner_next(db, seat, role, provider, {'run_id':run})
                assigned = role == 'builder' and row['stage'] == 'work' and db.execute('SELECT 1 FROM tasks WHERE run_id=? AND assignee=? AND provider=? AND status=\'claimed\' AND expires>?', (run, seat, provider, time.time())).fetchone()
                allowed = job['runnable'] or assigned
                if not allowed:
                    raise PermissionError('현재 실행 단계의 담당 역할만 질문할 수 있습니다.')
                if db.execute('SELECT 1 FROM questions WHERE run_id=? AND seat=? AND role=? AND provider=? AND stage=? AND round=? AND answer IS NULL', (run, seat, role, provider, row['stage'], row['round'])).fetchone():
                    raise RuntimeError('이 역할의 답변 대기 질문이 이미 있습니다. 답변을 기다리지 말고 스스로 판단해 계속 진행하세요.')
                qid = db.execute('INSERT INTO questions(run_id,seat,role,provider,stage,round,question,action_key) VALUES(?,?,?,?,?,?,?,?)', (run, seat, role, provider, row['stage'], row['round'], text.strip(), job['action_key'])).lastrowid
                eid = self._event(db, run, seat, role, provider, action, {'question_id':qid})
                return {'question_id':qid, 'event_id':eid, 'status':'pending'}
            if (seat, role, provider) != (0, 'host', 'host'):
                raise PermissionError('로컬 호스트만 답변할 수 있습니다.')
            qid = data.get('question_id')
            if type(qid) is not int or qid < 1:
                raise ValueError('question_id가 필요합니다.')
            question = db.execute('SELECT answer FROM questions WHERE id=? AND run_id=? AND stage=? AND round=?', (qid, run, row['stage'], row['round'])).fetchone()
            if not question or question['answer'] is not None:
                raise RuntimeError('이 실행의 답변 대기 질문이 아닙니다.')
            eid = self._event(db, run, seat, role, provider, action, {'question_id':qid})
            db.execute('UPDATE questions SET answer=?,answer_event=? WHERE id=?', (text.strip(), eid, qid))
            return {'question_id':qid, 'event_id':eid, 'status':'answered'}
        if action == 'activity':
            if role not in ('main', 'planner', 'builder', 'reviewer', 'tester', 'docs'):
                raise PermissionError('팀원 역할만 활동을 보고할 수 있습니다.')
            if set(data) != {'run_id', 'request_id', 'state'} or data.get('state') not in ('thinking', 'working', 'waiting'):
                raise ValueError('활동은 run_id, request_id, thinking/working/waiting 상태만 허용합니다.')
            expires = min(time.time() + ACTIVITY_TTL, row['deadline']) if row['deadline'] is not None else time.time() + ACTIVITY_TTL
            db.execute('INSERT INTO activities VALUES(?,?,?,?,?,?) ON CONFLICT(run_id,seat,role,provider) DO UPDATE SET state=excluded.state, expires=excluded.expires', (run, seat, role, provider, data['state'], expires))
            return {'run_id': run, 'state': data['state'], 'expires': expires}
        events = [dict(e) for e in db.execute('SELECT * FROM events WHERE run_id=? ORDER BY id', (run,))]
        for e in events:
            e['body'] = json.loads(e['body'])
        turns = sum(e['kind'] in ('proposal','rebuttal','spec','review','reply','submit','decide','test_report') for e in events)
        minimum = 1 if direct else 15
        if not direct and action in ('submit', 'decide', 'post', 'test_report') and turns >= 24:
            raise RuntimeError('실질 발언 한도 24회에 도달했습니다.')
        if action == 'post':
            kind = data.get('kind')
            if not isinstance(kind, str):
                raise ValueError('발언 종류가 필요합니다.')
            refs = data.get('refs', [])
            self.sentences(data, minimum)
            if not isinstance(refs, list) or any(type(x) is not int for x in refs) or len(set(refs)) != len(refs):
                raise ValueError('참조 ID가 잘못되었습니다.')
            refs_events = [e for e in events if e['id'] in refs]
            if len(refs_events) != len(refs):
                raise ValueError('참조를 찾을 수 없습니다.')
            if kind in ('proposal', 'rebuttal') and direct:
                raise RuntimeError('직접 요청 실행에는 제안·반론 단계가 없습니다.')
            if kind in ('proposal', 'rebuttal'):
                if role not in ('main', 'planner') or provider != 'gemini' or row['stage'] != kind:
                    raise PermissionError('현재 단계의 Gemini 메인 발언만 가능합니다.')
                if any(e['kind'] == kind and e['seat'] == seat for e in events):
                    raise RuntimeError('이미 발언했습니다.')
                if kind == 'rebuttal' and (len(refs_events) != 1 or refs_events[0]['kind'] != 'proposal' or refs_events[0]['seat'] == seat):
                    raise ValueError('다른 참여자의 제안 하나를 참조해야 합니다.')
            elif kind == 'spec':
                if not coordinator or row['stage'] != 'spec':
                    raise PermissionError('main 좌석만 종합안을 작성합니다.')
            elif kind == 'reference':
                if not direct or not coordinator or row['stage'] != 'work' or self._reference_done(db, run, row['round']):
                    raise PermissionError('구현 단계의 Main이 라운드마다 한 번 기준 구현을 보고합니다.')
                data = {**data, 'round': row['round']}
            elif kind == 'peer_review':
                job = self._peer_job(db, row, seat, provider) if role == 'builder' else None
                if not direct or job is None or data.get('task_id') != job['target']:
                    raise PermissionError('지금 맡은 상호 검토 대상에만 의견을 남길 수 있습니다.')
                data = {**data, 'round': row['round']}
            elif kind in ('review', 'reply'):
                if row['stage'] != 'review' or role != 'reviewer' or provider not in ('codex', 'claude') or db.execute('SELECT 1 FROM tasks WHERE run_id=? AND assignee=?', (run, seat)).fetchone() or data.get('artifact') != row['candidate']:
                    raise PermissionError('현재 후보의 독립 검토자만 참여할 수 있습니다.')
                current = [e for e in events if e['kind'] in ('review', 'reply') and e['body'].get('round') == row['round']]
                reviews = [e for e in current if e['kind'] == 'review']
                if kind == 'reply' and direct:
                    raise RuntimeError('직접 요청 실행은 답변 없이 main이 최종 검토합니다.')
                if kind == 'review' and direct and not any(e['kind'] == 'test_report' and e['body'].get('round') == row['round'] for e in events):
                    raise RuntimeError('Tester 시험 보고가 먼저 필요합니다.')
                if kind == 'review':
                    if len(reviews) >= 2 or any((e['seat'] == seat and e['provider'] == provider) if direct else (e['seat'] == seat or e['provider'] == provider) for e in reviews):
                        raise RuntimeError('검토자는 서로 다른 자리와 제공자여야 합니다.')
                    if data.get('verdict') not in ('approve', 'block'):
                        raise ValueError('검토 verdict가 필요합니다.')
                else:
                    mine = next((e for e in reviews if e['seat'] == seat and e['provider'] == provider), None)
                    if len(reviews) != 2 or mine is None or any(e['kind'] == 'reply' and e['seat'] == seat for e in current) or len(refs_events) != 1 or refs_events[0] not in reviews or refs_events[0]['seat'] == seat:
                        raise RuntimeError('상대 검토를 참조해 한 번 답변해야 합니다.')
                data = {**data, 'round': row['round']}
            else:
                raise ValueError('알 수 없는 발언 종류입니다.')
            eid = self._event(db, run, seat, role, provider, kind, data)
            count = sum(e['kind'] == kind for e in events) + 1
            if kind in ('proposal', 'rebuttal') and count == 4:
                db.execute('UPDATE runs SET stage=? WHERE id=?', ('rebuttal' if kind == 'proposal' else 'spec', run))
            elif kind == 'spec':
                db.execute("UPDATE runs SET stage='work' WHERE id=?", (run,))
            elif kind == 'peer_review':
                _, reviewed = self._peer_state(db, run, row['round'])
                if {p['target'] for p in self._peer_plan(db, run)} <= reviewed:
                    # Every builder was reviewed: reopen their tasks once so each improves from the comments.
                    db.execute("UPDATE tasks SET status='pending',lease=NULL,expires=NULL WHERE run_id=? AND parent_id IS NULL", (run,))
                    self._event(db, run, 0, 'main', 'claude', 'peer_done', {'round': row['round']})
            return {'event_id': eid}
        if action == 'delegate' and data.get('task_id') is not None:
            # Reassign a waiting task (including a sub-task), e.g. after its seat was revoked from the dashboard.
            if not direct or not coordinator:
                raise PermissionError('직접 요청 실행의 main만 작업 담당자를 바꿀 수 있습니다.')
            if row['stage'] != 'work':
                raise RuntimeError('작업 배정 단계가 아닙니다.')
            if set(data) - {'run_id', 'request_id', 'task_id', 'assignee', 'provider'}:
                raise ValueError('다시 배정할 때는 task_id, assignee, provider만 지정합니다.')
            tid, assignee, target = data['task_id'], data.get('assignee'), data.get('provider')
            if type(tid) is not int or tid < 1 or type(assignee) is not int or assignee not in range(1, MAX_SEATS + 1) or target not in ('codex', 'claude'):
                raise ValueError('task_id, 담당자 또는 제공자가 잘못되었습니다.')
            task = db.execute('SELECT * FROM tasks WHERE id=? AND run_id=?', (tid, run)).fetchone()
            if not task or task['status'] == 'done' or (task['status'] == 'claimed' and task['expires'] > time.time()):
                raise RuntimeError('대기 중인 작업만 다시 배정할 수 있습니다.')
            db.execute("UPDATE tasks SET assignee=?,provider=?,status='pending',lease=NULL,expires=NULL WHERE id=?", (assignee, target, tid))
            eid = self._event(db, run, seat, role, provider, action, {'task_id': tid, 'title': task['title'], 'paths': json.loads(task['paths']),
                                                                       'assignee': assignee, 'provider': target, 'reassigned': True})
            return {'task_id': tid, 'event_id': eid}
        if action == 'delegate':
            if row['stage'] != 'work':
                raise RuntimeError('작업 배정 단계가 아닙니다.')
            open_count = db.execute("SELECT COUNT(*) FROM tasks WHERE run_id=? AND status!='done'", (run,)).fetchone()[0]
            if not direct and turns + open_count + 1 + (6 if row['workflow_version'] == 2 else 5) > 24:
                raise RuntimeError('이 작업까지 배정하면 두 검토·두 답변·최종 결정의 발언 예산이 부족합니다.')
            authors = {t[0] for t in db.execute("SELECT DISTINCT assignee FROM tasks WHERE run_id=?", (run,))}
            if not direct and type(data.get('assignee')) is int and len(authors | {data['assignee']}) > 2:
                raise RuntimeError('독립 검토에 사용할 두 좌석을 남겨야 합니다.')
            parent = data.get('parent_id')
            if parent is None:
                if not coordinator:
                    raise PermissionError('상위 작업은 main 좌석이 배정합니다.')
            else:
                if type(parent) is not int or parent < 1:
                    raise ValueError('parent_id가 잘못되었습니다.')
                p = db.execute('SELECT * FROM tasks WHERE id=? AND run_id=?', (parent, run)).fetchone()
                if not p or p['parent_id'] is not None or p['status'] != 'claimed' or p['assignee'] != seat or p['provider'] != provider or role != 'builder' or p['expires'] <= time.time() or data.get('lease') != p['lease']:
                    raise PermissionError('유효한 상위 작업 임대가 필요합니다.')
            paths = data.get('paths')
            title, assignee, target = data.get('title'), data.get('assignee'), data.get('provider')
            if not isinstance(title, str) or not title.strip() or len(title) > 200 or not isinstance(paths, list) or not 1 <= len(paths) <= 100 or type(assignee) is not int or assignee not in range(1, MAX_SEATS + 1) or target not in ('codex', 'claude'):
                raise ValueError('작업 제목, 상대 경로, 담당자 또는 제공자가 잘못되었습니다.')
            paths = [safe_path(path) for path in paths]
            keys = [path.casefold() for path in paths]
            if any(a == b or a.startswith(b + '/') or b.startswith(a + '/') for i, a in enumerate(keys) for b in keys[i+1:]):
                raise ValueError('작업 경로가 서로 충돌합니다.')
            if parent is not None and not set(paths).issubset(json.loads(p['paths'])):
                raise ValueError('하위 작업은 상위 경로의 부분집합이어야 합니다.')
            for t in db.execute("SELECT * FROM tasks WHERE run_id=?", (run,)):
                if t['id'] == parent:
                    continue
                for a in paths:
                    for b in json.loads(t['paths']):
                        a, b = a.casefold(), b.casefold()
                        if a == b or a.startswith(b + '/') or b.startswith(a + '/'):
                            raise RuntimeError('다른 활성 작업과 경로가 겹칩니다.')
            tid = db.execute('INSERT INTO tasks(run_id,parent_id,title,paths,assignee,provider,status) VALUES(?,?,?,?,?,?,?)', (run, parent, title.strip(), json.dumps(paths), assignee, target, 'pending')).lastrowid
            if parent is not None:
                remaining = [path for path in json.loads(p['paths']) if path not in paths]
                db.execute('UPDATE tasks SET paths=? WHERE id=?', (json.dumps(remaining), parent))
            eid = self._event(db, run, seat, role, provider, action, {k: v for k, v in {**data, 'task_id': tid}.items() if k != 'lease'})
            return {'task_id': tid, 'event_id': eid}
        if action in ('claim', 'renew', 'submit'):
            if role != 'builder' or provider not in ('codex', 'claude') or row['stage'] != 'work':
                raise PermissionError('현재 단계의 빌더만 작업합니다.')
            if type(data.get('task_id')) is not int or data['task_id'] < 1:
                raise ValueError('task_id가 잘못되었습니다.')
            task = db.execute('SELECT * FROM tasks WHERE id=? AND run_id=?', (data['task_id'], run)).fetchone()
            if not task or task['assignee'] != seat or task['provider'] != provider:
                raise PermissionError('담당 작업이 아닙니다.')
            now = time.time()
            if action == 'claim':
                if task['status'] == 'done' or (task['status'] == 'claimed' and task['expires'] > now):
                    raise RuntimeError('작업을 획득할 수 없습니다.')
                if db.execute("SELECT COUNT(*) FROM tasks JOIN runs ON runs.id=tasks.run_id WHERE tasks.status='claimed' AND tasks.expires>? AND runs.stage='work' AND (runs.deadline IS NULL OR runs.deadline>?)", (now, now)).fetchone()[0] >= MAX_SEATS:
                    raise RuntimeError('동시 작업 한도에 도달했습니다.')
                lease = secrets.token_urlsafe(24)
                db.execute("UPDATE tasks SET status='claimed',lease=?,expires=? WHERE id=?", (lease, now + 300, task['id']))
                eid = self._event(db, run, seat, role, provider, action, {'task_id': task['id'], 'expires': now + 300})
                return {'task_id': task['id'], 'lease': lease, 'expires': now + 300, 'event_id': eid}
            if task['status'] != 'claimed' or task['expires'] <= now or not isinstance(data.get('lease'), str) or not secrets.compare_digest(task['lease'].encode(), data['lease'].encode()):
                raise RuntimeError('작업 임대가 만료되었거나 일치하지 않습니다.')
            if action == 'renew':
                db.execute('UPDATE tasks SET expires=? WHERE id=?', (now + 300, task['id']))
                eid = self._event(db, run, seat, role, provider, action, {'task_id': task['id'], 'expires': now + 300})
                return {'task_id': task['id'], 'lease': task['lease'], 'expires': now + 300, 'event_id': eid}
            self.sentences(data, minimum)
            artifact = self.sha(data.get('artifact'))
            if db.execute("SELECT 1 FROM tasks WHERE parent_id=? AND status!='done'", (task['id'],)).fetchone():
                raise RuntimeError('하위 작업이 완료되지 않았습니다.')
            db.execute("UPDATE tasks SET status='done',lease=NULL,expires=NULL,artifact=? WHERE id=?", (artifact, task['id']))
            eid = self._event(db, run, seat, role, provider, action, {'task_id': task['id'], 'artifact': artifact, 'sentences': data['sentences']})
            return {'task_id': task['id'], 'event_id': eid}
        if action == 'candidate':
            if not coordinator or row['stage'] != 'work':
                raise PermissionError('main 좌석만 후보를 제안합니다.')
            artifact = self.sha(data.get('artifact'))
            if not isinstance(data.get('evidence'), str) or not data['evidence'].strip():
                raise ValueError('서버 검증 증거가 필요합니다.')
            tasks = list(db.execute('SELECT * FROM tasks WHERE run_id=?', (run,)))
            due = direct and decision_due()
            if not due and (not tasks or (any(t['status'] != 'done' for t in tasks) and not waited_out(db, run))):
                raise RuntimeError('모든 작업이 완료되어야 합니다.')
            if direct and self._peer_pending(db, row):
                raise RuntimeError('Builder 상호 검토와 개선 재제출이 먼저 끝나야 합니다.')
            if not direct and ({t['provider'] for t in tasks} != {'codex', 'claude'} or not any(t['parent_id'] is not None for t in tasks)):
                raise RuntimeError('두 제공자와 하위 작업을 포함한 모든 작업이 완료되어야 합니다.')
            if not due and (row['round'] >= (DIRECT_ROUNDS if direct else 2) or artifact == row['candidate']):
                raise RuntimeError('후보 라운드 한도 또는 중복 후보입니다.')
            db.execute("UPDATE runs SET stage='review',candidate=?,round=round+1 WHERE id=?", (artifact, run))
            eid = self._event(db, run, seat, role, provider, action, {**data, 'round': row['round'] + 1})
            return {'event_id': eid, 'round': row['round'] + 1}
        if action == 'revise':
            if not coordinator or row['stage'] != 'review' or row['round'] >= (DIRECT_ROUNDS if direct else 2):
                raise PermissionError('첫 검토 후 중재자만 수정을 요청합니다.')
            if direct and decision_due():
                raise RuntimeError(f'판정 마감({DECIDE_BY})이 지나 수정을 요청할 수 없습니다. 현재 후보로 decide하세요.')
            current = [e for e in events if e['kind'] in (('review', 'test_report') if direct else ('review', 'reply')) and e['body'].get('round') == row['round']]
            if direct:
                pass  # builders-only runs: main may order rework from its own checks
            elif len([e for e in current if e['kind'] == 'review']) != 2 or len([e for e in current if e['kind'] == 'reply']) != 2:
                raise RuntimeError('두 검토와 두 답변이 필요합니다.')
            ids = data.get('task_ids')
            if not isinstance(ids, list) or not ids or len(ids) > 100 or any(type(i) is not int or i < 1 for i in ids) or len(set(ids)) != len(ids):
                raise ValueError('수정할 task_ids가 필요합니다.')
            if not direct and turns + len(ids) + (6 if row['workflow_version'] == 2 else 5) > 24:
                raise RuntimeError('재검토·최종 결정 예산이 부족합니다. 수정 과제를 줄이거나 현재 후보를 미결로 종료하세요.')
            for tid in ids:
                task = db.execute('SELECT status FROM tasks WHERE id=? AND run_id=?', (tid, run)).fetchone()
                if not task or task['status'] != 'done':
                    raise ValueError('완료된 현재 실행의 작업만 수정할 수 있습니다.')
            for tid in ids:
                db.execute("UPDATE tasks SET status='pending',lease=NULL,expires=NULL WHERE id=?", (tid,))
            db.execute("UPDATE runs SET stage='work' WHERE id=?", (run,))
            return {'event_id': self._event(db, run, seat, role, provider, action, {'task_ids': ids}), 'stage': 'work'}
        if action == 'decide':
            if not coordinator or row['stage'] != 'review' or data.get('artifact') != row['candidate']:
                raise PermissionError('main 좌석만 현재 후보를 결정합니다.')
            self.sentences(data, minimum)
            refs = data.get('refs')
            current = [e for e in events if e['kind'] in (('review', 'test_report') if direct else ('review', 'reply')) and e['body'].get('round') == row['round']]
            if direct:
                if not isinstance(refs, list) or any(type(x) is not int for x in refs) or len(set(refs)) != len(refs) or set(refs) != {e['id'] for e in current}:
                    raise RuntimeError('현재 라운드의 검토를 모두 참조해야 합니다.')
            elif len(current) != 4 or not isinstance(refs, list) or len(refs) != 4 or any(type(x) is not int for x in refs) or set(refs) != {e['id'] for e in current}:
                raise RuntimeError('두 검토와 두 답변을 모두 참조해야 합니다.')
            verdict = data.get('verdict')
            if verdict not in ('accepted', 'blocked') or (verdict == 'accepted' and any((e['kind'] == 'review' and e['body'].get('verdict') == 'block') or (e['kind'] == 'test_report' and e['body'].get('passed') is False) for e in current)):
                raise RuntimeError('차단 검토가 있거나 판정이 잘못되었습니다.')
            stage = 'test' if verdict == 'accepted' and row['workflow_version'] == 2 else verdict
            db.execute('UPDATE runs SET stage=? WHERE id=?', (stage, run))
            eid = self._event(db, run, seat, role, provider, action, data)
            return {'event_id': eid, 'stage': stage}
        if action == 'test_report' and direct:
            if row['stage'] != 'review' or role != 'tester' or provider not in ('codex', 'claude') or db.execute('SELECT 1 FROM tasks WHERE run_id=? AND assignee=?', (run, seat)).fetchone():
                raise PermissionError('현재 후보를 시험하는 독립 Tester만 보고할 수 있습니다.')
            self.sentences(data, minimum)
            if data.get('artifact') != row['candidate'] or type(data.get('passed')) is not bool:
                raise ValueError('현재 후보의 artifact와 passed(true/false)가 필요합니다.')
            reports = [e for e in events if e['kind'] == 'test_report' and e['body'].get('round') == row['round']]
            if len(reports) >= 2 or any(e['seat'] == seat and e['provider'] == provider for e in reports):
                raise RuntimeError('이번 라운드 시험 보고를 이미 제출했습니다.')
            evidence = data['evidence'] if isinstance(data.get('evidence'), str) else ''
            eid = self._event(db, run, seat, role, provider, action, {**data, 'evidence': evidence, 'round': row['round']})
            return {'event_id': eid, 'stage': 'review'}
        if action == 'test_report':
            if row['workflow_version'] != 2 or row['stage'] != 'test' or role != 'tester':
                raise PermissionError('시험 단계의 tester만 보고할 수 있습니다.')
            self.sentences(data)
            if data.get('artifact') != row['candidate'] or type(data.get('passed')) is not bool or not isinstance(data.get('evidence'), str):
                raise ValueError('현재 후보의 시험 결과와 증거가 필요합니다.')
            try:
                receipt = db.execute('SELECT evidence,passed FROM receipts WHERE run_id=? AND artifact=?', (run, row['candidate'])).fetchone()
            except sqlite3.OperationalError:
                receipt = None
            if not receipt or not receipt['passed'] or not data['passed'] or not secrets.compare_digest(receipt['evidence'].encode(), data['evidence'].encode()):
                raise RuntimeError('현재 후보의 통과한 독립 시험 증거가 일치하지 않습니다.')
            eid = self._event(db, run, seat, role, provider, action, data)
            db.execute("UPDATE runs SET stage='docs' WHERE id=?", (run,))
            return {'event_id': eid, 'stage': 'docs'}
        if action == 'docs_publish':
            if row['workflow_version'] != 2 or row['stage'] != 'docs' or role != 'docs':
                raise PermissionError('문서 단계의 docs 역할만 제출할 수 있습니다.')
            if data.get('artifact') != row['candidate']:
                raise ValueError('현재 후보의 해시가 필요합니다.')
            markdown = data.get('markdown')
            if not isinstance(markdown, str) or not markdown.strip() or '\x00' in markdown or len(markdown.encode('utf-8')) > 20000:
                raise ValueError('2만 바이트 이하의 비어 있지 않은 문서가 필요합니다.')
            try:
                snap = db.execute('SELECT files FROM snapshots WHERE run_id=? AND task_id=0 AND artifact=?', (run, row['candidate'])).fetchone()
            except sqlite3.OperationalError:
                snap = None
            if not snap:
                raise RuntimeError('검증된 후보 변경본을 찾을 수 없습니다.')
            files = json.loads(snap['files'])
            if encode_files(files)[0] != row['candidate']:
                raise RuntimeError('후보의 내용과 해시가 일치하지 않습니다.')
            path = safe_path(f'docs/flowroom-run-{run}.md')
            key = path.casefold()
            if any(key == p.casefold() or key.startswith(p.casefold() + '/') or p.casefold().startswith(key + '/') for p in files):
                raise RuntimeError('문서 경로가 후보 파일과 충돌합니다.')
            encode_files({**files, path: markdown})
            sha = hashlib.sha256(markdown.encode('utf-8')).hexdigest()
            db.execute('INSERT INTO run_documents VALUES(?,?,?,?,?)', (run, row['candidate'], path, markdown, sha))
            eid = self._event(db, run, seat, role, provider, action, {'artifact': row['candidate'], 'path': path, 'docs_sha256': sha})
            db.execute("UPDATE runs SET stage='accepted' WHERE id=?", (run,))
            return {'event_id': eid, 'stage': 'accepted', 'path': path, 'docs_sha256': sha}
        if action in ('stop', 'cancel'):
            if not coordinator:
                raise PermissionError('중단은 main 좌석만 가능합니다.')
            db.execute("UPDATE runs SET stage='cancelled' WHERE id=?", (run,))
            db.execute("UPDATE tasks SET lease=NULL,expires=NULL,status='pending' WHERE run_id=? AND status='claimed'", (run,))
            return {'event_id': self._event(db, run, seat, role, provider, action, data), 'stage': 'cancelled'}
        raise ValueError('알 수 없는 작업입니다.')

    def revoke(self, seat):
        # Seat 0 is the central Main Agent: it holds no tasks, so only its activity is cleared.
        if type(seat) is not int or seat not in range(0, MAX_SEATS + 1):
            raise ValueError('참여자가 잘못되었습니다.')
        with closing(self.connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            orphaned = {}
            for task in db.execute("SELECT t.id,t.run_id FROM tasks t JOIN runs r ON r.id=t.run_id WHERE t.assignee=? AND t.status!='done' "
                                   "AND r.stage NOT IN ('accepted','blocked','cancelled')", (seat,)):
                orphaned.setdefault(task['run_id'], []).append(task['id'])
            db.execute("UPDATE tasks SET status='pending',lease=NULL,expires=NULL WHERE assignee=? AND status='claimed'", (seat,))
            db.execute('DELETE FROM activities WHERE seat=?', (seat,))
            # Record the orphaned tasks so the run's coordinator can see them and reassign them.
            for run, ids in orphaned.items():
                self._event(db, run, 0, 'host', 'local', 'revoke', {'seat': seat, 'task_ids': sorted(ids)})
            db.commit()

    @staticmethod
    def _reference_done(db, run, round_):
        return any(json.loads(body).get('round') == round_ for (body,) in
                   db.execute("SELECT body FROM events WHERE run_id=? AND kind='reference'", (run,)))

    @staticmethod
    def _peer_plan(db, run):
        """Each builder seat reviews every finished top-level task of the next seat (1->2->...->N->1); needs two seats.
        The ring runs over seats, not tasks, so a seat that holds two tasks (a reassignment, a split) never reviews itself."""
        tasks = [dict(t) for t in db.execute("SELECT id,assignee,provider,status,artifact FROM tasks WHERE run_id=? AND parent_id IS NULL ORDER BY assignee,id", (run,))]
        seats = sorted({t['assignee'] for t in tasks})
        if len(seats) < 2 or any(t['status'] != 'done' for t in tasks):
            return []
        # A seat reviews with the provider of its first task, the one its builder runner claims with.
        reviewer = {}
        for t in tasks:
            reviewer.setdefault(t['assignee'], t['provider'])
        return [{'seat': seat, 'provider': reviewer[seat], 'target': t['id'], 'artifact': t['artifact']}
                for k, seat in enumerate(seats) for t in tasks if t['assignee'] == seats[(k + 1) % len(seats)]]

    @staticmethod
    def _peer_state(db, run, round_):
        events = [(e['kind'], json.loads(e['body'])) for e in db.execute("SELECT kind,body FROM events WHERE run_id=? AND kind IN ('peer_review','peer_done')", (run,))]
        done = any(kind == 'peer_done' and body.get('round') == round_ for kind, body in events)
        reviewed = {body.get('task_id') for kind, body in events if kind == 'peer_review' and body.get('round') == round_}
        return done, reviewed

    def _peer_pending(self, db, row, now=None):
        """Peer review still holds main back. It runs only in the first build round, before PEER_UNTIL and the
        decision deadline, and is dropped PEER_WAIT_SECONDS after the last submission so a slow seat cannot stall the run."""
        if row['workflow_version'] != 3 or row['stage'] != 'work' or row['round'] != 0:
            return False
        now = time.time() if now is None else now
        if _past(PEER_UNTIL, now) or decision_due(now):
            return False
        done, _ = self._peer_state(db, row['id'], row['round'])
        if done or not self._peer_plan(db, row['id']):
            return False
        last = db.execute("SELECT MAX(created_at) FROM events WHERE run_id=? AND kind='submit'", (row['id'],)).fetchone()[0]
        return last is None or now - last < PEER_WAIT_SECONDS

    def _peer_job(self, db, row, seat, provider):
        """The peer review this builder still owes in the current round, if any."""
        if not self._peer_pending(db, row):
            return None
        _, reviewed = self._peer_state(db, row['id'], row['round'])
        return next((p for p in self._peer_plan(db, row['id']) if p['seat'] == seat and p['provider'] == provider
                     and p['target'] not in reviewed), None)

    @staticmethod
    def _waiting_tasks(db, run, builders, now):
        """Tasks of these (seat, provider) builders that nobody is working on: pending, or claimed with a lapsed lease."""
        if not builders:
            return []
        return [t['id'] for t in db.execute('SELECT id,assignee,provider,status,expires FROM tasks WHERE run_id=? ORDER BY id', (run,))
                if (t['assignee'], t['provider']) in builders
                and (t['status'] == 'pending' or (t['status'] == 'claimed' and (t['expires'] or 0) <= now))]

    @staticmethod
    def _limited_tasks(db, run, now=None):
        """Waiting tasks whose builder runner keeps reporting a plan usage limit (runner_presence state 'limited')."""
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='runner_presence'").fetchone():
            return []  # the table belongs to the HTTP server; a bare engine has no runners
        now = time.time() if now is None else now
        limited = {(r[0], r[1]) for r in db.execute(
            "SELECT seat,provider FROM runner_presence WHERE run_id=? AND role='builder' AND state='limited' AND last_seen>?",
            (run, now - LIMIT_SEEN_SECONDS))}
        return Engine._waiting_tasks(db, run, limited, now)

    @staticmethod
    def _silent_tasks(db, run, now=None):
        """Waiting tasks of builders whose runner stopped reporting: closed, crashed, laptop asleep or offline.
        A seat whose runner never reported in any run (someone working by hand) is left alone."""
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='runner_presence'").fetchone():
            return []
        now = time.time() if now is None else now
        here, anywhere = {}, {}
        for r in db.execute("SELECT run_id,seat,provider,last_seen FROM runner_presence WHERE role='builder'"):
            key = (r['seat'], r['provider'])
            anywhere[key] = max(anywhere.get(key, 0), r['last_seen'])
            if r['run_id'] == run:
                here[key] = r['last_seen']
        cutoff = now - SILENT_SECONDS
        # A runner reports on every open run, so no row for this run only means silence once it is quiet everywhere.
        silent = {key for key, seen in anywhere.items() if (here[key] if key in here else seen) < cutoff}
        return Engine._waiting_tasks(db, run, silent, now)

    @staticmethod
    def _orphaned_tasks(db, run):
        """Waiting tasks (top-level or sub-tasks) of a revoked seat that have not been reassigned since."""
        orphaned = set()
        for event in db.execute("SELECT kind,body FROM events WHERE run_id=? AND kind IN ('revoke','delegate') ORDER BY id", (run,)):
            body = json.loads(event['body'])
            if event['kind'] == 'revoke':
                orphaned |= set(body.get('task_ids', []))
            elif body.get('reassigned'):
                orphaned.discard(body.get('task_id'))
        if not orphaned:
            return []
        return [t['id'] for t in db.execute("SELECT id,parent_id,status FROM tasks WHERE run_id=? ORDER BY id", (run,))
                if t['id'] in orphaned and t['status'] == 'pending']

    def stop(self, run_id):
        if type(run_id) is not int or run_id < 1:
            raise ValueError('run_id가 필요합니다.')
        with closing(self.connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT stage FROM runs WHERE id=?', (run_id,)).fetchone()
            if not row:
                raise ValueError('작업을 찾을 수 없습니다.')
            if row['stage'] in ('accepted', 'blocked', 'cancelled'):
                raise RuntimeError('종료된 작업입니다.')
            db.execute("UPDATE runs SET stage='cancelled' WHERE id=?", (run_id,))
            db.execute("UPDATE tasks SET lease=NULL,expires=NULL,status='pending' WHERE run_id=? AND status='claimed'", (run_id,))
            eid = self._event(db, run_id, 0, 'host', 'local', 'stop', {})
            db.commit()
            return {'event_id': eid, 'stage': 'cancelled'}
