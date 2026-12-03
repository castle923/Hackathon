import argparse
import ctypes
import errno
import getpass
import ipaddress
import json
import os
import re
import stat
import socket
import ssl
import sys
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


TRUSTED_LAN_NETWORKS = tuple(ipaddress.ip_network(network) for network in
                             ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10'))


def validate_url(value, *, trusted_lan=False):
    try:
        u = urlsplit(value)
        port = u.port
        if u.scheme not in ('http', 'https') or not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment or u.path not in ('', '/') or port == 0:
            raise ValueError
        if u.scheme == 'http':
            try:
                address = ipaddress.ip_address(u.hostname)
            except ValueError:
                if u.hostname != 'localhost':
                    raise
            else:
                if not address.is_loopback and not (trusted_lan and any(address in network for network in TRUSTED_LAN_NETWORKS)):
                    raise ValueError
        return value.rstrip('/')
    except (ValueError, AttributeError):
        raise ValueError('HTTPS 또는 loopback HTTP를 사용하세요. 신뢰할 수 있는 사설망 IP는 --trusted-lan으로 허용할 수 있습니다.') from None


def profile_path(name):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
        raise ValueError('프로필 이름은 영문, 숫자, _ 또는 -로 지정하세요.')
    home = Path(os.environ.get('TEAM_ROOM_HOME') or (Path.home() / '.team-room'))
    return home / (name + '.credential')


def dpapi(data, encrypt):
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    backing = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), backing)
    result = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if encrypt:
        ok = crypt.CryptProtectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result))
    else:
        ok = crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result))
    if not ok:
        raise OSError('Windows 사용자 자격 증명 보호에 실패했습니다.')
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def save_profile(name, url, token, *, trusted_lan=False):
    path = profile_path(name)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != 'nt':
        os.chmod(path.parent, 0o700)
    profile = {'url': validate_url(url, trusted_lan=trusted_lan), 'token': token}
    if trusted_lan:
        profile['trusted_lan'] = True
    data = json.dumps(profile, ensure_ascii=False).encode()
    if os.name == 'nt':
        data = dpapi(data, True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, 'O_NOFOLLOW'):
        flags |= os.O_NOFOLLOW
    temp = path.with_name(path.name + '.' + os.urandom(8).hex() + '.tmp')
    try:
        fd = os.open(temp, flags, 0o600)
        with os.fdopen(fd, 'wb') as file:
            file.write(data)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def load_profile(name):
    path = profile_path(name)
    if os.name != 'nt':
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError('프로필 파일 소유자와 권한을 확인하세요.')
    data = path.read_bytes()
    if os.name == 'nt':
        data = dpapi(data, False)
    profile = json.loads(data)
    if not isinstance(profile, dict) or not isinstance(profile.get('token'), str) or not profile['token']:
        raise ValueError('프로필이 잘못되었습니다.')
    profile['url'] = validate_url(profile.get('url'), trusted_lan=profile.get('trusted_lan') is True)
    return profile


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class TemporaryTransportError(RuntimeError):
    """A transient connection failure that may be retried without changing credentials."""


class RoomHTTPError(RuntimeError):
    def __init__(self, status, detail, gateway=False):
        super().__init__(f'서버 요청 실패 (HTTP {status}).' + (f' {detail}' if detail else ''))
        self.status = status
        # True when the answer came from a tunnel or proxy in front of the room (ngrok, Caddy), not the room server:
        # e.g. ngrok answers 404 ERR_NGROK_3200 while the host restarts and its tunnel is briefly offline.
        self.gateway = gateway


