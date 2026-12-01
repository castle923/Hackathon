"""Run the synthetic four-seat room through the real HTTP and MCP entry points."""

import argparse
import difflib
import hashlib
import http.client
import itertools
import json
import os
import sys
import tempfile
import threading
import time
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from artifacts import Artifacts, encode_files
from auth import Auth, AuthError
from bridge import request, save_profile, serve
from demo_files import FILES, FIRST_CANDIDATE
from engine import Engine
from server import Hub


TOPIC = "접수 CSV의 구역별 처리 완료·대기를 집계하고 제외된 접수를 별도로 알려주는 CLI"
MAINS = tuple((seat, "main", "gemini") for seat in range(1, 5))
PARENTS = ((2, "builder", "codex"), (3, "builder", "codex"))
CHILDREN = ((3, "builder", "claude"), (2, "builder", "claude"))
REVIEWERS = ((1, "reviewer", "codex"), (4, "reviewer", "claude"))
COORDINATOR = MAINS[3]
PERSPECTIVES = ("입력 형식", "현장 운영", "구현 분리", "독립 검증")
FACTS = (
    "합성 입력에는 접수 ID와 구역과 상태를 둡니다",
    "처리 완료와 대기만 유효한 상태로 집계합니다",
    "빈 상태의 행은 통계에서 제외합니다",
    "제외된 접수 ID는 표준 오류로 안내합니다",
    "표준 출력에는 재사용 가능한 CSV 행만 씁니다",
    "정렬을 고정하여 입력 순서가 결과를 바꾸지 않도록 합니다",
    "A 구역의 두 상태는 각각 한 건입니다",
    "B 구역의 처리 완료는 두 건이고 대기는 한 건입니다",
    "T06은 빈 상태를 가진 제외 확인용 접수입니다",
    "입력 파일이 없으면 성공 상태를 반환하지 않습니다",
    "역할별 작업은 할당한 파일 경계를 지킵니다",
    "정상 출력 비교에는 합성 데이터만 사용합니다",
)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def prose(position, evidence, decision):
    points = (position, evidence, decision, *FACTS)
    return [f"{i:02d}) {point}." for i, point in enumerate(points, 1)]


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def browser(port, path, data=None, cookie=None):
    headers = {"Accept": "application/json"}
    if data is not None:
        headers.update({"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
    if cookie:
        headers["Cookie"] = cookie
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        conn.request("POST" if data is not None else "GET", path,
                     json.dumps(data) if data is not None else None, headers)
        response = conn.getresponse()
        return response.status, response.getheader("Set-Cookie"), json.loads(response.read())
    finally:
        conn.close()


def pair_profiles(hub, db, credential_home):
    port = hub.server_port
    admin = Auth(db)
    cookies, profiles = {}, {}
    actors = (*MAINS, *PARENTS, *CHILDREN, *REVIEWERS)
    check(browser(port, "/api/call/read", {})[0] == 401, "Anonymous read was allowed")
    check(browser(port, "/api/call/start", {})[0] == 401, "Anonymous write was allowed")
    with patch.dict(os.environ, TEAM_ROOM_HOME=str(credential_home)):
        for seat in range(1, 5):
            invite = admin.invite(seat)
            join = {"invite": invite, "name": f"리허설 좌석 {seat}"}
            status, _, started = browser(port, "/api/join", join)
            check(status == 201, "Join failed")
            check(browser(port, "/api/join", join)[0] == 403, "Invite reused")
            pairing = {field: started[field] for field in ("request_id", "secret")}
            check(browser(port, "/api/exchange", pairing)[0] == 202, "Approval was bypassed")
            check(browser(port, "/api/session")[2] == {"authenticated": False}, "Pending seat exposed a session")
            admin.approve(started["request_id"], started["code"])
            status, cookie, result = browser(port, "/api/exchange", pairing)
            check(status == 200 and result["seat"] == seat and result["authenticated"], "Seat pairing failed")
            check("HttpOnly" in cookie and "SameSite=Strict" in cookie, "Missing cookie attributes")
            cookies[seat] = cookie.split(";", 1)[0]
            check(browser(port, "/api/exchange", pairing)[0] == 403, "Pairing secret reused")
            for actor in actors:
                actor_seat, role, provider = actor
                if actor_seat != seat:
                    continue
                status, _, code = browser(port, "/api/bridge-code", {"role": role, "provider": provider}, cookies[seat])
                check(status == 201, "Bridge pairing code issuance failed")
                response = request(hub.origin, "/api/bridge-exchange", code)
                profile = f"seat-{seat}-{role}-{provider}"
                save_profile(profile, hub.origin, response["token"])
                profiles[actor] = profile
    try:
        admin.invite(5)
    except AuthError as error:
        check(str(error) == "invalid_seat", "Unexpected fifth seat denial")
    else:
        raise AssertionError("A fifth seat was issued")
    return cookies, profiles


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def stdio_child(ledger_path, profile):
    ledger = Path(ledger_path)
    identity = {"pid": os.getpid(), "parent": os.getppid(), "executable": sys.executable,
                "purpose": "rehearsal MCP stdio", "profile": profile, "started_at": utc()}
    ledger.write_text(json.dumps(identity), encoding="utf-8")
    try:
        serve(profile)
    finally:
        ledger.write_text(json.dumps({**identity, "ended_at": utc()}), encoding="utf-8")


class Rehearsal:
    def __init__(self, profiles, credential_home):
        self.profiles = profiles
        self.credential_home = credential_home
        self.requests = itertools.count(1)
        self.sessions = itertools.count(1)
        self.closed_children = []
        self.parallel = {}
        self.run = None

    @asynccontextmanager
    async def group(self, actors):
        check(len(actors) <= 4, "Too many concurrent rehearsal bridge children")
        ledgers = []
        async with AsyncExitStack() as stack:
            sessions = {}
            for actor in actors:
                profile = self.profiles[actor]
                ledger = self.credential_home / f"stdio-{next(self.sessions)}.json"
                ledgers.append(ledger)
                params = StdioServerParameters(command=sys.executable,
                                               args=["-B", str(Path(__file__).resolve()), "--stdio", str(ledger), profile],
                                               env={"TEAM_ROOM_HOME": str(self.credential_home)},
                                               cwd=str(Path(__file__).resolve().parent))
                reader, writer = await stack.enter_async_context(stdio_client(params))
                session = await stack.enter_async_context(ClientSession(reader, writer))
                await session.initialize()
                found = await session.list_tools()
                check("room_read" in {tool.name for tool in found.tools}, "MCP room tools undiscoverable")
                sessions[actor] = session
            yield sessions
        for ledger in ledgers:
            identity = json.loads(ledger.read_text(encoding="utf-8"))
            check("ended_at" in identity, "A task-owned MCP bridge did not exit naturally")
            self.closed_children.append({"profile": identity["profile"], "started_at": identity["started_at"],
                                         "ended_at": identity["ended_at"]})

    async def call(self, client, action, *, deny=None, **data):
        if self.run is not None:
            data.setdefault("run_id", self.run)
        if action not in {"read", "next", "artifact_put", "artifact_get", "candidate_build", "verify"}:
            data.setdefault("request_id", f"rehearsal-{next(self.requests)}")
        result = await client.call_tool(f"room_{action}", {"data": data}, read_timeout_seconds=20)
        if deny:
            check(result.is_error and f"HTTP {deny}" in " ".join(getattr(item, "text", "") for item in result.content),
                  f"room_{action} did not return expected safe rejection {deny}")
            return None
        if result.is_error or not isinstance(result.structured_content, dict):
            info = " ".join(getattr(item, "text", "") for item in result.content)
            raise RuntimeError(f"room_{action} failed: {info[:220]}")
        return result.structured_content

    async def start_and_delegate(self):
        async with self.group(MAINS) as clients:
            first = await self.call(clients[MAINS[0]], "start", topic=TOPIC, request_id="starter", mode="proposal")
            repeated = await self.call(clients[MAINS[0]], "start", topic=TOPIC, request_id="starter", mode="proposal")
            check(repeated == first, "Start retry changed the run or event")
            self.run = first["run_id"]
            proposals, rebuttals = [], []
            for actor, perspective in zip(MAINS, PERSPECTIVES):
                client = clients[actor]
                state = await self.call(client, "next")
                check("proposal" in state["instruction"], "Main did not receive proposal instruction")
                body = prose(f"{perspective} 관점에서 접수 집계 절차를 제안합니다",
                             "하나의 합성 입력에 정상 행과 제외 행을 같이 둡니다",
                             "정상 CSV와 사람에게 보여 주는 진단을 별도로 비교합시다")
                proposals.append((await self.call(client, "post", kind="proposal", refs=[], sentences=body))["event_id"])
            for i, actor in enumerate(MAINS):
                other = (i + 1) % 4
                body = prose(f"{PERSPECTIVES[other]} 제안에 누락 사례를 추가합니다",
                             f"{PERSPECTIVES[i]} 기준으로 입력 파일이 없는 경우를 따로 보아야 합니다",
                             "출력 형식과 종료 상태를 독립적인 조건으로 확인합시다")
                rebuttals.append((await self.call(clients[actor], "post", kind="rebuttal", refs=[proposals[other]], sentences=body))["event_id"])
            coordinator = clients[COORDINATOR]
            spec = prose("네 제안과 반론을 구역별 접수 집계로 합의합니다",
                         "구현은 집계와 화면 출력 대신 터미널 CSV 출력의 두 모듈로 나눕니다",
                         "오류 진단과 CSV 결과를 같은 후보 해시에서 재검증합니다")
            await self.call(coordinator, "post", kind="spec", refs=proposals + rebuttals, sentences=spec)
            titles = ("CSV CLI와 입력 예제", "행 집계와 독립 단위 시험")
            scopes = (("summary_cli.py", "fixtures/intake.csv"), ("aggregate.py", "test_summary_cli.py"))
            parent_ids = []
            for actor, title, paths in zip(PARENTS, titles, scopes):
                fields = {"title": title, "paths": list(paths), "assignee": actor[0], "provider": actor[2]}
                result = await self.call(coordinator, "delegate", **fields)
                parent_ids.append(result["task_id"])
            await self.call(coordinator, "delegate", title="겹치는 파일", paths=[scopes[0][0]],
                            assignee=PARENTS[1][0], provider=PARENTS[1][2], deny=409)
            return parent_ids, scopes

    async def submit(self, client, task, lease, filename, version, correction=False):
        stored = await self.call(client, "artifact_put", task_id=task, lease=lease, files={filename: version[filename]})
        check(stored["artifact"] == encode_files({filename: version[filename]})[0], "Snapshot hash differs")
        body = prose(f"할당받은 {filename} 파일을 제출합니다",
                     "첫 검토에서 누락된 제외 행 진단을 복구했습니다" if correction else "소유 범위의 파일 한 개를 기준 요구사항에 맞춰 준비했습니다",
                     "통합 후보에서는 별도 시험 증거와 이 스냅샷을 대조해 주세요")
        return await self.call(client, "submit", task_id=task, lease=lease, artifact=stored["artifact"], sentences=body)

    async def build(self, parent_ids, scopes):
        async with self.group((*PARENTS, *CHILDREN)) as clients:
            parent_leases, child_ids = [], []
            for parent, child, task, paths in zip(PARENTS, CHILDREN, parent_ids, scopes):
                lease = (await self.call(clients[parent], "claim", task_id=task))["lease"]
                parent_leases.append(lease)
                state = await self.call(clients[parent], "delegate", title=f"독립 {paths[1]} 범위",
                                        paths=[paths[1]], assignee=child[0], provider=child[2], parent_id=task, lease=lease)
                child_ids.append(state["task_id"])
            ready = anyio.Event()

            async def child_work(actor, task, filename):
                client = clients[actor]
                lease = (await self.call(client, "claim", task_id=task))["lease"]
                self.parallel[task] = {"task_id": task, "seat": actor[0], "provider": actor[2],
                                       "path": filename, "start": time.monotonic()}
                if len(self.parallel) == 2:
                    ready.set()
                with anyio.fail_after(10):
                    await ready.wait()
                result = await self.submit(client, task, lease, filename, FIRST_CANDIDATE)
                self.parallel[task].update({"end": time.monotonic(), "submit_event": result["event_id"]})

            async with anyio.create_task_group() as group:
                for actor, task, paths in zip(CHILDREN, child_ids, scopes):
                    group.start_soon(child_work, actor, task, paths[1])
            intervals = list(self.parallel.values())
            check(max(item["start"] for item in intervals) < min(item["end"] for item in intervals), "Parallel child windows did not overlap")
            for actor, task, lease, paths in zip(PARENTS, parent_ids, parent_leases, scopes):
                await self.submit(clients[actor], task, lease, paths[0], FIRST_CANDIDATE)

    async def review(self, expected_files, round_no, replacement_task):
        async with self.group((COORDINATOR, *REVIEWERS)) as clients:
            coordinator = clients[COORDINATOR]
            built = await self.call(coordinator, "candidate_build")
            digest = built["artifact"]
            check(digest == encode_files(expected_files)[0], "Integrated candidate hash differs")
            receipt = await self.call(coordinator, "verify", artifact=digest)
            check(receipt.get("passed") is (round_no == 2) and receipt.get("origin") == "bundled-fixture", "Unexpected real fixture checks")
            posted = await self.call(coordinator, "candidate", artifact=digest, evidence=receipt["evidence"])
            check(posted["round"] == round_no, "Candidate round mismatch")
            reviews, replies = [], []
            for index, actor in enumerate(REVIEWERS):
                client = clients[actor]
                check((await self.call(client, "artifact_get", artifact=digest))["files"] == expected_files,
                      "Independent reviewer received a different candidate")
                blocked = round_no == 1 and index == 0
                finding = ("T06 제외 진단이 없어 후보를 차단합니다" if blocked else
                           "집계 값과 정렬은 맞지만 제외 진단은 상대의 차단 검토를 반영해야 합니다" if round_no == 1 else
                           "T06 제외 진단과 정상 CSV를 각각 확인하여 이 후보를 승인합니다")
                body = prose(f"독립 검토자가 {round_no}회차의 동일 후보를 열었습니다", finding,
                             "검토 판정은 해당 후보 해시와 별도 시험 수신증에 연결합니다")
                result = await self.call(client, "post", kind="review", artifact=digest, refs=[],
                                         verdict="block" if blocked else "approve", sentences=body)
                reviews.append(result["event_id"])
            for index, actor in enumerate(REVIEWERS):
                referenced = reviews[1 - index]
                body = prose(f"상대 검토 이벤트 {referenced}번을 확인했습니다",
                             "제외 진단 없음은 합격 조건 미충족입니다" if round_no == 1 else "새 후보에서 제외 진단이 복구된 데 동의합니다",
                             "검토 답변을 현재 라운드의 동일 산출물 해시에 고정합니다")
                result = await self.call(clients[actor], "post", kind="reply", artifact=digest,
                                         refs=[referenced], sentences=body)
                replies.append(result["event_id"])
            decision = prose("두 독립 검토와 두 교차 답변을 모두 확인했습니다",
                             "정상 CSV와 제외 진단을 함께 검증한 수신증을 확인했습니다",
                             "필수 시험을 통과한 후보만 최종 승인합니다")
            fields = {"artifact": digest, "refs": reviews + replies, "sentences": decision, "verdict": "accepted"}
            if round_no == 1:
                await self.call(coordinator, "decide", **fields, deny=409)
                revised = await self.call(coordinator, "revise", task_ids=[replacement_task])
                check(revised["stage"] == "work", "Change request did not reopen work")
            else:
                accepted = await self.call(coordinator, "decide", **fields)
                check(accepted["stage"] == "accepted", "Passing candidate not accepted")
            return {"round": round_no, "candidate_event": posted["event_id"], "review_events": reviews,
                    "reply_events": replies, "verification": receipt}

    async def revise(self, task):
        actor = PARENTS[0]
        async with self.group((actor,)) as clients:
            client = clients[actor]
            lease = (await self.call(client, "claim", task_id=task))["lease"]
            await self.submit(client, task, lease, "summary_cli.py", FILES, correction=True)

    async def read_and_revoke(self, hub, cookies):
        async def replay_all(client):
            events, after = [], 0
            while True:
                state = await self.call(client, "read", after=after, limit=10)
                if not state["events"]:
                    return {**state, "events": events}
                events.extend(state["events"])
                check(state["next_cursor"] > after, "Read cursor did not advance")
                after = state["next_cursor"]

        async with self.group(MAINS) as clients:
            states = [await replay_all(clients[actor]) for actor in MAINS]
            first = states[0]
            check(all(state == first for state in states), "Seats saw different replay state")
            auth = hub.auth
            cutoff = first["events"][len(first["events"]) // 2]["id"]
            replay = await self.call(clients[MAINS[0]], "read", after=cutoff, limit=50)
            check(replay["events"] == [item for item in first["events"] if item["id"] > cutoff], "Cursor replay changed order")
            auth.revoke(2, hub.engine.revoke)
            await self.call(clients[MAINS[1]], "read", deny=401)
            await self.call(clients[MAINS[1]], "post", kind="proposal", refs=[], sentences=[], deny=401)
            check(browser(hub.server_port, "/api/session", cookie=cookies[2])[2] == {"authenticated": False}, "Revoked browser session still valid")
            check(browser(hub.server_port, "/api/call/read", {}, cookies[2])[0] == 401, "Revoked browser read was allowed")
            check((await replay_all(clients[MAINS[2]]))["next_cursor"] == first["next_cursor"], "Other seat lost access after revoke")
            return first


async def scenario(hub, cookies, profiles, credentials):
    work = Rehearsal(profiles, credentials)
    parents, scopes = await work.start_and_delegate()
    await work.build(parents, scopes)
    first = await work.review(FIRST_CANDIDATE, 1, parents[0])
    await work.revise(parents[0])
    final = await work.review(FILES, 2, parents[0])
    state = await work.read_and_revoke(hub, cookies)
    check(first["verification"]["artifact"] != final["verification"]["artifact"], "Candidate was not changed")
    events = state["events"]
    discourse = [item for item in events if "sentences" in item["body"]]
    check(len(discourse) == 23 and all(len(item["body"]["sentences"]) == 15 for item in discourse), "Unexpected discourse count")
    check(all(not ({"lease", "token", "secret", "cookie", "request_id"} & item["body"].keys()) for item in events),
          "Room event exposed request credentials")
    check(state["runs"][0]["stage"] == "accepted", "Final state did not persist")
    check(len(state["tasks"]) == 4 and sum(bool(t["parent_id"]) for t in state["tasks"]) == 2, "Unexpected task hierarchy")
    patch_text = "".join(difflib.unified_diff(FIRST_CANDIDATE["summary_cli.py"].splitlines(keepends=True),
                                              FILES["summary_cli.py"].splitlines(keepends=True),
                                              fromfile="round-1/summary_cli.py", tofile="round-2/summary_cli.py"))
    windows = list(work.parallel.values())
    return {"mode": "offline synthetic role turns, actual SDK MCP and HTTP, actual fixture processes",
            "run_id": work.run, "provider_calls": 0, "network": "local loopback",
            "paired_seats": 4, "fifth_seat_denied": True, "pending_and_anonymous_denied": True,
            "revoked_bridge_and_cookie_denied": True, "matching_replay_seats": 4,
            "cursor": state["next_cursor"], "discourse_turns": len(discourse),
            "parallel_children": windows, "parallel_overlap_seconds": min(t["end"] for t in windows) - max(t["start"] for t in windows),
            "rounds": [first, final], "status": "accepted", "changed_source_diff": patch_text,
            "changed_source_diff_sha256": sha(patch_text), "tasks": state["tasks"], "events": events,
            "mcp_bridge_processes_closed": len(work.closed_children), "mcp_bridges": work.closed_children}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run a four-seat offline room rehearsal")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    started = utc()
    start_clock = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="agent-room-rehearsal-") as folder:
        db = Path(folder) / "room.db"
        credentials = Path(folder) / "credentials"
        with Hub(db, "http://127.0.0.1", 0, Engine(db), Artifacts(db)) as hub:
            hub.origin = f"http://127.0.0.1:{hub.server_port}"
            hub.host_header = f"127.0.0.1:{hub.server_port}"
            worker = threading.Thread(target=hub.serve_forever, args=(0.02,), name="rehearsal-loopback-hub")
            worker.start()
            try:
                cookies, profiles = pair_profiles(hub, db, credentials)
                report = anyio.run(scenario, hub, cookies, profiles, credentials)
            finally:
                hub.shutdown()
                worker.join(timeout=3)
                check(not worker.is_alive(), "Rehearsal HTTP server thread did not stop")
    check(not Path(folder).exists(), "Rehearsal temporary resources remain")
    report.update({"started_at": started, "ended_at": utc(), "seconds": round(time.monotonic() - start_clock, 3),
                   "temporary_storage_released": True, "loopback_server_stopped": True})
    if args.report:
        with args.report.open("x", encoding="utf-8", newline="\n") as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
            file.write("\n")
    summary = {key: report[key] for key in ("status", "run_id", "provider_calls", "paired_seats", "discourse_turns",
                                           "parallel_overlap_seconds", "mcp_bridge_processes_closed", "seconds")}
    print(json.dumps(summary))


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--stdio":
        stdio_child(sys.argv[2], sys.argv[3])
    else:
        main()
