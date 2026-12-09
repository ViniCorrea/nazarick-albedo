#!/usr/bin/env python3
"""Gate: deploy one Nazarick project on this host (ADR 0003).

Named after the teleportation spell. `gate.py <project>` fast-forwards the project's clone at
$NAZARICK_ROOT/<project> (default /srv/nazarick) and brings its compose stack up to date, as
the project's own `.nazarick/gate.env` contract describes:

    COMPOSE_DIR=deploy              # compose directory, relative to the repository root
    PULL_SERVICES=server backup     # services whose images are pulled from a registry
    BUILD_SERVICES=                 # services built on the host
    BRANCH=main                     # the branch the clone must be on

Run by gate@<project>.service (webhook via message.py, or the 15-minute gate@<project>.timer).
Python rather than shell on purpose: albedo deploys itself with this file, and the
interpreter reads the whole script before running it, so an update cannot change it mid-run.
Logs carry project and service names only; nothing here reads or prints secrets.
"""

from __future__ import annotations

import fcntl
import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

PROJECT_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")
CONTRACT = Path(".nazarick") / "gate.env"
KEYS = {"COMPOSE_DIR", "PULL_SERVICES", "BUILD_SERVICES", "BRANCH"}

EXIT_FAILED = 1
EXIT_CONFIG = 2
EXIT_LOCKED = 75  # EX_TEMPFAIL: another gate run holds this project's lock


class GateError(Exception):
    """A configuration or contract problem: nothing was changed."""


class CommandFailed(Exception):
    def __init__(self, cmd: Sequence[str], code: int):
        super().__init__(f"{' '.join(cmd)} exited with {code}")
        self.code = code


@dataclass(frozen=True)
class Contract:
    compose_dir: str = "."
    pull: tuple[str, ...] = field(default_factory=tuple)
    build: tuple[str, ...] = field(default_factory=tuple)
    branch: str = "main"


def parse_contract(text: str) -> Contract:
    values: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.split("#", 1)[0].strip()
        if not sep or key not in KEYS:
            raise GateError(f"{CONTRACT} line {number}: expected one of {sorted(KEYS)} as KEY=VALUE")
        if key in values:
            raise GateError(f"{CONTRACT} line {number}: {key} is set twice")
        if any(c in value for c in "\"'`$\\;&|<>"):
            raise GateError(f"{CONTRACT} line {number}: quotes and shell characters are not allowed")
        values[key] = value

    compose_dir = values.get("COMPOSE_DIR", ".") or "."
    parts = Path(compose_dir).parts
    if Path(compose_dir).is_absolute() or ".." in parts:
        raise GateError("COMPOSE_DIR must be a relative path inside the repository")

    def services(key: str) -> tuple[str, ...]:
        names = tuple(values.get(key, "").split())
        for name in names:
            if not SERVICE_RE.match(name):
                raise GateError(f"{key}: invalid service name {name!r}")
        return names

    branch = values.get("BRANCH", "main") or "main"
    if not BRANCH_RE.match(branch) or ".." in branch:
        raise GateError(f"BRANCH: invalid branch name {branch!r}")
    return Contract(compose_dir=compose_dir, pull=services("PULL_SERVICES"),
                    build=services("BUILD_SERVICES"), branch=branch)


def read_contract(repo: Path) -> Contract:
    path = repo / CONTRACT
    try:
        return parse_contract(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise GateError(f"{path} is missing: the project has not adopted gate yet") from None


Runner = Callable[..., str]


def run_command(cmd: Sequence[str], cwd: Optional[Path] = None) -> str:
    """Run cmd, streaming its output to the journal; return stdout only for `git symbolic-ref`."""
    capture = len(cmd) > 3 and cmd[0] == "git" and cmd[3] == "symbolic-ref"
    proc = subprocess.run(list(cmd), cwd=cwd, text=True, check=False,
                          stdout=subprocess.PIPE if capture else None)
    if proc.returncode != 0:
        raise CommandFailed(cmd, proc.returncode)
    return proc.stdout or ""


def check_env_file(compose_dir: Path) -> None:
    """Refuse to deploy when the stack's .env (secrets) is readable by other users."""
    env = compose_dir / ".env"
    try:
        mode = env.stat().st_mode
    except FileNotFoundError:
        return
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise GateError(f"{env} is accessible to other users; run: chmod 600 {env}")


def deploy(project: str, root: Path, run: Runner = run_command,
           log: Callable[[str], None] = print) -> None:
    if not PROJECT_RE.match(project):
        raise GateError(f"invalid project name {project!r}")
    repo = root / project
    if not (repo / ".git").exists():
        raise GateError(f"{repo} is not a git clone")

    lock_path = repo / ".git" / "nazarick-gate.lock"
    with open(lock_path, "w", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BlockingIOError(f"another gate run for {project} is in progress") from None

        branch = read_contract(repo).branch
        current = run(["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"]).strip()
        if current != branch:
            raise GateError(f"{repo} is on branch {current!r}, the contract says {branch!r}")

        log(f"gate: {project}: fetching origin/{branch}")
        run(["git", "-C", str(repo), "fetch", "--quiet", "origin", branch])
        run(["git", "-C", str(repo), "merge", "--ff-only", "--quiet", f"origin/{branch}"])

        # Re-read: the pull may have changed the contract itself.
        contract = read_contract(repo)
        compose_dir = (repo / contract.compose_dir).resolve()
        if repo.resolve() not in (compose_dir, *compose_dir.parents) or not compose_dir.is_dir():
            raise GateError(f"COMPOSE_DIR {contract.compose_dir!r} is not a directory inside {repo}")
        check_env_file(compose_dir)

        if contract.pull:
            log(f"gate: {project}: pulling {' '.join(contract.pull)}")
            run(["docker", "compose", "pull", "--quiet", *contract.pull], cwd=compose_dir)
        if contract.build:
            log(f"gate: {project}: building {' '.join(contract.build)}")
            run(["docker", "compose", "build", *contract.build], cwd=compose_dir)
        log(f"gate: {project}: up")
        run(["docker", "compose", "up", "-d", "--remove-orphans"], cwd=compose_dir)
        run(["docker", "image", "prune", "-f"])
        log(f"gate: {project}: done")


def main(argv: Sequence[str]) -> int:
    if len(argv) != 2 or argv[1] in ("-h", "--help"):
        print("usage: gate.py <project>", file=sys.stderr)
        return EXIT_CONFIG
    root = Path(os.environ.get("NAZARICK_ROOT", "/srv/nazarick"))
    try:
        deploy(argv[1], root)
    except GateError as exc:
        print(f"gate: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except BlockingIOError as exc:
        print(f"gate: {exc}", file=sys.stderr)
        return EXIT_LOCKED
    except CommandFailed as exc:
        print(f"gate: {argv[1]}: {exc}", file=sys.stderr)
        return EXIT_FAILED
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
