import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

PANDORA = Path(__file__).resolve().parent.parent / "pandora.py"

REQUIRED = {
    "files/albedo/.env": "srv/albedo/.env",
    "files/sebas/.env": "srv/sebas/.env",
    "files/treasury/deploy/.env": "srv/treasury/deploy/.env",
    "files/treasury/deploy/backup.env": "srv/treasury/deploy/backup.env",
    "files/treasury/deploy/secrets/treasury_secret_key": "srv/treasury/deploy/secrets/treasury_secret_key",
    "files/etc/message.env": "etc/message.env",
    "files/etc/pandora.env": "etc/pandora.env",
}
NOTES = ("files/sebas-memories/USER.md", "files/sebas-memories/MEMORY.md")

# Stand-ins for age and rclone: "encryption" is a visible prefix, uploads land in a folder.
FAKE_AGE = '#!/bin/sh\n[ -z "$FAIL_AGE" ] || { echo partial; exit 1; }\necho ENC\nexec cat\n'
# Like R2 with rclone 1.60: without --s3-no-head the upload lands but rclone ends in an error (501).
FAKE_RCLONE = ('#!/bin/sh\n[ -z "$FAIL_RCLONE" ] || { echo "endpoint-secret" >&2; exit 3; }\n'
               'case " $* " in *" --s3-no-head "*) ;; *) echo "501 Not Implemented" >&2; exit 1 ;; esac\n'
               'for last; do :; done\nexec cat >"$FAKE_REMOTE/${last##*/}"\n')


