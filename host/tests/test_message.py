import importlib.util
import os
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HOST = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("message", HOST / "message.py")
message = importlib.util.module_from_spec(spec)
spec.loader.exec_module(message)

TREASURY_TOKEN = "t" * 32
ALBEDO_TOKEN = "a" * 40


class TokensFromEnvTests(unittest.TestCase):
    def test_maps_variables_to_projects(self):
        tokens = message.tokens_from_env({
            "MESSAGE_TOKEN_TREASURY": TREASURY_TOKEN, "MESSAGE_TOKEN_SOME_APP": f" {ALBEDO_TOKEN}\n",
            "PATH": "/usr/bin"})
        self.assertEqual(tokens, {"treasury": TREASURY_TOKEN.encode(), "some-app": ALBEDO_TOKEN.encode()})

    def test_rejects_short_tokens_and_bad_names(self):
        for env in ({"MESSAGE_TOKEN_TREASURY": "short"}, {"MESSAGE_TOKEN_": TREASURY_TOKEN},
                    {"MESSAGE_TOKEN_1X": TREASURY_TOKEN}):
            with self.subTest(env=env), self.assertRaises(ValueError):
                message.tokens_from_env(env)


class MessageServerTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.should_fail = False

        def trigger(project):
            self.calls.append(project)
            if self.should_fail:
                raise RuntimeError("systemctl failed")

        tokens = {"treasury": TREASURY_TOKEN.encode(), "albedo": ALBEDO_TOKEN.encode()}
        self.server = message.make_server("127.0.0.1", 0, tokens, trigger)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, token=None):
        headers = {"X-Deploy-Token": token} if token is not None else {}
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method, headers=headers,
                                     data=b"" if method == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status
        except urllib.error.HTTPError as err:
            return err.code

    def test_valid_post_starts_that_projects_gate(self):
        self.assertEqual(self.request("POST", "/_message/treasury", TREASURY_TOKEN), 202)
        self.assertEqual(self.request("POST", "/_message/albedo", ALBEDO_TOKEN), 202)
        self.assertEqual(self.calls, ["treasury", "albedo"])

    def test_another_projects_token_is_refused(self):
        self.assertEqual(self.request("POST", "/_message/treasury", ALBEDO_TOKEN), 401)
        self.assertEqual(self.request("POST", "/_message/treasury", ""), 401)
        self.assertEqual(self.request("POST", "/_message/treasury"), 401)
        self.assertEqual(self.calls, [])

    def test_unknown_projects_and_paths_are_404(self):
        for path in ("/_message/sebas", "/_message/", "/_message/treasury/x", "/_deploy", "/",
                     "/_message/../treasury"):
            with self.subTest(path=path):
                self.assertEqual(self.request("POST", path, TREASURY_TOKEN), 404)
        self.assertEqual(self.calls, [])

    def test_other_methods_are_405(self):
        for method in ("GET", "PUT", "DELETE", "PATCH"):
            with self.subTest(method=method):
                self.assertEqual(self.request(method, "/_message/treasury", TREASURY_TOKEN), 405)
        self.assertEqual(self.calls, [])

    def test_trigger_failure_returns_500(self):
        self.should_fail = True
        self.assertEqual(self.request("POST", "/_message/treasury", TREASURY_TOKEN), 500)

    def test_start_gate_runs_the_narrow_sudo_command(self):
        recorded = []
        original = message.subprocess.run
        message.subprocess.run = lambda cmd, check: recorded.append(cmd)
        try:
            message.start_gate("treasury")
        finally:
            message.subprocess.run = original
        self.assertEqual(recorded, [["sudo", "-n", "/usr/bin/systemctl", "start", "--no-block",
                                     "gate@treasury.service"]])


class MainTests(unittest.TestCase):
    def run_main(self, env):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("MESSAGE_")}
        return subprocess.run([sys.executable, str(HOST / "message.py")], env={**clean, **env},
                              capture_output=True, text=True, timeout=5)

    def test_refuses_to_start_without_tokens(self):
        self.assertNotEqual(self.run_main({}).returncode, 0)

    def test_refuses_to_start_with_a_weak_token(self):
        self.assertNotEqual(self.run_main({"MESSAGE_TOKEN_TREASURY": "short"}).returncode, 0)


if __name__ == "__main__":
    unittest.main()