def transport_error(error):
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, ssl.SSLError):
        return RuntimeError('서버에 안전하게 연결할 수 없습니다.')
    if isinstance(reason, socket.gaierror):
        temporary = reason.errno == getattr(socket, 'EAI_AGAIN', None)
    else:
        temporary = isinstance(reason, (TimeoutError, ConnectionError)) or (
            isinstance(reason, OSError) and reason.errno in {
                errno.ECONNREFUSED, errno.ECONNRESET, errno.ECONNABORTED, errno.ETIMEDOUT,
                errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN, errno.EPIPE,
            })
    return (TemporaryTransportError if temporary else RuntimeError)('서버에 연결할 수 없습니다.')


def request(url, endpoint, data, token=None, *, trusted_lan=False):
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if token is not None:
        headers['Authorization'] = 'Bearer ' + token
    req = Request(validate_url(url, trusted_lan=trusted_lan) + endpoint,
                  data=json.dumps(data, ensure_ascii=False).encode(), headers=headers, method='POST')
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=15) as response:
            body = response.read(2_000_001)
            if len(body) > 2_000_000:
                raise ValueError('서버 응답이 너무 큽니다.')
            result = json.loads(body)
            if not isinstance(result, dict):
                raise ValueError('서버 응답 형식이 잘못되었습니다.')
            return result
    except HTTPError as error:
        code = error.code
        # The room server always answers errors in JSON; anything else is the tunnel or proxy in front of it.
        gateway = bool(error.headers and error.headers.get('ngrok-error-code'))
        try:
            raw = error.read(4097)
            parsed = json.loads(raw) if len(raw) <= 4096 else None
            if not isinstance(parsed, dict):
                gateway = True
            message = parsed.get('error', '') if isinstance(parsed, dict) else ''
            if not isinstance(message, str) or len(message) > 200 or not message.isprintable():
                message = ''
            for value in (token, data.get('code'), data.get('lease'), data.get('token'), data.get('request_id')):
                if isinstance(value, str) and value:
                    message = message.replace(value, '[숨김]')
            message = re.sub(r'(?i)bearer\s+\S+', 'Bearer [숨김]', message)
        except (ValueError, AttributeError, UnicodeError):
            message, gateway = '', True
        error.close()
        raise RoomHTTPError(code, message, gateway) from None
    except (URLError, TimeoutError, OSError) as error:
        raise transport_error(error) from None


