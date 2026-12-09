#!/usr/bin/env python3
"""Message: the host's deploy webhook (ADR 0003).

Named after the remote-communication spell. CI sends `POST /_message/<project>` with the
project's token in `X-Deploy-Token`; Caddy proxies it here, and a valid request starts
gate@<project>.service and returns 202 at once (the deploy runs in the background).

Tokens come from the environment (systemd EnvironmentFile /etc/nazarick/message.env), one per
project: MESSAGE_TOKEN_<PROJECT> (upper case, '-' as '_'), at least 32 characters. Only projects
with a token exist: anything else is 404. Runs as an unprivileged user whose only right is
`sudo -n systemctl start --no-block gate@<project>.service` for the listed projects.
Generalized from nazarick-treasury's deploy/systemd/deploy-hook.py.
"""

from __future__ import annotations

import hmac
import os
import re
import subprocess
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Mapping

PREFIX = "/_message/"
TOKEN_ENV_PREFIX = "MESSAGE_TOKEN_"
PROJECT_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
MIN_TOKEN_LENGTH = 32
SYSTEMCTL = "/usr/bin/systemctl"


def tokens_from_env(env: Mapping[str, str]) -> dict[str, bytes]:
    """{project: token} from MESSAGE_TOKEN_* variables; raises ValueError on a weak or bad entry."""
    tokens: dict[str, bytes] = {}
    for key, value in env.items():
        if not key.startswith(TOKEN_ENV_PREFIX):
            continue
        project = key[len(TOKEN_ENV_PREFIX):].lower().replace("_", "-")
        if not PROJECT_RE.match(project):
            raise ValueError(f"{key}: not a valid project name")
        token = value.strip()
        if len(token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"{key}: token shorter than {MIN_TOKEN_LENGTH} characters")
        tokens[project] = token.encode("utf-8")
    return tokens


def start_gate(project: str) -> None:
    subprocess.run(["sudo", "-n", SYSTEMCTL, "start", "--no-block", f"gate@{project}.service"], check=True)


def make_server(bind: str, port: int, tokens: Mapping[str, bytes],
                trigger_fn: Callable[[str], None] = start_gate) -> ThreadingHTTPServer:
    class MessageHandler(BaseHTTPRequestHandler):
        server_version = "message"
        sys_version = ""

        def _send(self, status: HTTPStatus, body: bytes = b"") -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _project(self) -> str | None:
            if not self.path.startswith(PREFIX):
                return None
            project = self.path[len(PREFIX):]
            return project if project in tokens else None

        def _reject(self) -> None:
            if self._project() is None:
                self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            else:
                self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"method not allowed\n")

        do_GET = do_HEAD = do_PUT = do_DELETE = do_PATCH = _reject  # noqa: N815

        def do_POST(self) -> None:  # noqa: N802
            project = self._project()
            if project is None:
                self._send(HTTPStatus.NOT_FOUND, b"not found\n")
                return
            provided = (self.headers.get("X-Deploy-Token") or "").encode("utf-8")
            if not hmac.compare_digest(provided, tokens[project]):
                self._send(HTTPStatus.UNAUTHORIZED, b"unauthorized\n")
                return
            try:
                trigger_fn(project)
            except Exception as exc:  # noqa: BLE001
                self.log_error("gate trigger for %s failed: %s", project, type(exc).__name__)
                self._send(HTTPStatus.INTERNAL_SERVER_ERROR, b"trigger failed\n")
                return
            self._send(HTTPStatus.ACCEPTED, b"accepted\n")

    return ThreadingHTTPServer((bind, port), MessageHandler)


def main() -> int:
    try:
        tokens = tokens_from_env(os.environ)
    except ValueError as exc:
        print(f"message: {exc}", file=sys.stderr)
        return 1
    if not tokens:
        print("message: no MESSAGE_TOKEN_<PROJECT> is set", file=sys.stderr)
        return 1
    bind = os.environ.get("MESSAGE_BIND", "127.0.0.1")
    port = int(os.environ.get("MESSAGE_PORT", "9000"))
    server = make_server(bind, port, tokens)
    print(f"message: listening on {bind}:{port} for {', '.join(sorted(tokens))}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
