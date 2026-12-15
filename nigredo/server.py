#!/usr/bin/env python3
"""Nigredo: Nazarick's shared household presence service (ADR 0008).

Named after Albedo's older sister who specializes in divination and locating people. Accepts
authenticated Wi-Fi presence heartbeats on `POST /presence` (fronted by Caddy's `POST /_presence`
over `albedo-internal`) and serves derived per-slot presence (`"a"`, `"b"` -> `"home"`, `"away"`,
`"unknown"`) on `GET /presence` over the `--internal` `nigredo-net` bridge.

Python standard library only. Logs carry counts and status codes only, never tokens or request
bodies.
"""

from __future__ import annotations

import collections
import hmac
import json
import math
import os
import signal
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, TextIO

SLOTS: tuple[str, ...] = ("a", "b")
ALLOWED_SOURCES: frozenset[str] = frozenset({"wifi"})
ALLOWED_LOG_METHODS: frozenset[str] = frozenset(
    {"GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"}
)
MAX_BODY_BYTES = 256
RATE_LIMIT_MAX = 12
RATE_LIMIT_WINDOW = 60.0
HEARTBEAT_STALE = 300.0
AWAY_DEBOUNCE = 600.0
WARMUP_GRACE = 600.0
SOCKET_TIMEOUT = 5.0


def _is_finite_number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(float(value))


def _check_bearer(header_value: str | None, expected: str) -> bool:
    if not header_value or not expected:
        return False
    if not header_value.startswith("Bearer "):
        return False
    provided = header_value[7:]
    if not provided:
        return False
    try:
        provided_bytes = provided.encode("utf-8")
        expected_bytes = expected.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(provided_bytes, expected_bytes)


