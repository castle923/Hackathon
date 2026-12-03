"""Open a team member's Gemini Planner in Antigravity using their own browser and account."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys

import bridge
from agy_pairing import browser_pair
from agy_runtime import configure_app, configure_workspace, launch_agy, prepare_agy, prepare_python, write_guide
from room_paths import room_db, team_address_file
from runner import profile_lock


ROOT = Path(__file__).resolve().parent


def room_address(value=None, trusted_lan=False):
    if value is None:
        address_file = team_address_file()
        if address_file.is_file():
            saved = address_file.read_text(encoding='utf-8-sig').strip()
            try:
                return bridge.validate_url(saved, trusted_lan=trusted_lan)
            except ValueError:
                # e.g. a LAN http:// address saved by the role launcher: this launcher cannot use it, so ask instead.
                print(f'저장된 주소 {saved} 는 이 실행기에서 쓸 수 없어 다시 묻습니다.', flush=True)
        if value is None and room_db().is_file() and (ROOT / 'ip_share.py').is_file():
            from ip_share import get_saved_origin
            value, _ = get_saved_origin()
        if value is None:
            value = input('호스트에게 받은 팀 HTTPS 주소를 붙여넣으세요: ').strip()
    return bridge.validate_url(value, trusted_lan=trusted_lan)


def check_profile(origin, token):
    result = bridge.request(origin, '/api/call/read', {'after': 0, 'limit': 1}, token)
    if not isinstance(result.get('runs'), list):
        raise ValueError('이 주소에서 협업방 실행 목록을 확인할 수 없습니다.')


def code_pair(origin, read_code=None):
    """Pair with a Planner code issued from the seat's 'CLI 연결 코드' panel, without browser approval."""
    if read_code is None:
        import getpass
        read_code = lambda: getpass.getpass('좌석 화면 CLI 연결 코드(Planner · Gemini)에서 발급한 코드: ')
    code = read_code().strip()
    if not code:
        raise ValueError('연결 코드가 필요합니다.')
    result = bridge.request(origin, '/api/bridge-exchange', {'code': code})
    token = result.get('token')
    if not isinstance(token, str) or not token:
        raise ValueError('협업방이 유효한 연결 토큰을 반환하지 않았습니다.')
    if (result.get('role'), result.get('provider')) not in ((None, None), ('planner', 'gemini')):
        raise ValueError('Planner · Gemini로 발급한 코드가 아닙니다. 좌석 화면에서 역할과 클라이언트를 확인하세요.')
    return result.get('seat'), token


def connect(origin, profile, reconnect, with_code=False):
    if with_code:
        seat, token = code_pair(origin)
        check_profile(origin, token)
        bridge.save_profile(profile, origin, token)
        print(f'Gemini {seat:02d} Planner가 협업방에 연결되었습니다.' if isinstance(seat, int) else 'Gemini Planner가 협업방에 연결되었습니다.', flush=True)
        return
    if not reconnect:
        try:
            previous = bridge.load_profile(profile)
        except FileNotFoundError:
            previous = None
        if previous and previous['url'] == origin:
            try:
                check_profile(origin, previous['token'])
                print('이 PC의 기존 Gemini Planner 연결을 확인했습니다.', flush=True)
                return
            except bridge.RoomHTTPError as error:
                if error.status not in (401, 403):
                    raise
    print('브라우저에서 팀원 좌석으로 입장한 뒤 “Gemini Planner 연결 승인”을 누르세요. '
          '브라우저 승인이 어려우면 Ctrl+C 후 --code로 다시 실행해 좌석 화면의 CLI 연결 코드를 붙여넣을 수 있습니다.', flush=True)
    seat, token = browser_pair(origin)
    check_profile(origin, token)
    bridge.save_profile(profile, origin, token)
    print(f'Gemini {seat:02d} Planner가 협업방에 연결되었습니다.', flush=True)


def start(origin, workspace=None, reconnect=False, assume_yes=False, with_code=False):
    room_id = hashlib.sha256(origin.encode('utf-8')).hexdigest()[:16]
    profile = 'agy-planner-' + room_id
    folder = workspace if workspace is not None else Path.home() / 'Flowroom' / room_id
    folder = folder.expanduser().resolve()
    with profile_lock(profile):
        print(f'협업방  {origin}\n작업 폴더  {folder}', flush=True)
        if workspace is None:
            folder.mkdir(parents=True, exist_ok=True)
        elif not folder.is_dir():
            raise ValueError('Antigravity에서 열 기존 프로젝트 폴더를 지정하세요.')
        executable = prepare_agy(assume_yes)
        python = prepare_python()
        configure_workspace(folder, python, profile)
        write_guide(folder)
        try:
            app_config = configure_app(python, profile)
            print(f'Antigravity 앱에도 team_room을 등록했습니다. {app_config}', flush=True)
        except (ValueError, OSError, RuntimeError) as error:
            # The CLI still works; only the desktop app keeps its own setting.
            print(f'Antigravity 앱 설정은 바꾸지 않았습니다. {error}', flush=True)
        connect(origin, profile, reconnect, with_code)
        print('Antigravity를 엽니다. 처음이면 본인의 Google 계정으로 로그인하세요. '
              '/mcp에서 team_room을 확인할 수 있습니다.', flush=True)
        return launch_agy(executable, folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--room', help='팀 HTTPS 주소')
    parser.add_argument('--workspace', type=Path, help='Antigravity로 열 작업 폴더')
    parser.add_argument('--reconnect', action='store_true', help='저장된 연결 대신 브라우저에서 좌석을 다시 인증')
    parser.add_argument('--yes', action='store_true', help='Antigravity CLI가 없으면 묻지 않고 공식 설치')
    parser.add_argument('--code', action='store_true', help='브라우저 승인 대신 좌석 화면의 CLI 연결 코드(Planner · Gemini)로 연결')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('이 더블클릭 실행기는 Windows용입니다.')
    try:
        return start(room_address(args.room), args.workspace, args.reconnect, args.yes, args.code)
    except (KeyboardInterrupt, EOFError):
        print('연결을 취소했습니다.', file=sys.stderr)
        return 1
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'Antigravity 연결을 완료하지 못했습니다. {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