class Pandora(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name, relative in REQUIRED.items():
            path = self.tmp / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"secret-value-of {name}\n")
            path.chmod(0o600)
        (self.tmp / "srv/treasury/deploy/secrets/treasury_secret_key").chmod(0o400)
        self.memories = self.tmp / "memories"
        self.memories.mkdir()
        (self.memories / "USER.md").write_text("café às 7h\n")
        (self.memories / "MEMORY.md").write_text("casal: respostas curtas\n")
        for name, body in (("age", FAKE_AGE), ("rclone", FAKE_RCLONE)):
            fake = self.tmp / "bin" / name
            fake.parent.mkdir(exist_ok=True)
            fake.write_text(body)
            fake.chmod(0o755)
        (self.tmp / "remote").mkdir()
        self.env = {
            "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
            "NAZARICK_ROOT": str(self.tmp / "srv"),
            "NAZARICK_ETC": str(self.tmp / "etc"),
            "SEBAS_MEMORIES": str(self.memories),
            "PANDORA_STATE": str(self.tmp / "state"),
            "PANDORA_RECIPIENT": "age1pq1synthetic",
            "PANDORA_REMOTE": "pandora:bucket",
            "FAKE_REMOTE": str(self.tmp / "remote"),
        }

    def run_pandora(self, *args, stdin=b"", **env):
        return subprocess.run([sys.executable, "-B", str(PANDORA), *args], input=stdin,
                              capture_output=True, env={**self.env, **env}, timeout=30)

    def archive(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith(b"ENC\n"))
        return self.open_archive(result.stdout[4:])

    def open_archive(self, data):
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            files = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        return files, {e["name"]: e for e in json.loads(files.pop("manifest.json"))}

    def assertFails(self, result):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertNotIn(b"secret-value-of", result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

    def pc_tar(self, names=("main.bicepparam", "inventory.ini")):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as tar:
            for name in names:
                info = tarfile.TarInfo(name)
                info.size = 3
                tar.addfile(info, io.BytesIO(b"pc\n"))
        return buffer.getvalue()

    def test_pack_holds_every_file_with_owner_mode_and_checksum(self):
        files, manifest = self.archive(self.run_pandora("pack"))
        self.assertEqual(set(files), set(REQUIRED) | set(NOTES))
        self.assertEqual(set(manifest), set(files))
        key = manifest["files/treasury/deploy/secrets/treasury_secret_key"]
        self.assertEqual((key["mode"], key["uid"], key["gid"]), ("0400", os.getuid(), os.getgid()))
        self.assertEqual(key["path"], str(self.tmp / REQUIRED[key["name"]]))
        for name, entry in manifest.items():
            self.assertEqual(entry["sha256"], hashlib.sha256(files[name]).hexdigest())

    def test_missing_notes_are_fine(self):
        for note in self.memories.iterdir():
            note.unlink()
        files, _ = self.archive(self.run_pandora("pack"))
        self.assertEqual(set(files), set(REQUIRED))

    def test_each_missing_or_empty_required_file_fails(self):
        for relative in REQUIRED.values():
            path = self.tmp / relative
            content = path.read_bytes()
            path.chmod(0o600)
            for broken in (None, b""):
                if broken is None:
                    path.unlink()
                else:
                    path.write_bytes(broken)
                self.assertFails(self.run_pandora("pack"))
                path.write_bytes(content)

    def test_a_missing_memories_folder_fails(self):
        self.assertFails(self.run_pandora("pack", SEBAS_MEMORIES=str(self.tmp / "gone")))

    def test_what_sebas_writes_is_never_followed_or_waited_on(self):
        note = self.memories / "USER.md"
        note.unlink()
        note.symlink_to(self.tmp / "etc/message.env")
        self.assertFails(self.run_pandora("pack"))
        note.unlink()
        os.mkfifo(note)
        self.assertFails(self.run_pandora("pack"))
        note.unlink()
        note.write_bytes(b"x" * (64 * 1024 + 1))
        self.assertFails(self.run_pandora("pack"))
        note.unlink()
        link = self.tmp / "link"
        link.symlink_to(self.memories)
        self.assertFails(self.run_pandora("pack", SEBAS_MEMORIES=str(link)))

    def test_the_two_pc_files_are_added(self):
        files, _ = self.archive(self.run_pandora("pack", "--extra-stdin", stdin=self.pc_tar()))
        self.assertEqual(files["files/pc/main.bicepparam"], b"pc\n")
        self.assertEqual(files["files/pc/inventory.ini"], b"pc\n")

    def test_other_pc_names_are_refused(self):
        for names in (("main.bicepparam",), ("main.bicepparam", "../inventory.ini"),
                      ("main.bicepparam", "inventory.ini", "other"),
                      ("main.bicepparam", "main.bicepparam")):
            self.assertFails(self.run_pandora("pack", "--extra-stdin", stdin=self.pc_tar(names)))
        self.assertFails(self.run_pandora("pack", "--extra-stdin", stdin=b"not a tar"))

    def test_only_a_post_quantum_recipient(self):
        for recipient in ("age1classic", ""):
            self.assertFails(self.run_pandora("pack", PANDORA_RECIPIENT=recipient))

    def test_failing_age_writes_nothing(self):
        self.assertFails(self.run_pandora("pack", FAIL_AGE="1"))

    def test_upload_records_success(self):
        self.assertIn(b"never", self.run_pandora("status").stdout)
        result = self.run_pandora("upload")
        self.assertEqual(result.returncode, 0, result.stderr)
        (uploaded,) = (self.tmp / "remote").iterdir()
        self.assertRegex(uploaded.name, r"^pandora-\d{8}T\d{6}Z\.tar\.age$")
        self.open_archive(uploaded.read_bytes()[4:])
        stamp = (self.tmp / "state/last_success").read_text().strip()
        self.assertIn(stamp.encode(), self.run_pandora("status").stdout)

    def test_a_failed_upload_keeps_the_old_success(self):
        (self.tmp / "state").mkdir()
        (self.tmp / "state/last_success").write_text("20200101T000000Z\n")
        for failure in ({"FAIL_AGE": "1"}, {"FAIL_RCLONE": "1"}, {"PANDORA_REMOTE": ""}):
            result = self.run_pandora("upload", **failure)
            self.assertFails(result)
            self.assertNotIn(b"endpoint-secret", result.stderr)
            self.assertEqual((self.tmp / "state/last_success").read_text(), "20200101T000000Z\n")

    def test_checksums_name_the_files_as_the_archive_does(self):
        result = self.run_pandora("checksums")
        self.assertEqual(result.returncode, 0, result.stderr)
        listed = dict(reversed(line.split("  ", 1)) for line in result.stdout.decode().splitlines())
        _, manifest = self.archive(self.run_pandora("pack"))
        self.assertEqual(listed, {name: e["sha256"] for name, e in manifest.items()})

    def unpacked(self):
        files, manifest = self.archive(self.run_pandora("pack"))
        folder = self.tmp / "unpacked"
        for name, data in {**files, "manifest.json": json.dumps(list(manifest.values())).encode()}.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)
        return folder, files

    def targets(self, files):
        return {n: self.tmp / REQUIRED[n] if n in REQUIRED else self.memories / Path(n).name for n in files}

    def test_restore_puts_every_file_back_with_its_mode(self):
        folder, files = self.unpacked()
        for target in self.targets(files).values():
            target.chmod(0o600)
            target.unlink()
        (self.tmp / "srv/treasury/deploy/secrets").rmdir()
        result = self.run_pandora("restore", str(folder))
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, target in self.targets(files).items():
            self.assertEqual(target.read_bytes(), files[name], name)
        key = self.tmp / "srv/treasury/deploy/secrets/treasury_secret_key"
        self.assertEqual(key.stat().st_mode & 0o777, 0o400)

    def test_restore_fixes_the_mode_of_an_identical_file(self):
        folder, _ = self.unpacked()
        key = self.tmp / "srv/treasury/deploy/secrets/treasury_secret_key"
        key.chmod(0o644)
        self.assertEqual(self.run_pandora("restore", str(folder)).returncode, 0)
        self.assertEqual(key.stat().st_mode & 0o777, 0o400)

    def test_restore_never_overwrites_a_different_file(self):
        folder, files = self.unpacked()
        (self.tmp / "srv/albedo/.env").unlink()
        (self.tmp / "srv/sebas/.env").write_text("newer value\n")
        self.assertFails(self.run_pandora("restore", str(folder)))
        self.assertEqual((self.tmp / "srv/sebas/.env").read_text(), "newer value\n")
        self.assertFalse((self.tmp / "srv/albedo/.env").exists(), "nothing may be written on refusal")

    def test_restore_needs_the_clones(self):
        folder, _ = self.unpacked()
        (self.tmp / "srv").rename(self.tmp / "elsewhere")
        self.assertFails(self.run_pandora("restore", str(folder)))

    def test_restore_ignores_paths_written_in_the_manifest(self):
        folder, _ = self.unpacked()
        manifest = json.loads((folder / "manifest.json").read_text())
        for entry in manifest:
            entry["path"] = str(self.tmp / "planted")
        (folder / "manifest.json").write_text(json.dumps(manifest))
        self.assertEqual(self.run_pandora("restore", str(folder)).returncode, 0)
        self.assertFalse((self.tmp / "planted").exists())

    def test_restore_owners(self):
        sys.path.insert(0, str(PANDORA.parent))
        self.addCleanup(sys.path.remove, str(PANDORA.parent))
        import pandora
        self.assertEqual(pandora.owner_of("files/treasury/deploy/secrets/treasury_secret_key", self.tmp), (10001, 10001))
        self.assertEqual(pandora.owner_of("files/etc/pandora.env", self.tmp), (0, 0))
        self.assertEqual(pandora.owner_of("files/albedo/.env", self.tmp), (os.getuid(), os.getgid()))


if __name__ == "__main__":
    unittest.main()
