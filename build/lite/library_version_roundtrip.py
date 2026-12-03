#!/usr/bin/env python3
"""Check real Magpie v1/v2 Library migrations and local encrypted sync."""
import argparse
import base64
from contextlib import contextmanager
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

from remote_sync_roundtrip import (
    GithubFixture, GithubProxy, S3Fixture, S3Handler, env_for_client, fixture_tls,
)
from roundtrip import require, run, seed, verify
from webdav_roundtrip import PASSWORD, USER, webdav

PASSPHRASE = "fixture-passphrase"
NEWER = "this backup was made by a newer magpie"
AUTH = "wrong passphrase, or the file was changed"
PARTS = ("skills", "mcp")
RESTORE = ("restore", "--no-agents", "--no-usage")
SYNC_OPTIONS = ("providers=no", "settings=no", "profiles=no", "agents=no", "memory=no", "usage=no")


def config(env):
    return Path(env["XDG_CONFIG_HOME"]) / "magpie"


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def instructions(owner):
    return f"Shared guidance from {owner} 北京 日本語.\n" if owner else ""


def skill_text(owner):
    return f"---\nname: {owner}-skill\ndescription: Unicode fixture\n---\nSkill from {owner} 東京.\n"


def server_entry(owner):
    return {"name": f"{owner}-mcp", "transport": "stdio", "command": "fixture-mcp",
            "args": [owner], "env": {"FIXTURE": owner}, "agents": []}


def own_libraries(root, owner, *, guidance=True, empty=False, proxies=None):
    env = env_for_client(root, proxies or {})
    seed(env)
    directory = config(env)
    if owner == "local":
        settings = read_json(directory / "settings.json")
        settings["lang"] = "ja"
        write_json(directory / "settings.json", settings)
        providers = read_json(directory / "providers.json")
        providers["providers"][0].update(name="Local provider", key="local-fixture-key")
        write_json(directory / "providers.json", providers)
        auth = read_json(directory / "plugin-auth.json")["fixture-provider"]
        auth["access"] = "synthetic-local-access"
        write_json(directory / "plugin-auth.json", {"fixture-local-only": auth})
    library = {"instructions": {}, "skills": [], "mcp": []}
    (directory / "library").mkdir()
    if not empty:
        folder = directory / "library" / "skills" / f"{owner}-skill"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(skill_text(owner), encoding="utf-8")
        (folder / "notes.bin").write_bytes(f"{owner}-binary".encode() + b"\x00\xff")
        library.update(skills=[{"name": f"{owner}-skill", "agents": []}],
                       skillGroups=[{"name": f"{owner}-group", "skills": [f"{owner}-skill"]}],
                       mcp=[server_entry(owner)], icons={f"{owner}-mcp": f"fixture-icon-{owner}"})
    write_json(directory / "library.json", library)
    if guidance:
        (directory / "library" / "instructions.md").write_text(instructions(owner), encoding="utf-8")
    return env


def verify_library(env, guide, skills, servers):
    directory = config(env)
    library = read_json(directory / "library.json")
    file = directory / "library" / "instructions.md"
    actual_text = file.read_text(encoding="utf-8") if file.exists() else ""
    require(actual_text.strip() == instructions(guide).strip(), f"{directory}: wrong instructions")
    names = sorted(s["name"] for s in (library["skills"] or []))
    require(names == sorted(f"{owner}-skill" for owner in skills), f"{directory}: unexpected skills {names}")
    skills_dir = directory / "library" / "skills"
    skill_folders = sorted(folder.name for folder in skills_dir.glob("*") if folder.is_dir())
    require(skill_folders == names, f"{directory}: leftover or missing skill directories {skill_folders}")
    groups = {g["name"]: g["skills"] for g in library.get("skillGroups", [])}
    require(groups == {f"{owner}-group": [f"{owner}-skill"] for owner in skills}, f"{directory}: skill groups changed")
    for owner in skills:
        folder = directory / "library" / "skills" / f"{owner}-skill"
        require((folder / "SKILL.md").read_text(encoding="utf-8") == skill_text(owner), "skill Markdown changed")
        require((folder / "notes.bin").read_bytes() == f"{owner}-binary".encode() + b"\x00\xff", "skill file changed")
    actual = {s["name"]: (s["command"], s.get("args"), s.get("env")) for s in (library["mcp"] or [])}
    expect = {f"{owner}-mcp": ("fixture-mcp", [owner], {"FIXTURE": owner}) for owner in servers}
    require(actual == expect, f"{directory}: MCP starts changed {actual}")
    require(library.get("icons", {}) == {f"{owner}-mcp": f"fixture-icon-{owner}" for owner in servers},
            f"{directory}: MCP icons changed")


def user_data(env):
    directory = config(env)
    files = [directory / f for f in ("settings.json", "providers.json", "plugin-auth.json", "library.json")]
    files.extend(path for path in (directory / "library").rglob("*") if path.is_file())
    return {path.relative_to(directory): path.read_bytes() for path in files if path.exists()}


