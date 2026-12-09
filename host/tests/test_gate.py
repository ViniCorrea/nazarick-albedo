import fcntl
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HOST / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look their module up here
    spec.loader.exec_module(mod)
    return mod


gate = load("gate")

CONTRACT = "COMPOSE_DIR=deploy\nPULL_SERVICES=server backup\nBUILD_SERVICES=\nBRANCH=main\n"


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"})


class ParseContractTests(unittest.TestCase):
    def test_full_contract(self):
        c = gate.parse_contract("# comment\n" + CONTRACT.replace("BUILD_SERVICES=", "BUILD_SERVICES=sebas  # local"))
        self.assertEqual(c, gate.Contract("deploy", ("server", "backup"), ("sebas",), "main"))

    def test_defaults(self):
        self.assertEqual(gate.parse_contract(""), gate.Contract())

    def test_rejects_unknown_key_duplicates_and_shell_characters(self):
        for text in ("COMMAND=rm -rf /\n", "BRANCH=main\nBRANCH=dev\n", "PULL_SERVICES=$(id)\n",
                     "COMPOSE_DIR='deploy'\n", "no equals sign\n"):
            with self.subTest(text=text), self.assertRaises(gate.GateError):
                gate.parse_contract(text)

    def test_rejects_paths_outside_the_repository(self):
        for path in ("/etc", "../other", "deploy/../../x"):
            with self.subTest(path=path), self.assertRaises(gate.GateError):
                gate.parse_contract(f"COMPOSE_DIR={path}\n")

    def test_rejects_bad_service_and_branch_names(self):
        for text in ("PULL_SERVICES=-rm\n", "BUILD_SERVICES=Sebas\n", "BRANCH=-x\n", "BRANCH=a..b\n"):
            with self.subTest(text=text), self.assertRaises(gate.GateError):
                gate.parse_contract(text)


class DeployTests(unittest.TestCase):
    """Real git (a bare origin and a clone under a temporary NAZARICK_ROOT); docker is recorded."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.origin = base / "origin.git"
        self.root = base / "srv"
        self.work = base / "work"
        git("init", "-q", "--bare", "-b", "main", str(self.origin), cwd=base)
        git("clone", "-q", str(self.origin), str(self.work), cwd=base)
        (self.work / ".nazarick").mkdir()
        (self.work / ".nazarick" / "gate.env").write_text(CONTRACT)
        (self.work / "deploy").mkdir()
        (self.work / "deploy" / "compose.yml").write_text("services: {}\n")
        git("add", ".", cwd=self.work)
        git("commit", "-qm", "init", cwd=self.work)
        git("push", "-q", "origin", "main", cwd=self.work)
        self.root.mkdir()
        git("clone", "-q", str(self.origin), str(self.root / "treasury"), cwd=base)
        self.repo = self.root / "treasury"
        self.docker = []
        self.logs = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_cmd(self, cmd, cwd=None):
        if cmd[0] == "docker":
            self.docker.append((tuple(cmd), cwd))
            return ""
        return gate.run_command(cmd, cwd)

    def deploy(self, project="treasury"):
        gate.deploy(project, self.root, run=self.run_cmd, log=self.logs.append)

    def push(self, path, content):
        (self.work / path).write_text(content)
        git("commit", "-qam", f"change {path}", cwd=self.work)
        git("push", "-q", "origin", "main", cwd=self.work)

    def test_fast_forwards_then_pulls_ups_and_prunes_in_the_compose_dir(self):
        self.push("deploy/compose.yml", "services: {x: {image: busybox}}\n")
        self.deploy()
        self.assertIn("busybox", (self.repo / "deploy" / "compose.yml").read_text())
        compose_dir = (self.repo / "deploy").resolve()
        self.assertEqual(self.docker, [
            (("docker", "compose", "pull", "--quiet", "server", "backup"), compose_dir),
            (("docker", "compose", "up", "-d", "--remove-orphans"), compose_dir),
            (("docker", "image", "prune", "-f"), None),
        ])

    def test_uses_the_contract_as_it_is_after_the_pull(self):
        self.push(".nazarick/gate.env", CONTRACT.replace("PULL_SERVICES=server backup", "PULL_SERVICES=")
                  .replace("BUILD_SERVICES=", "BUILD_SERVICES=sebas"))
        self.deploy()
        self.assertEqual(self.docker[0][0], ("docker", "compose", "build", "sebas"))

    def test_refuses_a_world_readable_env_file(self):
        env = self.repo / "deploy" / ".env"
        env.write_text("SECRET=x\n")
        env.chmod(0o644)
        with self.assertRaises(gate.GateError):
            self.deploy()
        self.assertEqual(self.docker, [])
        env.chmod(0o600)
        self.deploy()
        self.assertTrue(self.docker)

    def test_refuses_a_clone_on_another_branch(self):
        git("checkout", "-qb", "feature", cwd=self.repo)
        with self.assertRaises(gate.GateError):
            self.deploy()
        self.assertEqual(self.docker, [])

    def test_diverged_history_fails_without_touching_docker(self):
        (self.repo / "local.txt").write_text("local\n")
        git("add", ".", cwd=self.repo)
        git("commit", "-qm", "local", cwd=self.repo)
        self.push("deploy/compose.yml", "services: {y: {}}\n")
        with self.assertRaises(gate.CommandFailed):
            self.deploy()
        self.assertEqual(self.docker, [])

    def test_compose_failure_stops_before_prune(self):
        def failing(cmd, cwd=None):
            if cmd[:3] == ["docker", "compose", "up"]:
                raise gate.CommandFailed(cmd, 1)
            return self.run_cmd(cmd, cwd)
        with self.assertRaises(gate.CommandFailed):
            gate.deploy("treasury", self.root, run=failing, log=self.logs.append)
        self.assertNotIn(("docker", "image", "prune", "-f"), [c for c, _ in self.docker])

    def test_a_second_run_while_locked_is_refused(self):
        with open(self.repo / ".git" / "nazarick-gate.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.deploy()
        self.assertEqual(self.docker, [])

    def test_rejects_bad_project_names_and_missing_clones(self):
        for project in ("../etc", "Treasury", "", "albedo"):
            with self.subTest(project=project), self.assertRaises(gate.GateError):
                self.deploy(project)

    def test_missing_contract_is_a_config_error(self):
        git("rm", "-q", ".nazarick/gate.env", cwd=self.work)
        git("commit", "-qm", "drop contract", cwd=self.work)
        git("push", "-q", "origin", "main", cwd=self.work)
        (self.repo / ".nazarick" / "gate.env").unlink()
        with self.assertRaises(gate.GateError):
            self.deploy()

    def test_main_exit_codes(self):
        os.environ["NAZARICK_ROOT"] = str(self.root)
        try:
            self.assertEqual(gate.main(["gate.py"]), gate.EXIT_CONFIG)
            self.assertEqual(gate.main(["gate.py", "../x"]), gate.EXIT_CONFIG)
        finally:
            del os.environ["NAZARICK_ROOT"]


if __name__ == "__main__":
    unittest.main()
