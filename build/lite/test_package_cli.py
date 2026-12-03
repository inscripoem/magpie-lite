import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import tracemalloc
import unittest
from unittest.mock import patch

from package_cli import MEMBER, package_cli


@unittest.skipUnless(os.name == "posix", "Linux download archives preserve POSIX executable permissions")
class PackageCLITest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.binary = self.root / "input"
        self.binary.write_bytes(b"fixture executable bytes\n" * 100)
        self.binary.chmod(0o751)
        self.info = {"GoVersion": "go1.26.8", "Path": "github.com/yetone/magpie",
                     "Main": {"Path": "github.com/yetone/magpie"}, "Settings": [
            {"Key": "GOOS", "Value": "linux"}, {"Key": "GOARCH", "Value": "amd64"},
            {"Key": "-tags", "Value": "nogui,packedassets,grpcnotrace"}]}
        self.inspector = patch("package_cli.subprocess.run", side_effect=lambda *a, **k:
                               subprocess.CompletedProcess(a[0], 0, json.dumps(self.info), ""))
        self.inspector.start()
        self.addCleanup(self.inspector.stop)

    def test_reproducible_content_permissions_and_metadata(self):
        first, second = self.root / "one.tar.gz", self.root / "two.tar.gz"
        original = self.binary.read_bytes()
        package_cli(self.binary, first, arch="amd64")
        os.utime(self.binary, (123456789, 123456789))
        self.binary.rename(self.root / "renamed-input")
        package_cli(self.root / "renamed-input", second, arch="amd64")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(first.read_bytes()[4:8], b"\0" * 4)
        self.assertFalse(first.read_bytes()[3] & 8)
        with tarfile.open(first, "r:gz") as archive:
            self.assertEqual(archive.getnames(), [MEMBER])
            member = archive.getmember(MEMBER)
            self.assertEqual((member.mode, member.uid, member.gid, member.mtime, member.uname, member.gname),
                             (0o751, 0, 0, 0, "", ""))
            self.assertEqual(archive.extractfile(member).read(), original)

    def test_existing_output_and_symlink_are_never_overwritten(self):
        output = self.root / "keep.tar.gz"
        output.write_bytes(b"existing download")
        with self.assertRaises(FileExistsError):
            package_cli(self.binary, output)
        self.assertEqual(output.read_bytes(), b"existing download")
        alias = self.root / "alias.tar.gz"
        alias.symlink_to(self.root / "missing")
        with self.assertRaises(FileExistsError):
            package_cli(self.binary, alias)
        self.assertTrue(alias.is_symlink())
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_invalid_inputs_leave_no_archive(self):
        output = self.root / "missing.tar.gz"
        for source in (self.root / "missing", self.root):
            with self.assertRaises((OSError, ValueError)):
                package_cli(source, output)
        alias = self.root / "input-alias"
        alias.symlink_to(self.binary)
        with self.assertRaises(ValueError):
            package_cli(alias, output)
        self.binary.chmod(0o644)
        with self.assertRaises(ValueError):
            package_cli(self.binary, output)
        self.binary.chmod(0o4755)
        with self.assertRaises(ValueError):
            package_cli(self.binary, output)
        self.assertFalse(output.exists())

    def test_wrong_platform_or_architecture_leaves_no_archive(self):
        output = self.root / "wrong.tar.gz"
        with self.assertRaises(ValueError):
            package_cli(self.binary, output, arch="arm64")
        self.info["Settings"][0]["Value"] = "windows"
        with self.assertRaises(ValueError):
            package_cli(self.binary, output)
        self.assertFalse(output.exists())

    def test_other_go_command_or_module_is_rejected(self):
        output = self.root / "other.tar.gz"
        self.info["Path"] = "example.org/other"
        with self.assertRaises(ValueError):
            package_cli(self.binary, output)
        self.info["Path"] = "github.com/yetone/magpie"
        self.info["Main"]["Path"] = "example.org/other"
        with self.assertRaises(ValueError):
            package_cli(self.binary, output)
        self.assertFalse(output.exists())

    def test_input_change_and_publication_collision_are_safe(self):
        output = self.root / "collision.tar.gz"
        real_link = os.link

        def collision(source, target):
            Path(target).write_bytes(b"another completed download")
            real_link(source, target)

        with patch("package_cli.os.link", side_effect=collision):
            with self.assertRaises(FileExistsError):
                package_cli(self.binary, output)
        self.assertEqual(output.read_bytes(), b"another completed download")
        output.unlink()

        def changed(*args, **kwargs):
            self.binary.write_bytes(b"changed during inspection")
            return subprocess.CompletedProcess(args[0], 0, json.dumps(self.info), "")

        with patch("package_cli.subprocess.run", side_effect=changed):
            with self.assertRaises(ValueError):
                package_cli(self.binary, output)
        self.assertFalse(output.exists())
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_streaming_memory_does_not_scale_with_executable_size(self):
        with self.binary.open("wb") as stream:
            for _ in range(128):
                stream.write(b"x" * (64 << 10))
        tracemalloc.start()
        try:
            result = package_cli(self.binary, self.root / "streamed.tar.gz")
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 4 << 20)
        self.assertTrue(result["roundtrip_verified"])
        with self.binary.open("rb") as stream:
            expected = sha256(stream.read()).hexdigest()
        self.assertEqual(result["binary"]["sha256"], expected)


if __name__ == "__main__":
    unittest.main()