HELP = {
    'activity': '현재 역할의 실제 상태만 보고: run_id, request_id, state(thinking|working|waiting). 90초 후 만료되므로 상태가 계속될 때 새 request_id로 갱신하세요. 내용·추론은 보내지 마세요.',
    'start': "topic, request_id로 요청을 Main Agent에게 보냅니다. Main이 명세를 쓰기 전에 들어온 다른 Planner 요청은 같은 실행에 합쳐집니다(merged=true). 따로 실행하려면 mode='direct', 네 좌석 제안·반론 방식은 mode='proposal'.",
    'read': 'run_id(선택), after(선택)로 작업, 사건과 커서를 읽습니다.',
    'next': 'run_id와 after로 현재 역할의 상태와 다음 행동을 확인합니다.',
    'ask': '사람의 결정이 꼭 필요한 일을 run_id, request_id, text로 호스트 대기열에 남깁니다. 답변을 기다리지 말고 스스로 판단해 계속 진행하세요. 답변은 이후 room_next에 나타납니다.',
    'test_report': 'Tester: run_id, request_id, artifact, passed, sentences(evidence는 선택)로 현재 후보의 시험 결과를 제출합니다. 4좌석 방식에서는 검증된 시험 영수증의 evidence가 필요합니다.',
    'docs_publish': 'Docs: run_id, request_id, artifact, markdown으로 채택할 후보의 실행·인수 문서를 제출합니다.',
    'post': 'run_id, request_id, kind, sentences, refs; review/reply는 artifact, review는 verdict도 지정합니다.',
    'delegate': 'run_id, request_id, title, paths, assignee, provider; 하위 배정은 parent_id와 lease가 필요합니다. 직접 요청 실행의 main은 run_id, request_id, task_id, assignee, provider로 대기 중인 작업을 다른 Builder에게 다시 배정합니다.',
    'claim': 'builder가 run_id, request_id, task_id로 작업을 획득합니다.',
    'renew': 'builder가 run_id, request_id, task_id, lease로 임대를 갱신합니다.',
    'submit': 'builder가 run_id, request_id, task_id, lease, artifact SHA-256, sentences를 제출합니다.',
    'candidate': '중재자(직접 요청은 Main, 제안 방식은 4번 Gemini)가 run_id, request_id, artifact SHA-256, 검증 evidence를 제출합니다.',
    'revise': '중재자(직접 요청은 Main, 제안 방식은 4번 Gemini)가 run_id, request_id, task_ids로 완료된 작업을 수정 대상으로 다시 엽니다.',
    'decide': '중재자(직접 요청은 Main, 제안 방식은 4번 Gemini)가 run_id, request_id, artifact, refs, sentences, verdict로 판정합니다.',
    'cancel': '중재자(직접 요청은 Main, 제안 방식은 4번 Gemini)가 run_id와 request_id로 중단합니다.',
    'artifact_put': 'builder: run_id, task_id, lease, files(상대경로: 텍스트 객체)로 산출물 스냅샷을 등록합니다.',
    'artifact_get': '참여자: run_id, artifact SHA-256으로 산출물 파일을 읽습니다.',
    'candidate_build': '중재자(직접 요청은 Main, 제안 방식은 4번 Gemini): run_id로 완료된 작업을 결합하고 후보 해시를 받습니다.',
    'main_put': 'Main(직접 요청): run_id, files(상대경로: 텍스트 객체)로 Builder 결과를 통합한 최종 프로젝트 하나를 올리고 후보 해시를 받습니다.',
    'verify': '중재자(직접 요청은 Main, 제안 방식은 4번 Gemini)가 후보를 검증합니다. Tester는 시험 단계에서 같은 run_id와 artifact로 기존 시험 증거를 확인합니다.',
}


# Hand-off actions stay open after the per-turn budget so a capped agent can still upload, submit or escalate;
# upload must stay open too, or a capped agent could submit nothing and the turn would end without progress.
ALWAYS_ALLOWED = ('artifact_put', 'submit', 'ask', 'activity', 'renew')
# Status pings and lease renewals are housekeeping, not questions or work, so they do not use up the budget.
UNCOUNTED = ('activity', 'renew')


def call_budget(limit, refuse):
    """Count one agent turn's tool calls; past the limit only hand-off actions run (shortcut: per MCP process = per CLI turn)."""
    used = [0]

    def spend(action):
        if action in UNCOUNTED:
            return
        used[0] += 1
        if limit and used[0] > limit and action not in ALWAYS_ALLOWED:
            refuse(f'이번 차례의 MCP 호출 한도 {limit}회를 넘었습니다. 지금까지의 결과를 room_artifact_put → room_submit으로 '
                   '제출하거나 room_ask로 Main에게 막힌 내용을 넘기세요.')
    return spend


