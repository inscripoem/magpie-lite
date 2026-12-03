#!/usr/bin/env python3
"""Exercise two-way sync between real Magpie binaries on a local rclone WebDAV server."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from roundtrip import require, run, seed, verify
from sandbox import environment

USER = "fixture-sync-user"
PASSWORD = "fixture-server-password"
PASSPHRASE = "fixture-passphrase"


@contextmanager
def webdav(rclone, root):
    files = root / "remote"
    files.mkdir(parents=True)
    log = root / "server.log"
    env = environment(root / "server-home")
    config = root / "rclone.conf"
    config.touch()
    with log.open("w", encoding="utf-8") as output:
        server = subprocess.Popen([str(rclone), "--config", str(config), "serve", "webdav", str(files),
            "--addr", "127.0.0.1:0", "--user", USER, "--pass", PASSWORD, "--etag-hash", "SHA-1"],
            env=env, stdout=output, stderr=output)
        try:
            deadline = time.monotonic() + 20
            while server.poll() is None and time.monotonic() < deadline:
                match = re.search(r"http://127\.0\.0\.1:\d+", log.read_text(encoding="utf-8"))
                if match:
                    yield match.group(), files / "magpie" / "magpie.magpie-backup"
                    break
                time.sleep(.05)
            else:
                raise RuntimeError(f"WebDAV fixture did not start: {log.read_text(encoding='utf-8')}")
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


def client(home):
    env = environment(home)
    env.update(HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
               ALL_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1,localhost")
    return env


def sealed(path, previous=None):
    blob = path.read_bytes()
    require(blob and blob != previous, "WebDAV did not receive an updated backup")
    for text in (PASSWORD, PASSPHRASE, "synthetic-primary", "synthetic-refresh"):
        require(text.encode() not in blob, "fixture credential appeared in the remote backup")
    return blob


def read_settings(env):
    path = Path(env["XDG_CONFIG_HOME"]) / "magpie" / "settings.json"
    return json.loads(path.read_text(encoding="utf-8"))


def exchange(first, second, rclone, root):
    a, b = client(root / "first"), client(root / "second")
    seed(a)
    run(first, a, "settings", "set", "lightweight", "true")
    run(second, b, "settings", "set", "lightweight", "false")
    with webdav(rclone, root) as (url, backup):
        args = ("webdav", "on", url, "user=" + USER, "agents=no", "library=no", "memory=no", "sign-ins=yes")
        secrets = f"{PASSWORD}\n{PASSPHRASE}\n"
        run(first, a, *args, input_text=secrets)
        original = sealed(backup)
        run(second, b, *args, input_text=secrets)
        verify(b)

        second_name = "Fixture 北京 → 日本語 🐦"
        run(second, b, "provider", "set", "fixture", "name=" + second_name)
        run(second, b, "settings", "set", "lang", "ja")
        run(second, b, "webdav", "now")
        changed = sealed(backup, original)
        run(first, a, "webdav", "now")
        verify(a, lang="ja", name=second_name)

        first_name = "Fixture 日本語 → 北京 🐦"
        run(first, a, "provider", "set", "fixture", "name=" + first_name)
        run(first, a, "settings", "set", "lang", "zh-TW")
        run(first, a, "webdav", "now")
        sealed(backup, changed)
        run(second, b, "webdav", "now")
        verify(b, lang="zh-TW", name=first_name)
        require(read_settings(a).get("lightweight") is True, "first client's local preference changed")
        require(read_settings(b).get("lightweight") is False, "second client's local preference changed")
    print(f"PASS: {first.name!a} and {second.name!a} exchanged encrypted WebDAV changes both ways")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("lite", type=Path)
    parser.add_argument("--rclone", default="rclone")
    args = parser.parse_args()
    rclone = shutil.which(args.rclone)
    if not rclone:
        parser.error("rclone with serve webdav is required")
    with tempfile.TemporaryDirectory(prefix="magpie-lite-webdav-") as tmp:
        root = Path(tmp)
        upstream, lite = args.upstream.resolve(), args.lite.resolve()
        exchange(upstream, lite, rclone, root / "upstream-first")
        exchange(lite, upstream, rclone, root / "lite-first")