def validate_payload(raw: bytes) -> tuple[list[str], str]:
    """Validate strict closed JSON schema for `POST /presence`."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("body is not valid UTF-8") from exc

    def _reject_constants(constant: str) -> object:
        raise ValueError(f"JSON constant {constant} is not allowed")

    try:
        payload = json.loads(text, parse_constant=_reject_constants)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError("invalid JSON body") from exc

    if type(payload) is not dict:
        raise ValueError("JSON root must be an object")
    if "present" not in payload:
        raise ValueError("missing required field 'present'")
    if not (set(payload.keys()) <= {"present", "source"}):
        raise ValueError("unknown field in payload")

    present = payload["present"]
    if type(present) is not list:
        raise ValueError("'present' must be a JSON array")
    if len(present) > len(SLOTS):
        raise ValueError("too many entries in 'present'")
    for item in present:
        if type(item) is not str or item not in SLOTS:
            raise ValueError("invalid member slot in 'present'")
    if len(set(present)) != len(present):
        raise ValueError("duplicate member slots in 'present'")

    source = "wifi"
    if "source" in payload:
        raw_source = payload["source"]
        if type(raw_source) is not str or raw_source not in ALLOWED_SOURCES:
            raise ValueError("invalid 'source'")
        source = raw_source

    return list(present), source


class SlidingWindowLimiter:
    """Thread-safe sliding-window rate limiter."""

    def __init__(
        self,
        limit: int = RATE_LIMIT_MAX,
        window: float = RATE_LIMIT_WINDOW,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._timestamps: collections.deque[float] = collections.deque()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            now = float(self._clock())
            while self._timestamps and (now - self._timestamps[0]) >= self._window:
                self._timestamps.popleft()
            if len(self._timestamps) >= self._limit:
                return False
            self._timestamps.append(now)
            return True


class PresenceStore:
    """Thread-safe presence timestamp store with atomic JSON persistence."""

    def __init__(
        self,
        state_path: Path,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._state_path = Path(state_path)
        self._clock = clock
        self._lock = threading.Lock()
        self._session_started_at: float | None = None
        self._last_heartbeat_at: float | None = None
        self._last_seen_at: dict[str, float] = {}
        self._load()

    def _reset_empty(self) -> None:
        self._session_started_at = None
        self._last_heartbeat_at = None
        self._last_seen_at = {}

    def _load(self) -> None:
        if not self._state_path.exists():
            return
        try:
            raw = self._state_path.read_bytes()
            data = json.loads(raw.decode("utf-8"))
            if type(data) is not dict:
                raise ValueError("state root is not an object")
            sess = data.get("session_started_at")
            last_hb = data.get("last_heartbeat_at")
            seen = data.get("last_seen_at", {})
            if sess is not None and not _is_finite_number(sess):
                raise ValueError("invalid session_started_at")
            if last_hb is not None and not _is_finite_number(last_hb):
                raise ValueError("invalid last_heartbeat_at")
            if type(seen) is not dict:
                raise ValueError("invalid last_seen_at")
            parsed_seen: dict[str, float] = {}
            for key, val in seen.items():
                if key not in SLOTS or not _is_finite_number(val):
                    raise ValueError("invalid slot entry")
                parsed_seen[key] = float(val)
            self._session_started_at = float(sess) if sess is not None else None
            self._last_heartbeat_at = float(last_hb) if last_hb is not None else None
            self._last_seen_at = parsed_seen
        except (OSError, UnicodeDecodeError, ValueError):
            print("nigredo: ignoring invalid state file, starting fresh", file=sys.stderr, flush=True)
            self._reset_empty()

    def _save_locked(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(
            {
                "last_heartbeat_at": self._last_heartbeat_at,
                "last_seen_at": self._last_seen_at,
                "session_started_at": self._session_started_at,
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=self._state_path.parent,
                prefix=".presence.",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(serialized)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self._state_path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def record_heartbeat(self, present: list[str], source: str = "wifi") -> None:
        if source not in ALLOWED_SOURCES:
            raise ValueError("unsupported source")
        with self._lock:
            now = float(self._clock())
            if self._last_heartbeat_at is None or (now - self._last_heartbeat_at) > HEARTBEAT_STALE:
                self._session_started_at = now
            self._last_heartbeat_at = now
            for slot in present:
                if slot in SLOTS:
                    self._last_seen_at[slot] = now
            self._save_locked()

    def get_presence(self) -> dict[str, object]:
        with self._lock:
            now = float(self._clock())
            last_hb = self._last_heartbeat_at
            sess_start = self._session_started_at
            seen = dict(self._last_seen_at)

        members: dict[str, str] = {}
        for slot in SLOTS:
            if last_hb is None or (now - last_hb) > HEARTBEAT_STALE:
                members[slot] = "unknown"
            elif slot in seen and (now - seen[slot]) <= AWAY_DEBOUNCE:
                members[slot] = "home"
            elif (
                sess_start is not None
                and (now - sess_start) < WARMUP_GRACE
                and (slot not in seen or seen[slot] < sess_start)
            ):
                members[slot] = "unknown"
            else:
                members[slot] = "away"

        return {"members": members, "source": "wifi"}


class _NigredoHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        *,
        store: PresenceStore,
        limiter: SlidingWindowLimiter,
        ingest_token: str,
        read_token: str,
        log_stream: TextIO | None = None,
    ) -> None:
        super().__init__(server_address, handler_cls)
        self.store = store
        self.limiter = limiter
        self.ingest_token = ingest_token.strip()
        self.read_token = read_token.strip()
        self.log_stream = log_stream

    def finish_request(self, request: object, client_address: object) -> None:
        if hasattr(request, "settimeout"):
            request.settimeout(SOCKET_TIMEOUT)  # type: ignore[attr-defined]
        super().finish_request(request, client_address)  # type: ignore[arg-type]

    def handle_error(self, request: object, client_address: object) -> None:
        # Never print client IP addresses or tracebacks to stderr.
        stream = self.log_stream if self.log_stream is not None else sys.stderr
        print("nigredo: request handling error", file=stream, flush=True)


class _PresenceHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "nigredo"
    sys_version = ""

    @property
    def _srv(self) -> _NigredoHTTPServer:
        return self.server  # type: ignore[return-value]

    def _emit_log(self, message: str) -> None:
        stream = self._srv.log_stream if self._srv.log_stream is not None else sys.stderr
        print(f"nigredo: {message}", file=stream, flush=True)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # Never log raw request lines, client addresses, headers, or query parameters.
        return

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        # Override stdlib HTML error generator so unparsed input is never echoed back.
        if getattr(self, "request_version", "HTTP/0.9") == "HTTP/0.9":
            self.request_version = self.protocol_version
        self.close_connection = True
        self._respond(int(code), b"", content_type="text/plain; charset=utf-8")

    def _respond(
        self,
        status: int,
        body: bytes,
        *,
        content_type: str = "text/plain; charset=utf-8",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for key, val in extra_headers.items():
                self.send_header(key, val)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if status != 204 and body:
            self.wfile.write(body)
        if status >= 400:
            raw_cmd = getattr(self, "command", None)
            safe_cmd = (
                "-"
                if raw_cmd is None
                else (raw_cmd if raw_cmd in ALLOWED_LOG_METHODS else "<other>")
            )
            raw_path = getattr(self, "path", None)
            known_path = raw_path if raw_path in ("/healthz", "/presence") else "<other>"
            self._emit_log(f"{safe_cmd} {known_path} -> {status}")

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/healthz":
            self._respond(200, b"ok")
            return
        if self.path != "/presence":
            self.close_connection = True
            self._respond(404, b"not found")
            return
        if not self._srv.read_token:
            self.close_connection = True
            self._respond(503, b"unconfigured")
            return
        if not _check_bearer(self.headers.get("Authorization"), self._srv.read_token):
            self.close_connection = True
            self._respond(401, b"unauthorized")
            return

        payload = json.dumps(
            self._srv.store.get_presence(), separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
        self._respond(200, payload, content_type="application/json")

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/healthz":
            self.close_connection = True
            self._respond(405, b"method not allowed", extra_headers={"Allow": "GET"})
            return
        if self.path != "/presence":
            self.close_connection = True
            self._respond(404, b"not found")
            return
        if not self._srv.ingest_token:
            self.close_connection = True
            self._respond(503, b"unconfigured")
            return
        if not _check_bearer(self.headers.get("Authorization"), self._srv.ingest_token):
            self.close_connection = True
            self._respond(401, b"unauthorized")
            return

        if self.headers.get("Transfer-Encoding") is not None:
            self.close_connection = True
            self._respond(400, b"transfer-encoding not supported")
            return

        cl_values = self.headers.get_all("Content-Length") or []
        if len(cl_values) != 1:
            self.close_connection = True
            self._respond(400, b"invalid content-length")
            return
        raw_len = cl_values[0].strip()
        if not raw_len.isascii() or not raw_len.isdigit():
            self.close_connection = True
            self._respond(400, b"invalid content-length")
            return
        length = int(raw_len)
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            self._respond(413, b"payload too large")
            return

        if not self._srv.limiter.allow():
            self.close_connection = True
            self._respond(429, b"rate limit exceeded")
            return

        raw_body = self.rfile.read(length) if length > 0 else b""
        if len(raw_body) != length:
            self.close_connection = True
            self._respond(400, b"incomplete body")
            return

        try:
            present, source = validate_payload(raw_body)
            self._srv.store.record_heartbeat(present, source)
        except ValueError:
            self._respond(400, b"invalid payload")
            return

        self._respond(204, b"")

    def _handle_unsupported_method(self) -> None:
        self.close_connection = True
        if self.path == "/healthz":
            self._respond(405, b"method not allowed", extra_headers={"Allow": "GET"})
        elif self.path == "/presence":
            self._respond(405, b"method not allowed", extra_headers={"Allow": "GET, POST"})
        else:
            self._respond(404, b"not found")

    do_PUT = _handle_unsupported_method  # noqa: N815
    do_DELETE = _handle_unsupported_method  # noqa: N815
    do_PATCH = _handle_unsupported_method  # noqa: N815
    do_OPTIONS = _handle_unsupported_method  # noqa: N815
    do_HEAD = _handle_unsupported_method  # noqa: N815


def create_server(
    host: str,
    port: int,
    store: PresenceStore,
    ingest_token: str,
    read_token: str,
    clock: Callable[[], float] = time.time,
    log_stream: TextIO | None = None,
) -> ThreadingHTTPServer:
    limiter = SlidingWindowLimiter(
        limit=RATE_LIMIT_MAX,
        window=RATE_LIMIT_WINDOW,
        clock=clock,
    )
    return _NigredoHTTPServer(
        (host, port),
        _PresenceHandler,
        store=store,
        limiter=limiter,
        ingest_token=ingest_token,
        read_token=read_token,
        log_stream=log_stream,
    )


def main() -> int:
    host = os.environ.get("NIGREDO_HOST", "0.0.0.0")
    port = int(os.environ.get("NIGREDO_PORT", "8090"))
    state_path = Path(os.environ.get("NIGREDO_STATE_PATH", "/data/presence.json"))
    ingest_token = os.environ.get("NIGREDO_INGEST_TOKEN", "")
    read_token = os.environ.get("NIGREDO_READ_TOKEN", "")

    store = PresenceStore(state_path=state_path)
    httpd = create_server(
        host=host,
        port=port,
        store=store,
        ingest_token=ingest_token,
        read_token=read_token,
    )

    def _stop(_signum: int, _frame: object) -> None:
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    print(f"nigredo: listening on {host}:{port}", file=sys.stderr, flush=True)
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
