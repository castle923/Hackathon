"""Run one real Gemini proposal in a disposable host-local Flowroom."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from admin_check_room import check_room, proposal_receipt
from agy_runtime import configure_workspace, launch_agy, prepare_agy, prepare_python
from bridge import profile_path, save_profile


MODEL = "gemini-4-hydrogen-medium"
CHECK_TOOLS = ("room_read", "room_next", "room_activity", "room_post")


def run_check(executable, python):
    with TemporaryDirectory(prefix="flowroom-admin-check-") as scratch:
        root = Path(scratch)
        workspace = root / "workspace"
        workspace.mkdir()
        profile = "admin-check-" + uuid4().hex
        credential = profile_path(profile)
        with check_room(root) as (hub, token, run_id):
            try:
                save_profile(profile, hub.local_origin, token)
                config = configure_workspace(workspace, python, profile)
                data = json.loads(config.read_text(encoding="utf-8"))
                server = data["mcpServers"]["team_room"]
                server["enabledTools"] = CHECK_TOOLS
                server["tools"] = {tool: {"eager": True} for tool in CHECK_TOOLS}
                if os.environ.get("TEAM_ROOM_HOME"):
                    server["env"] = {"TEAM_ROOM_HOME": str(credential.parent.resolve())}
                config.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                prompt = (
                    f"관리자 전용 Flowroom 테스트입니다. team_room MCP의 room_read와 room_next로 실행 {run_id}의 "
                    "주제와 역할을 확인하세요. 그 주제에 맞는 첫 제안을 작성해 room_post로 한 번 제출하세요. "
                    f"data 객체에 run_id={run_id}, request_id='admin-first-proposal', kind='proposal', "
                    "refs=[], sentences에는 각각 마침표로 끝나는 한국어 15문장을 배열로 넣으세요. "
                    "파일 작업이나 다른 도구는 필요 없습니다. 성공하면 반환된 이벤트 번호를 알려주고 멈추세요."
                )
                print(f"관리자 전용 방 · Gemini Planner · {MODEL}", flush=True)
                print("Gemini가 테스트 주제를 읽고 첫 제안을 제출합니다. 서버가 수신하면 이 창에 본문이 표시됩니다.", flush=True)
                permissions = {"allow": [f"mcp(team_room/{tool})" for tool in CHECK_TOOLS]}
                result = subprocess.run([str(executable), "--model", MODEL, "--settings", json.dumps({"permissions": permissions}),
                                         "--print-timeout", "120s", "-p", prompt], cwd=workspace)
                receipt = proposal_receipt(hub, run_id)
                if receipt:
                    event_id, sentences = receipt
                    print(f"연결 확인 완료 · 테스트 실행 #{run_id}에 Gemini Planner 제안 1건이 저장되었습니다.", flush=True)
                    print(f"서버 기록 · 이벤트 #{event_id} · {len(sentences)}문장")
                    for index, sentence in enumerate(sentences, 1):
                        print(f"{index}. {''.join(c for c in sentence if c.isprintable())}")
                    return 0
                print("제안 수신 전 종료되었습니다. 위 Antigravity 출력에서 오류를 확인하세요.",
                      file=sys.stderr, flush=True)
                return result.returncode or 1
            finally:
                credential.unlink(missing_ok=True)


def main():
    executable = prepare_agy()
    python = prepare_python()
    result = run_check(executable, python)
    if result and sys.stdin.isatty():
        choice = input("Google 로그인이 필요하면 L, 종료하려면 Enter를 누르세요. ").strip().lower()
        if choice == "l":
            print("Antigravity에서 로그인한 뒤 /exit를 입력하면 점검을 다시 시작합니다.", flush=True)
            with TemporaryDirectory(prefix="flowroom-admin-login-") as login_dir:
                if launch_agy(executable, Path(login_dir)) == 0:
                    return run_check(executable, python)
    return result


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit("관리자 점검을 중단했습니다.")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"관리자 연결 점검 오류 · {error}")
