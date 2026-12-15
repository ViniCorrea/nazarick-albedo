from __future__ import annotations

import contextlib
import http.client
import importlib.util
import io
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

NIGREDO_DIR = Path(__file__).resolve().parent.parent


def load_server_module():
    path = NIGREDO_DIR / "server.py"
    if not path.exists():
        raise ModuleNotFoundError(f"No module named 'nigredo.server' ({path} missing)")
    spec = importlib.util.spec_from_file_location("nigredo_server", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["nigredo_server"] = mod
    spec.loader.exec_module(mod)
    return mod


server_mod = load_server_module()

INGEST_TOKEN = "ingest-" + ("i" * 32)
READ_TOKEN = "read-" + ("r" * 32)


class FakeClock:
    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class RunningServer:
    def __init__(
        self,
        state_path: Path,
        clock: FakeClock,
        ingest_token: str = INGEST_TOKEN,
        read_token: str = READ_TOKEN,
        log_stream: io.StringIO | None = None,
    ) -> None:
        self.store = server_mod.PresenceStore(state_path, clock=clock)
        self.log_stream = log_stream if log_stream is not None else io.StringIO()
        self.httpd = server_mod.create_server(
            "127.0.0.1",
            0,
            store=self.store,
            ingest_token=ingest_token,
            read_token=read_token,
            clock=clock,
            log_stream=self.log_stream,
        )
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )

    def __enter__(self) -> RunningServer:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3.0)

    def request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3.0)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, hdrs, data
        finally:
            conn.close()

    def raw_status(self, raw_request: bytes) -> int:
        with socket.create_connection(("127.0.0.1", self.port), timeout=3.0) as sock:
            sock.sendall(raw_request)
            response = b""
            while b"\r\n" not in response:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                response += chunk
        status_line = response.split(b"\r\n", 1)[0].decode("latin-1")
        return int(status_line.split()[1])


class NigredoServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_path = Path(self.tmp.name) / "presence.json"
        self.clock = FakeClock(1_000.0)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_healthz_ok_without_tokens(self) -> None:
        with RunningServer(self.state_path, self.clock, ingest_token="", read_token="") as srv:
            status, headers, body = srv.request("GET", "/healthz")
            self.assertEqual(status, 200)
            self.assertTrue(headers["content-type"].startswith("text/plain"))
            self.assertEqual(body, b"ok")

            status_post, _, _ = srv.request("POST", "/healthz", body=b"")
            self.assertEqual(status_post, 405)

            status_404, _, _ = srv.request("GET", "/unknown")
            self.assertEqual(status_404, 404)

    def test_unconfigured_tokens_return_503(self) -> None:
        with RunningServer(self.state_path, self.clock, ingest_token="  ", read_token="") as srv:
            status_post, _, _ = srv.request(
                "POST",
                "/presence",
                body=b'{"present":["a"]}',
                headers={"Authorization": f"Bearer {INGEST_TOKEN}"},
            )
            self.assertEqual(status_post, 503)

            status_get, _, _ = srv.request(
                "GET",
                "/presence",
                headers={"Authorization": f"Bearer {READ_TOKEN}"},
            )
            self.assertEqual(status_get, 503)

    def test_token_separation_and_invalid_auth_401(self) -> None:
        with RunningServer(self.state_path, self.clock) as srv:
            for hdrs in (
                {},
                {"Authorization": "Bearer wrong-token"},
                {"Authorization": "Basic dXNlcjpwYXNz"},
                {"Authorization": "Bearer "},
                {"Authorization": "Bearer caf\xe9"},
                {"Authorization": f"Bearer {READ_TOKEN}"},
            ):
                with self.subTest(endpoint="POST", headers=hdrs):
                    status, _, _ = srv.request(
                        "POST", "/presence", body=b'{"present":["a"]}', headers=hdrs
                    )
                    self.assertEqual(status, 401)

            raw_non_utf8 = (
                b"POST /presence HTTP/1.1\r\n"
                b"Host: localhost\r\n"
                b"Authorization: Bearer \xff\xfe\r\n"
                b"Content-Length: 17\r\n\r\n"
                b'{"present":["a"]}'
            )
            self.assertEqual(srv.raw_status(raw_non_utf8), 401)

            for hdrs in (
                {},
                {"Authorization": "Bearer wrong-token"},
                {"Authorization": "Bearer caf\xe9"},
                {"Authorization": f"Bearer {INGEST_TOKEN}"},
            ):
                with self.subTest(endpoint="GET", headers=hdrs):
                    status, _, _ = srv.request("GET", "/presence", headers=hdrs)
                    self.assertEqual(status, 401)

            status_query, _, _ = srv.request(
                "POST",
                "/presence?extra=1",
                body=b'{"present":["a"]}',
                headers={"Authorization": f"Bearer {INGEST_TOKEN}"},
            )
            self.assertEqual(status_query, 404)

            status_put, _, _ = srv.request(
                "PUT",
                "/presence",
                body=b'{"present":["a"]}',
                headers={"Authorization": f"Bearer {INGEST_TOKEN}"},
            )
            self.assertEqual(status_put, 405)

    def test_body_limit_413_and_keepalive_recovery(self) -> None:
        auth = {"Authorization": f"Bearer {INGEST_TOKEN}"}
        with RunningServer(self.state_path, self.clock) as srv:
            base = b'{"present":["a"]}'
            exact_256 = base + (b" " * (256 - len(base)))
            self.assertEqual(len(exact_256), 256)
            status_256, _, _ = srv.request("POST", "/presence", body=exact_256, headers=auth)
            self.assertEqual(status_256, 204)

            over_257 = base + (b" " * (257 - len(base)))
            self.assertEqual(len(over_257), 257)
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=3.0)
            try:
                conn.request("POST", "/presence", body=over_257, headers=auth)
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 413)
            finally:
                conn.close()

            status_after, _, _ = srv.request("POST", "/presence", body=base, headers=auth)
            self.assertEqual(status_after, 204)

    def test_strict_schema_validation_400(self) -> None:
        auth = {"Authorization": f"Bearer {INGEST_TOKEN}"}
        bad_bodies = [
            b"",
            b"\xff",
            b"{",
            b'["a"]',
            b'{"source":"wifi"}',
            b'{"present":"ab"}',
            b'{"present":["a","a"]}',
            b'{"present":["c"]}',
            b'{"present":["a","b","a"]}',
            b'{"present":[1]}',
            b'{"present":[true]}',
            b'{"present":{"a":1}}',
            b'{"present":["a"],"source":"gps"}',
            b'{"present":["a"],"source":null}',
            b'{"present":["a"],"source":1}',
            b'{"present":["a"],"extra":1}',
        ]
        with RunningServer(self.state_path, self.clock) as srv:
            for payload in bad_bodies:
                self.clock.now += 10.0
                with self.subTest(payload=payload):
                    status, _, _ = srv.request("POST", "/presence", body=payload, headers=auth)
                    self.assertEqual(status, 400)

            # Missing Content-Length, negative Content-Length, non-integer Content-Length, chunked.
            raw_cases = [
                (
                    f"POST /presence HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {INGEST_TOKEN}\r\n\r\n".encode()
                ),
                (
                    f"POST /presence HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {INGEST_TOKEN}\r\nContent-Length: -1\r\n\r\n".encode()
                ),
                (
                    f"POST /presence HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {INGEST_TOKEN}\r\nContent-Length: abc\r\n\r\n".encode()
                ),
                (
                    f"POST /presence HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {INGEST_TOKEN}\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n".encode()
                ),
            ]
            for raw in raw_cases:
                with self.subTest(raw=raw):
                    self.assertEqual(srv.raw_status(raw), 400)

        # Fresh server with clean rate-limit window for valid payloads.
        with RunningServer(self.state_path, self.clock) as srv:
            for valid in (
                b'{"present":[]}',
                b'{"present":["a"]}',
                b'{"present":["b","a"],"source":"wifi"}',
            ):
                with self.subTest(valid=valid):
                    status, _, _ = srv.request("POST", "/presence", body=valid, headers=auth)
                    self.assertEqual(status, 204)

    def test_rate_limit_429_authenticated_only(self) -> None:
        auth = {"Authorization": f"Bearer {INGEST_TOKEN}"}
        with RunningServer(self.state_path, self.clock) as srv:
            self.clock.now = 0.0
            for _ in range(20):
                status, _, _ = srv.request("POST", "/presence", body=b'{"present":[]}')
                self.assertEqual(status, 401)

            for i in range(12):
                self.clock.now = float(i)
                status, _, _ = srv.request(
                    "POST", "/presence", body=b'{"present":[]}', headers=auth
                )
                self.assertEqual(status, 204)

            self.clock.now = 59.9
            status_13th, _, _ = srv.request(
                "POST", "/presence", body=b'{"present":[]}', headers=auth
            )
            self.assertEqual(status_13th, 429)

            self.clock.now = 60.1
            status_after_window, _, _ = srv.request(
                "POST", "/presence", body=b'{"present":[]}', headers=auth
            )
            self.assertEqual(status_after_window, 204)

    def test_warmup_debounce_immediate_home_and_staleness(self) -> None:
        ingest_hdr = {"Authorization": f"Bearer {INGEST_TOKEN}"}
        read_hdr = {"Authorization": f"Bearer {READ_TOKEN}"}

        with RunningServer(self.state_path, self.clock) as srv:
            def get_members() -> dict[str, object]:
                status, hdrs, raw = srv.request("GET", "/presence", headers=read_hdr)
                self.assertEqual(status, 200)
                self.assertTrue(hdrs["content-type"].startswith("application/json"))
                return json.loads(raw.decode("utf-8"))

            def post_present(members: list[str]) -> None:
                body = json.dumps({"present": members}).encode("utf-8")
                status, _, _ = srv.request("POST", "/presence", body=body, headers=ingest_hdr)
                self.assertEqual(status, 204)

            # Before any heartbeat: both unknown.
            self.assertEqual(
                get_members(),
                {"members": {"a": "unknown", "b": "unknown"}, "source": "wifi"},
            )

            # First sighting of "a" at t=1000: "a" immediate home, "b" in 10m post-boot warm-up.
            self.clock.now = 1_000.0
            post_present(["a"])
            self.assertEqual(
                get_members(),
                {"members": {"a": "home", "b": "unknown"}, "source": "wifi"},
            )

            # Keep heartbeats alive every 60s with empty present up to t=1599 (<600s warm-up).
            for t in (1_060.0, 1_120.0, 1_180.0, 1_240.0, 1_300.0, 1_360.0, 1_420.0, 1_480.0, 1_540.0, 1_599.0):
                self.clock.now = t
                post_present([])
            self.assertEqual(
                get_members(),
                {"members": {"a": "home", "b": "unknown"}, "source": "wifi"},
            )

            # At t=1600: elapsed == 600 -> "a" still home (<= 600s debounce), "b" exits warm-up -> away.
            self.clock.now = 1_600.0
            post_present([])
            self.assertEqual(
                get_members(),
                {"members": {"a": "home", "b": "away"}, "source": "wifi"},
            )

            # At t=1601: "a" unseen for 601s (> 600s debounce) -> away.
            self.clock.now = 1_601.0
            post_present([])
            self.assertEqual(
                get_members(),
                {"members": {"a": "away", "b": "away"}, "source": "wifi"},
            )

            # Sighting of "b" at t=1610 -> immediate home for "b", "a" stays away.
            self.clock.now = 1_610.0
            post_present(["b"])
            self.assertEqual(
                get_members(),
                {"members": {"a": "away", "b": "home"}, "source": "wifi"},
            )

            # At t=1910 (exact 300s boundary): still fresh.
            self.clock.now = 1_910.0
            self.assertEqual(
                get_members(),
                {"members": {"a": "away", "b": "home"}, "source": "wifi"},
            )

            # At t=1911 (301s > 300s staleness): both unknown.
            self.clock.now = 1_911.0
            self.assertEqual(
                get_members(),
                {"members": {"a": "unknown", "b": "unknown"}, "source": "wifi"},
            )

            # Router comes back after outage at t=2500 (>300s gap resets session_started_at = 2500).
            # Sleeping phones haven't reassociated yet (present=[]); neither is within 600s of prior
            # sightings, so post-boot warm-up grace holds both in "unknown" until t=3100.
            self.clock.now = 2_500.0
            post_present([])
            self.assertEqual(
                get_members(),
                {"members": {"a": "unknown", "b": "unknown"}, "source": "wifi"},
            )

            for t in (2_600.0, 2_800.0, 3_000.0, 3_100.0):
                self.clock.now = t
                post_present([])
            self.assertEqual(
                get_members(),
                {"members": {"a": "away", "b": "away"}, "source": "wifi"},
            )

    def test_atomic_persistence_across_restart_and_corrupt_file_recovery(self) -> None:
        self.clock.now = 1_000.0
        store1 = server_mod.PresenceStore(self.state_path, clock=self.clock)
        store1.record_heartbeat(["a"], "wifi")

        self.assertTrue(self.state_path.is_file())
        files_in_dir = [p.name for p in self.state_path.parent.iterdir()]
        self.assertEqual(files_in_dir, ["presence.json"])

        self.clock.now = 1_100.0
        store2 = server_mod.PresenceStore(self.state_path, clock=self.clock)
        self.assertEqual(
            store2.get_presence(),
            {"members": {"a": "home", "b": "unknown"}, "source": "wifi"},
        )

        # Corrupt state file degrades gracefully to empty "unknown" state without crashing.
        self.state_path.write_bytes(b"{corrupt-truncated-secret-marker")
        log_buf = io.StringIO()
        with contextlib.redirect_stderr(log_buf):
            store3 = server_mod.PresenceStore(self.state_path, clock=self.clock)
        self.assertEqual(
            store3.get_presence(),
            {"members": {"a": "unknown", "b": "unknown"}, "source": "wifi"},
        )
        self.assertNotIn("corrupt-truncated-secret-marker", log_buf.getvalue())

    def test_logs_never_contain_tokens_or_payload(self) -> None:
        log_buf = io.StringIO()
        secret_body_marker = "super-secret-body-marker"
        with RunningServer(self.state_path, self.clock, log_stream=log_buf) as srv:
            srv.request("GET", "/healthz")
            srv.request("GET", "/presence", headers={"Authorization": f"Bearer {INGEST_TOKEN}"})
            srv.request(
                "POST",
                "/presence",
                body=f'{{"present":["{secret_body_marker}"]}}'.encode("utf-8"),
                headers={"Authorization": f"Bearer {INGEST_TOKEN}"},
            )
            srv.request(
                "POST",
                "/presence",
                body=b"x" * 300,
                headers={"Authorization": f"Bearer {INGEST_TOKEN}"},
            )
            for i in range(13):
                self.clock.now = 1_000.0 + i
                srv.request(
                    "POST",
                    "/presence",
                    body=b'{"present":["a"]}',
                    headers={"Authorization": f"Bearer {INGEST_TOKEN}"},
                )
            srv.request("GET", "/presence", headers={"Authorization": f"Bearer {READ_TOKEN}"})

        with RunningServer(
            self.state_path, self.clock, ingest_token="", read_token="", log_stream=log_buf
        ) as unconfigured_srv:
            unconfigured_srv.request(
                "POST",
                "/presence",
                body=b'{"present":["a"]}',
                headers={"Authorization": f"Bearer {INGEST_TOKEN}"},
            )

        logs = log_buf.getvalue()
        self.assertNotIn(INGEST_TOKEN, logs)
        self.assertNotIn(READ_TOKEN, logs)
        self.assertNotIn(secret_body_marker, logs)

    def test_malformed_request_line_returns_error_without_traceback_or_ip(self) -> None:
        log_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf), RunningServer(
            self.state_path, self.clock, log_stream=log_buf
        ) as srv:
            self.assertEqual(srv.raw_status(b"BADREQUEST\r\n"), 400)
            self.assertEqual(
                srv.raw_status(b"GET /presence HTTP/2.0\r\nHost: localhost\r\n\r\n"),
                505,
            )

        combined = log_buf.getvalue() + stderr_buf.getvalue()
        self.assertNotIn("Traceback", combined)
        self.assertNotIn("AttributeError", combined)
        self.assertNotIn("127.0.0.1", combined)

    def test_non_ascii_and_duplicate_content_length_return_400(self) -> None:
        log_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf), RunningServer(
            self.state_path, self.clock, log_stream=log_buf
        ) as srv:
            non_ascii_len = (
                b"POST /presence HTTP/1.1\r\n"
                b"Host: localhost\r\n"
                + f"Authorization: Bearer {INGEST_TOKEN}\r\n".encode("ascii")
                + b"Content-Length: \xb2\r\n\r\n"
            )
            self.assertEqual(srv.raw_status(non_ascii_len), 400)

            duplicate_len = (
                f"POST /presence HTTP/1.1\r\n"
                f"Host: localhost\r\n"
                f"Authorization: Bearer {INGEST_TOKEN}\r\n"
                f"Content-Length: 17\r\n"
                f"Content-Length: 17\r\n\r\n"
                f'{{"present":["a"]}}'
            ).encode("ascii")
            self.assertEqual(srv.raw_status(duplicate_len), 400)

        combined = log_buf.getvalue() + stderr_buf.getvalue()
        self.assertNotIn("Traceback", combined)
        self.assertNotIn("ValueError", combined)
        self.assertNotIn("127.0.0.1", combined)

    def test_unsupported_method_with_control_chars_is_sanitized_in_logs(self) -> None:
        log_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf), RunningServer(
            self.state_path, self.clock, log_stream=log_buf
        ) as srv:
            raw_req = b"BAD\x1b[31mMETHOD /presence HTTP/1.1\r\nHost: localhost\r\n\r\n"
            self.assertEqual(srv.raw_status(raw_req), 501)

        logs = log_buf.getvalue()
        self.assertIn("nigredo: <other> /presence -> 501", logs)
        self.assertNotIn("\x1b", logs)
        self.assertNotIn("BAD", logs)
        self.assertEqual(stderr_buf.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