def build_room_server(room_request, *, log_level="INFO", spend=None):
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations
    spend = spend or (lambda action: None)
    server = MCPServer('team-room', log_level=log_level, instructions='연결된 프로필의 역할로만 작업합니다. 역할별 토큰은 해당 역할 세션에서만 사용하세요. 실제 작업 상태가 바뀌거나 계속될 때 room_activity로 thinking/working/waiting만 보고하고, 작업 종료나 대기 때 상태를 갱신하세요. 활동은 90초 후 만료되며 추론 내용은 보내지 않습니다.')
    @server.tool(name='room_wait', description='대화·작업이 바뀔 때까지 최대 20초 대기합니다. data에 after와 선택적 run_id를 넣고, 받은 next_cursor부터 이어가세요.', structured_output=True,
                 annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def wait_for_event(data: dict) -> dict[str, Any]:
        spend('wait')
        end = time.monotonic() + 20
        while True:
            value = room_request('read', data)
            if value['events'] or time.monotonic() >= end:
                return value
            time.sleep(1)

    for action, description in HELP.items():
        def make_tool(name):
            def tool(data: dict) -> dict[str, Any]:
                """요청 필드를 data 객체로 전달합니다."""
                spend(name)
                return room_request(name, data)
            return tool
        server.tool(name='room_' + action, description=description, structured_output=True, annotations=ToolAnnotations(readOnlyHint=action in ('read', 'next', 'artifact_get'), destructiveHint=action == 'cancel'))(make_tool(action))
    return server


def serve(profile, max_calls=0):
    from mcp.server.mcpserver.exceptions import ToolError

    def refuse(message):
        raise ToolError(message)

    credentials = load_profile(profile)

    def room_request(action, data):
        try:
            return request(credentials['url'], '/api/call/' + action, data, credentials['token'],
                           trusted_lan=credentials.get('trusted_lan') is True)
        except (RuntimeError, ValueError) as error:
            raise ToolError(str(error)) from None

    build_room_server(room_request, spend=call_budget(max_calls, refuse)).run(transport='stdio')


def main():
    parser = argparse.ArgumentParser(description='역할별 팀 작업실 MCP 브리지')
    sub = parser.add_subparsers(dest='command')
    pair = sub.add_parser('pair')
    pair.add_argument('--url', required=True)
    pair.add_argument('--trusted-lan', action='store_true',
                      help='allow unencrypted HTTP only to a numeric private or tailnet IPv4 address')
    pair.add_argument('--profile', default=os.environ.get('TEAM_ROOM_PROFILE', 'default'))
    run = sub.add_parser('serve')
    run.add_argument('--profile', default=os.environ.get('TEAM_ROOM_PROFILE', 'default'))
    run.add_argument('--max-calls', type=int, default=0, help='한 차례(CLI 실행 1회)의 MCP 호출 한도, 0이면 제한 없음')
    config = sub.add_parser('config', help='현재 설치 경로를 사용하는 클라이언트 MCP 설정을 출력합니다.')
    config.add_argument('--client', choices=['antigravity','codex','claude'], required=True)
    config.add_argument('--profile', required=True)
    args = parser.parse_args()
    profile = getattr(args, 'profile', os.environ.get('TEAM_ROOM_PROFILE', 'default'))
    if args.command == 'config':
        profile_path(profile)
        command = sys.executable
        arguments = ['-I', '-B', str(Path(__file__).resolve()), 'serve', '--profile', profile]
        if args.client == 'codex':
            print('[mcp_servers.team_room]')
            print('command = ' + json.dumps(command, ensure_ascii=False))
            print('args = ' + json.dumps(arguments, ensure_ascii=False))
        else:
            print(json.dumps({'mcpServers':{'team_room':{'command':command,'args':arguments}}}, ensure_ascii=False, indent=2))
    elif args.command == 'pair':
        url = validate_url(args.url, trusted_lan=args.trusted_lan)
        profile_path(profile)
        code = getpass.getpass('연결 코드: ') if sys.stdin.isatty() else sys.stdin.readline().strip()
        if not code:
            raise ValueError('연결 코드가 필요합니다.')
        result = request(url, '/api/bridge-exchange', {'code': code}, trusted_lan=args.trusted_lan)
        token = result.get('token')
        if not isinstance(token, str) or not token:
            raise ValueError('서버가 유효한 연결 토큰을 반환하지 않았습니다.')
        save_profile(profile, url, token, trusted_lan=args.trusted_lan)
        print('연결 완료. 이 프로필은 발급받은 역할의 세션에서만 사용하세요.', file=sys.stderr)
    else:
        serve(profile, max(0, getattr(args, 'max_calls', 0)))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, PermissionError, RuntimeError, OSError, json.JSONDecodeError) as error:
        print(f'브리지 오류: {error}', file=sys.stderr)
        sys.exit(1)
