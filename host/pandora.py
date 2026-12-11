#!/usr/bin/env python3
"""Pandora: the encrypted backup of this host's settings (ADR 0006).

Named after Pandora's Actor, keeper of the treasury. Packs a fixed list of files into a tar,
encrypts it with `age` to a post-quantum public key and writes it to stdout (`pack`) or uploads it
with rclone (`upload`). `status` says when an upload last worked; `checksums` lets a restore test
compare; `restore` puts an unpacked archive back on a rebuilt host. Nothing unencrypted is written to disk, and no file content is ever logged.

Runs as root, from a root-owned copy that Ansible installs, never from the self-updating clone.
"""

from __future__ import annotations

import grp
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple, Optional

PROJECT_FILES = (
    "albedo/.env",
    "sebas/.env",
    "treasury/deploy/.env",
    "treasury/deploy/backup.env",
    "treasury/deploy/secrets/treasury_secret_key",
)
ETC_FILES = ("message.env", "pandora.env")
NOTES = ("USER.md", "MEMORY.md")
PC_FILES = ("main.bicepparam", "inventory.ini")
FILE_LIMIT = 1024 * 1024
NOTE_LIMIT = 64 * 1024
STAMP = "%Y%m%dT%H%M%SZ"


class PandoraError(Exception):
    pass


class Entry(NamedTuple):
    name: str  # inside the archive
    path: str  # where it came from, for the restore
    uid: Optional[int]
    gid: Optional[int]
    mode: Optional[str]
    data: bytes


def setting(key: str, default: str = "") -> str:
    return os.environ.get(key) or default


def read_file(name: str, path: Path, limit: int, dir_fd: Optional[int] = None) -> Entry:
    """Read a regular file without following a symlink or waiting on a pipe."""
    target = path.name if dir_fd is not None else path
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise PandoraError(f"{path}: cannot open ({exc.strerror})") from None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise PandoraError(f"{path}: not a regular file")
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise PandoraError(f"{path}: larger than {limit} bytes")
    return Entry(name, str(path), info.st_uid, info.st_gid, f"{stat.S_IMODE(info.st_mode):04o}", data)


