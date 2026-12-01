"""Serve the Flowroom tools through MCP SDK Streamable HTTP on the LAN hub."""

import asyncio
from pathlib import Path

from auth import AuthError
from bridge import build_room_server
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from server import MAX_BODY


class LanMcp:
    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def handle(self, handler):
        if Path(handler.server.db_path).resolve() != self.db_path:
            raise RuntimeError("MCP and the LAN hub must use the same database")
        auth = handler.server.auth
        token = handler.bridge_token()
        with auth.transaction() as conn:
            if not auth.actor(conn, token, "bridge"):
                raise AuthError("authentication_required", 401)
        if handler.command != "POST":
            # Stateless JSON has no server-initiated SSE or session to delete.
            handler.send_response(405)
            handler.send_header("Allow", "POST")
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return

        headers = []
        for name in ("Host", "Origin", "Content-Type", "Accept", "MCP-Protocol-Version", "MCP-Session-Id"):
            value = handler.single_header(name)
            if value is not None:
                headers.append((name.lower().encode("ascii"), value.encode("latin-1")))
        body = handler.read_body()
        headers.append((b"content-length", str(len(body)).encode("ascii")))

        def room_request(action, data):
            with auth.transaction() as conn:
                actor = auth.actor(conn, token, "bridge")
                if not actor:
                    raise ToolError("authentication_required")
                try:
                    result = handler.backend_call(actor, action, data)
                except AuthError as error:
                    raise ToolError(str(error)) from None
                if action == "read":
                    result["members"] = auth.members(conn)
                return result

        scheme, _, host = handler.request_origin.partition("://")
        app = build_room_server(room_request, log_level="WARNING").streamable_http_app(
            json_response=True,
            stateless_http=True,
            max_request_body_size=MAX_BODY,
            transport_security=TransportSecuritySettings(
                allowed_hosts=[host], allowed_origins=[handler.request_origin],
            ),
        )
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": handler.request_version[5:],
            "method": "POST", "scheme": scheme, "path": "/mcp", "root_path": "", "query_string": b"",
            "headers": headers, "client": handler.client_address, "server": handler.server.server_address,
        }
        status, payload, content_type = asyncio.run(exchange(app, scope, body))
        handler.send_data(status, payload, content_type)


async def exchange(app, scope, body):
    # POST responses from this SDK configuration are JSON or empty.
    messages = []

    async def receive():
        nonlocal body
        if body is None:
            return {"type": "http.disconnect"}
        data, body = body, None
        return {"type": "http.request", "body": data, "more_body": False}

    async def send(message):
        messages.append(message)

    async with app.router.lifespan_context(app):
        await app(scope, receive, send)
    start = messages[0]
    headers = dict(start.get("headers", []))
    return (start["status"], b"".join(message.get("body", b"") for message in messages[1:]),
            headers.get(b"content-type", b"application/json").decode("latin-1"))