def rejected(binary, env, args, message, *, secret=PASSPHRASE + "\n"):
    original = user_data(env)
    result = subprocess.run([str(binary), *map(str, args)], input=secret, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=120)
    require(result.returncode != 0 and message in result.stderr,
            f"{binary.name} {args} should refuse with {message!r}: {result.stdout}\n{result.stderr}")
    require(user_data(env) == original, f"{binary.name} changed user data despite refusals")


def sealed(blob, version):
    require(blob, "the encrypted backup was not written")
    envelope = json.loads(blob)
    require(envelope["format"] == "magpie-backup" and envelope["kdf"] == "pbkdf2-sha256",
            "unexpected encrypted envelope")
    require(envelope["version"] == version, f"sealed version {envelope['version']}, expected {version}")
    require(len(base64.b64decode(envelope["nonce"], validate=True)) == 12
            and len(base64.b64decode(envelope["data"], validate=True)) > 16, "missing sealed payload")
    for marker in (PASSPHRASE, "synthetic-refresh", "synthetic-primary", "Shared guidance", "fixture-mcp"):
        require(marker.encode() not in blob, "fixture data appeared outside encryption")
    return blob


def backup(binary, env, path, version, *options):
    run(binary, env, "backup", "--no-usage", "--sign-ins", *options, path)
    return sealed(path.read_bytes(), version)


def restore(binary, env, path, *options):
    run(binary, env, *RESTORE, *options, path)
    verify(env)


def old_to_new(legacy, readers, root):
    source = own_libraries(root / "writer", "shared")
    full = root / "legacy-full.magpie-backup"
    backup(legacy, source, full, 1)
    for reader, label in readers:
        target = own_libraries(root / label, "local")
        restore(reader, target, full)
        verify_library(target, "shared", ("shared",), ("shared",))
        print(f"PASS backup {label}: legacy v1 full import")


def backups(writer, reader, legacy, root, label):
    source = own_libraries(root / "writer", "shared")
    full = root / "full.magpie-backup"
    backup(writer, source, full, 1)
    for binary, name in ((legacy, "legacy"), (reader, "candidate-peer")):
        target = own_libraries(root / f"full-{name}", "local")
        restore(binary, target, full)
        verify_library(target, "shared", ("shared",), ("shared",))

    no_library = root / "no-library.magpie-backup"
    backup(writer, source, no_library, 1, "--no-library", "--no-mcp", "--no-skills")
    target = own_libraries(root / "no-library", "local")
    restore(legacy, target, no_library)
    verify_library(target, "local", ("local",), ("local",))

    empty = root / "empty.magpie-backup"
    empty_source = own_libraries(root / "empty-writer", "shared", empty=True)
    backup(writer, empty_source, empty, 1)
    for binary, name in ((legacy, "legacy"), (reader, "candidate-peer")):
        target = own_libraries(root / f"empty-{name}", "local")
        restore(binary, target, empty)
        verify_library(target, "shared", (), ())

    for excluded in (("skills",), ("mcp",), PARTS):
        name = "-and-".join(excluded)
        partial = root / f"no-{name}.magpie-backup"
        blob = backup(writer, source, partial, 2, *(f"--no-{p}" for p in excluded))
        target = own_libraries(root / f"partial-{name}", "local")
        local_skills = "local" if "skills" in excluded else "shared"
        local_servers = "local" if "mcp" in excluded else "shared"
        restore(reader, target, partial)
        verify_library(target, "shared", (local_skills,), (local_servers,))
        old_target = own_libraries(root / f"old-refusal-{name}", "local")
        rejected(legacy, old_target, (*RESTORE, "--no-library", partial), NEWER)
        rejected(reader, target, (*RESTORE, partial), AUTH, secret="incorrect-fixture-passphrase\n")
        require(partial.read_bytes() == blob, "a refused restore changed the backup file")

        rollback = root / f"rollback-{name}.magpie-backup"
        backup(reader, target, rollback, 1)
        restore(legacy, old_target, rollback)
        verify_library(old_target, "shared", (local_skills,), (local_servers,))

    target = own_libraries(root / "read-filter", "local")
    restore(reader, target, full, "--no-skills", "--no-mcp")
    verify_library(target, "shared", ("local",), ("local",))
    target = own_libraries(root / "read-filter-union", "local")
    restore(reader, target, root / "no-mcp.magpie-backup", "--no-skills")
    verify_library(target, "shared", ("local",), ("local",))
    target = own_libraries(root / "read-no-library", "local")
    restore(reader, target, root / "no-mcp.magpie-backup", "--no-library")
    verify_library(target, "local", ("local",), ("local",))

    for version, message in ((1, AUTH), (3, NEWER)):
        envelope = json.loads(blob)
        envelope["version"] = version
        changed = root / f"changed-version-{version}.magpie-backup"
        write_json(changed, envelope)
        rejected(reader, target, (*RESTORE, changed), message)
    print(f"PASS backup {label}: v1 full/empty/no Library, v2 three scopes, filters, refusal and v1 rollback")