def host_entries() -> list[Entry]:
    root = Path(setting("NAZARICK_ROOT", "/srv/nazarick"))
    etc = Path(setting("NAZARICK_ETC", "/etc/nazarick"))
    wanted = [(f"files/{f}", root / f) for f in PROJECT_FILES]
    wanted += [(f"files/etc/{f}", etc / f) for f in ETC_FILES]

    entries = []
    for name, path in wanted:
        try:
            entry = read_file(name, path, FILE_LIMIT)
        except FileNotFoundError:
            raise PandoraError(f"{path}: missing") from None
        if not entry.data:
            raise PandoraError(f"{path}: empty")
        entries.append(entry)

    # Sebas writes this folder: only the two known names, opened relative to the real folder.
    memories = Path(setting("SEBAS_MEMORIES", "/var/lib/docker/volumes/sebas_memories/_data"))
    try:
        folder = os.open(memories, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise PandoraError(f"{memories}: cannot open the memories folder ({exc.strerror})") from None
    try:
        for note in NOTES:
            try:
                entries.append(read_file(f"files/sebas-memories/{note}", memories / note,
                                         NOTE_LIMIT, dir_fd=folder))
            except FileNotFoundError:
                pass  # nothing saved yet
    finally:
        os.close(folder)
    return entries


def pc_entries(stream: bytes) -> list[Entry]:
    """The two gitignored files only the owner's PC has, sent as a tar."""
    try:
        with tarfile.open(fileobj=io.BytesIO(stream), mode="r:") as tar:
            members = tar.getmembers()
            if sorted(m.name for m in members) != sorted(PC_FILES) \
                    or not all(m.isfile() and m.size <= FILE_LIMIT for m in members):
                raise PandoraError(f"expected exactly {' and '.join(PC_FILES)} on stdin")
            return [Entry(f"files/pc/{m.name}", m.name, None, None, None, tar.extractfile(m).read())
                    for m in members]
    except tarfile.TarError:
        raise PandoraError("stdin is not a tar archive") from None


def encrypt(entries: list[Entry]) -> bytes:
    recipient = setting("PANDORA_RECIPIENT")
    if not recipient.startswith("age1pq1"):
        raise PandoraError("PANDORA_RECIPIENT must be a post-quantum age public key (age1pq1...)")
    manifest = [{"name": e.name, "path": e.path, "uid": e.uid, "gid": e.gid, "mode": e.mode,
                 "sha256": hashlib.sha256(e.data).hexdigest()} for e in entries]
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, data in [("manifest.json", json.dumps(manifest, indent=1).encode()),
                           *((e.name, e.data) for e in entries)]:
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o600
            tar.addfile(info, io.BytesIO(data))
    result = subprocess.run(["age", "-r", recipient], input=buffer.getvalue(), capture_output=True)
    if result.returncode != 0:
        raise PandoraError(f"age failed (exit {result.returncode})")
    return result.stdout


def state_file() -> Path:
    return Path(setting("PANDORA_STATE", "/var/lib/pandora")) / "last_success"


def upload() -> None:
    remote = setting("PANDORA_REMOTE")
    if not remote:
        raise PandoraError("PANDORA_REMOTE is not set")
    stamp = datetime.now(timezone.utc).strftime(STAMP)
    data = encrypt(host_entries())
    # rclone's output is dropped: it can name the endpoint or the key id. Run it by hand to debug.
    # --s3-no-head: R2 answers the check rclone 1.60 makes after an upload with 501, so the file
    # arrives but rclone reports a failure.
    result = subprocess.run(["rclone", "rcat", "--s3-no-head", f"{remote}/pandora-{stamp}.tar.age"],
                            input=data, capture_output=True)
    if result.returncode != 0:
        raise PandoraError(f"upload failed (rclone exit {result.returncode})")
    state = state_file()
    state.parent.mkdir(parents=True, exist_ok=True)
    partial = state.with_suffix(".partial")
    partial.write_text(stamp + "\n")
    os.replace(partial, state)
    print(f"pandora: uploaded pandora-{stamp}.tar.age", file=sys.stderr)


def status() -> None:
    try:
        stamp = state_file().read_text().strip()
        when = datetime.strptime(stamp, STAMP).replace(tzinfo=timezone.utc)
    except (FileNotFoundError, ValueError):
        print("last successful upload: never")
        return
    hours = int((datetime.now(timezone.utc) - when).total_seconds() // 3600)
    print(f"last successful upload: {stamp} ({hours} hours ago)")


def owner_of(name: str, directory: Path) -> tuple[int, int]:
    """Owner on a rebuilt host, by rule: user and group ids differ between machines."""
    if name.endswith("/treasury_secret_key"):
        return 10001, 10001  # the treasury container's user
    if name == "files/etc/message.env":
        return 0, grp.getgrnam("entoma").gr_gid
    if name == "files/etc/pandora.env":
        return 0, 0
    info = directory.stat()  # clone files belong to the admin user, notes to Sebas's user
    return info.st_uid, info.st_gid


def restore(folder: Path) -> None:
    """Put the files of an unpacked archive back. Never overwrites a file that differs."""
    root = Path(setting("NAZARICK_ROOT", "/srv/nazarick"))
    etc = Path(setting("NAZARICK_ETC", "/etc/nazarick"))
    memories = Path(setting("SEBAS_MEMORIES", "/var/lib/docker/volumes/sebas_memories/_data"))
    # Targets come from this fixed list, never from the paths written in the manifest.
    targets = {f"files/{f}": (root / f, root / f.split("/")[0]) for f in PROJECT_FILES}
    targets.update({f"files/etc/{f}": (etc / f, etc) for f in ETC_FILES})
    targets.update({f"files/sebas-memories/{n}": (memories / n, memories) for n in NOTES})

    plan, same = [], []
    for entry in json.loads((folder / "manifest.json").read_text()):
        name = entry["name"]
        if name not in targets:
            continue  # the PC files: copy those back on the PC
        target, base = targets[name]
        if not base.is_dir():
            raise PandoraError(f"{base}: missing; create the clones and start the stacks first")
        data = (folder / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise PandoraError(f"{name}: damaged in the archive")
        if os.path.lexists(target):
            if target.is_symlink() or target.read_bytes() != data:
                raise PandoraError(f"{target}: exists and differs; move it away first")
            same.append((name, target, base, int(entry["mode"], 8)))
            continue
        plan.append((name, target, base, data, int(entry["mode"], 8)))

    # Same content already there (copied by hand, say): still give it the right owner and mode.
    for name, target, base, mode in same:
        if os.geteuid() == 0:
            os.chown(target, *owner_of(name, base), follow_symlinks=False)
        os.chmod(target, mode)

    for name, target, base, data, mode in plan:
        uid, gid = owner_of(name, base) if os.geteuid() == 0 else (-1, -1)
        if not target.parent.is_dir():
            target.parent.mkdir(mode=0o700)
            if uid != -1:
                os.chown(target.parent, base.stat().st_uid, base.stat().st_gid)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            os.fchown(handle.fileno(), uid, gid)
            os.fchmod(handle.fileno(), mode)
        print(f"pandora: restored {target}", file=sys.stderr)


def main(argv: list[str]) -> int:
    try:
        if argv in (["pack"], ["pack", "--extra-stdin"]):
            extra = pc_entries(sys.stdin.buffer.read(4 * FILE_LIMIT)) if len(argv) == 2 else []
            sys.stdout.buffer.write(encrypt(host_entries() + extra))
        elif argv == ["upload"]:
            upload()
        elif len(argv) == 2 and argv[0] == "restore":
            restore(Path(argv[1]))
        elif argv == ["status"]:
            status()
        elif argv == ["checksums"]:
            for entry in host_entries():
                print(f"{hashlib.sha256(entry.data).hexdigest()}  {entry.name}")
        else:
            print("usage: pandora.py pack [--extra-stdin] | upload | status | checksums | restore <folder>", file=sys.stderr)
            return 2
    except (PandoraError, OSError) as exc:
        print(f"pandora: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