@contextmanager
def remote(root, backend, rclone, openssl):
    if backend == "webdav":
        with webdav(rclone, root) as (endpoint, path):
            yield ("webdav", "on", endpoint, "user=" + USER), PASSWORD, path.read_bytes, {}
        return
    root.mkdir(parents=True)
    fixture, handler = ((S3Fixture(), S3Handler) if backend == "s3" else (GithubFixture(root), GithubProxy))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        server.fixture, server.lock = fixture, threading.Lock()
        endpoint = f"http://127.0.0.1:{server.server_port}"
        proxies = {}
        if backend == "github":
            server.tls, cert = fixture_tls(root, openssl)
            proxies = {"HTTPS_PROXY": endpoint, "SSL_CERT_FILE": str(cert), "SSL_CERT_DIR": str(root / "trust")}
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            def read():
                with server.lock:
                    return server.fixture.backup

            yield (backend, "on", *fixture.on_args(endpoint)), fixture.credential, read, proxies
        finally:
            server.shutdown()
            worker.join()


def write_instructions(binary, env, owner):
    run(binary, env, "library", "instructions", "set", "-", input_text=instructions(owner))


def sync(writer, reader, legacy, root, label, backend, rclone, openssl):
    with remote(root / "existing", backend, rclone, openssl) as (on, credential, read, proxies):
        secret = f"{credential}\n{PASSPHRASE}\n"
        old = own_libraries(root / "existing-old", "shared", proxies=proxies)
        partial = own_libraries(root / "existing-partial", "local", guidance=False, proxies=proxies)
        run(legacy, old, *on, *SYNC_OPTIONS, input_text=secret)
        sealed(read(), 1)
        run(writer, partial, *on, *SYNC_OPTIONS, "skills=no", "mcp=no", input_text=secret)
        verify_library(partial, "shared", ("local",), ("local",))
        write_instructions(writer, partial, "partial updated")
        run(writer, partial, backend, "now")
        sealed(read(), 1)
        run(legacy, old, backend, "now")
        verify_library(old, "partial updated", ("shared",), ("shared",))
        run(writer, partial, backend, "set", "skills=yes")
        sealed(read(), 1)
        verify_library(partial, "partial updated", ("local", "shared"), ("local",))
        run(legacy, old, backend, "now")
        verify_library(old, "partial updated", ("local", "shared"), ("shared",))

    with remote(root / "new", backend, rclone, openssl) as (on, credential, read, proxies):
        secret = f"{credential}\n{PASSPHRASE}\n"
        partial = own_libraries(root / "new-partial", "shared", proxies=proxies)
        full = own_libraries(root / "new-full", "local", guidance=False, proxies=proxies)
        old = own_libraries(root / "new-old", "third", guidance=False, proxies=proxies)
        run(writer, partial, *on, *SYNC_OPTIONS, "skills=no", "mcp=no", input_text=secret)
        original = sealed(read(), 2)
        rejected(legacy, old, (*on, *SYNC_OPTIONS), NEWER, secret=secret)
        require(read() == original, "legacy configuration rewrote the v2 remote")
        rejected(legacy, old, (backend, "now"), NEWER)
        require(read() == original, "legacy retry rewrote the v2 remote")
        run(reader, full, *on, *SYNC_OPTIONS, input_text=secret)
        sealed(read(), 1)
        verify_library(full, "shared", ("local",), ("local",))
        run(legacy, old, backend, "now")
        verify_library(old, "shared", ("local",), ("local",))
        run(writer, partial, backend, "now")
        verify_library(partial, "shared", ("shared",), ("shared",))
        run(writer, partial, backend, "set", "mcp=yes")
        sealed(read(), 1)
        verify_library(partial, "shared", ("shared",), ("local", "shared"))
        run(reader, full, backend, "now")
        verify_library(full, "shared", ("local",), ("local", "shared"))
    print(f"PASS {backend} {label}: existing v1 retention and join, new v2 fail-closed, full peer returns remote to v1")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("legacy", type=Path)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("lite", type=Path)
    parser.add_argument("--backend", action="append", choices=("webdav", "s3", "github"), default=[])
    parser.add_argument("--rclone", default="rclone")
    args = parser.parse_args()
    rclone, openssl = shutil.which(args.rclone), shutil.which("openssl")
    if "webdav" in args.backend and not rclone:
        parser.error("rclone is required for WebDAV")
    if "github" in args.backend and (not openssl or sys.platform != "linux"):
        parser.error("GitHub requires Linux and OpenSSL for child-only TLS trust")
    legacy, upstream, lite = (path.resolve(strict=True) for path in (args.legacy, args.upstream, args.lite))
    for label, path in (("legacy", legacy), ("upstream", upstream), ("lite", lite)):
        with path.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        print(f"binary {label} sha256={digest}", flush=True)
    with tempfile.TemporaryDirectory(prefix="magpie-library-version-") as temp:
        root = Path(temp)
        old_to_new(legacy, ((upstream, "upstream"), (lite, "lite")), root / "legacy")
        for writer, reader, label in ((upstream, lite, "upstream-first"), (lite, upstream, "lite-first")):
            backups(writer, reader, legacy, root / label, label)
            for backend in args.backend:
                sync(writer, reader, legacy, root / label / backend, label, backend, rclone, openssl)


if __name__ == "__main__":
    main()
