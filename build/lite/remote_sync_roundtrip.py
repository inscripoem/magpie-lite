#!/usr/bin/env python3
"""Exchange encrypted settings through local S3 and GitHub protocol fixtures."""
import argparse
import base64
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
from urllib.parse import parse_qs, quote, unquote, urlsplit

from roundtrip import require, run, seed, verify
from sandbox import environment

PASSPHRASE = "fixture-passphrase"
S3_KEY = "AKIDTEST"
S3_SECRET = "fixture-s3-secret/+"
S3_REGION = "us-east-1"
GITHUB_FIXTURE_TOKEN = "fixture-github-token"
FILENAME = "magpie.magpie-backup"
PREFIX = "sync"
S3_BUCKET = "fixture-bucket"
S3_PREFIX = "同期 + sync"
REMOTE_FILE = PREFIX + "/magpie/" + FILENAME
S3_PATH = f"/{S3_BUCKET}/{S3_PREFIX}/magpie/{FILENAME}"
GH_REPO = "/repos/fixture-owner/fixture-repo"
MAX_BODY = 1 << 20


class FixtureHandler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *_args):
        pass

    def reply(self, status, body=b"", headers=None):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def body(self):
        size = int(self.headers.get("Content-Length", "0"))
        if size < 0 or size > MAX_BODY or self.headers.get("Transfer-Encoding"):
            raise ValueError("unexpected fixture request length")
        return self.rfile.read(size)


def signed_s3(method, path, headers, body):
    auth = re.fullmatch(
        r"AWS4-HMAC-SHA256 Credential=([^,]+), SignedHeaders=([a-z0-9;-]+), Signature=([0-9a-f]{64})",
        headers.get("Authorization", ""),
    )
    stamp = headers.get("X-Amz-Date", "")
    if not auth or not re.fullmatch(r"\d{8}T\d{6}Z", stamp):
        return False
    day = stamp[:8]
    scope = f"{day}/{S3_REGION}/s3/aws4_request"
    if auth[1] != f"{S3_KEY}/{scope}":
        return False
    names = auth[2].split(";")
    if (names != sorted(set(names)) or
            not {"host", "x-amz-content-sha256", "x-amz-date"}.issubset(names) or
            any(name.startswith("if-") or name not in headers for name in names)):
        return False
    digest = hashlib.sha256(body).hexdigest()
    if digest != headers.get("X-Amz-Content-Sha256"):
        return False
    canonical_headers = "".join(
        name + ":" + ",".join(" ".join(value.split()) for value in headers.get_all(name)) + "\n"
        for name in names
    )
    canonical = "\n".join((method, quote(unquote(path), safe="/"), "", canonical_headers, auth[2], digest))
    string_to_sign = "\n".join(("AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()))
    key = ("AWS4" + S3_SECRET).encode()
    for component in (day, S3_REGION, "s3", "aws4_request"):
        key = hmac.digest(key, component.encode(), "sha256")
    return hmac.compare_digest(hmac.digest(key, string_to_sign.encode(), "sha256").hex(), auth[3])


class S3Fixture:
    command = "s3"
    credential = S3_SECRET

    def __init__(self):
        self.backup = None
        self.writes = 0
        self.not_modified = 0

    def on_args(self, endpoint):
        return (f"s3://{S3_BUCKET}/{S3_PREFIX}", f"endpoint={endpoint}",
                f"access-key-id={S3_KEY}", f"region={S3_REGION}", "path-style=yes")

    @property
    def etag(self):
        if self.backup is None:
            return ""
        return '"' + hashlib.md5(self.backup, usedforsecurity=False).hexdigest() + '"'

    def check_roundtrip(self):
        require(self.writes == 3, f"expected three S3 conditional writes, saw {self.writes}")
        require(self.not_modified > 0, "the clients never reused an S3 ETag")


class S3Handler(FixtureHandler):
    def error(self, status, code):
        body = f"<Error><Code>{code}</Code><Message>{code}</Message></Error>".encode("ascii")
        self.reply(status, body, {"Content-Type": "application/xml"})

    def object_request(self):
        try:
            body = self.body()
        except ValueError:
            self.error(400, "InvalidRequest")
            return
        if unquote(self.path) != S3_PATH:
            self.error(404, "NoSuchBucket")
            return
        if not signed_s3(self.command, self.path, self.headers, body):
            self.error(403, "SignatureDoesNotMatch")
            return
        with self.server.lock:
            state = self.server.fixture
            if self.command != "PUT":
                if state.backup is None:
                    self.error(404, "NoSuchKey")
                    return
                headers = {"ETag": state.etag}
                if self.headers.get("If-None-Match") == state.etag:
                    state.not_modified += 1
                    self.reply(304, headers=headers)
                    return
                self.reply(200, state.backup, headers)
                return

            expect = {"If-None-Match": "*"} if state.backup is None else {"If-Match": state.etag}
            actual = {k: self.headers[k] for k in ("If-None-Match", "If-Match") if k in self.headers}
            if actual != expect:
                self.error(412, "PreconditionFailed")
                return
            state.backup = body
            state.writes += 1
            self.reply(200, headers={"ETag": state.etag})

    do_GET = object_request
    do_HEAD = object_request
    do_PUT = object_request


class GithubFixture:
    """The small-file GitHub API over a disposable bare Git repository."""

    command = "github"
    credential = GITHUB_FIXTURE_TOKEN

    def __init__(self, root):
        self.repo = root / "fixture.git"
        self.env = environment(root / "git-home")
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_AUTHOR_NAME="Fixture User", GIT_COMMITTER_NAME="Fixture User",
                        GIT_AUTHOR_EMAIL="fixture@example.invalid",
                        GIT_COMMITTER_EMAIL="fixture@example.invalid")
        self.git("init", "--bare", "--template=", "--initial-branch=main", "--object-format=sha1")
        self.head = ""
        self.writes = 0

    def git(self, *args, input_data=None):
        return subprocess.run(
            ["git", "--git-dir", str(self.repo), *args], env=self.env,
            input=input_data, capture_output=True, timeout=10, check=True).stdout

    def on_args(self, _endpoint):
        return (f"github://{GH_REPO.removeprefix('/repos/')}/{PREFIX}",)

    def file_at(self, ref):
        if not ref:
            return None
        return self.git("show", f"{ref}:{REMOTE_FILE}")

    @property
    def backup(self):
        return self.file_at(self.head)

    def blob(self, data):
        return self.git("hash-object", "-w", "--stdin", input_data=data).decode().strip()

    def tree(self, blob):
        if not re.fullmatch(r"[0-9a-f]{40}", blob):
            raise ValueError("expected a blob SHA")
        result = blob
        for index, name in enumerate(reversed(REMOTE_FILE.split("/"))):
            mode, kind = ("100644", "blob") if index == 0 else ("040000", "tree")
            result = self.git(
                "mktree", input_data=f"{mode} {kind} {result}\t{name}\n".encode()).decode().strip()
        return result

    def commit(self, tree, message, parent):
        if not re.fullmatch(r"[0-9a-f]{40}", tree):
            raise ValueError("expected a tree SHA")
        args = ["commit-tree", tree, "-m", message]
        if parent:
            args.extend(("-p", parent))
        return self.git(*args).decode().strip()

    def advance(self, commit):
        self.git("update-ref", "refs/heads/main", commit, self.head or "0" * 40)
        self.head = commit
        self.writes += 1

    def check_roundtrip(self):
        require(self.writes == 3 and self.git("rev-list", "--count", self.head).strip() == b"3",
                "expected three GitHub sync commits on the branch")


class GithubHandler(FixtureHandler):
    def json_reply(self, status, value):
        self.reply(status, json.dumps(value).encode(), {"Content-Type": "application/json"})

    def request(self):
        if (self.headers.get("Host") != "api.github.com"
                or self.headers.get("Authorization") != f"Bearer {GITHUB_FIXTURE_TOKEN}"
                or self.headers.get("X-GitHub-Api-Version") != "2022-11-28"):
            self.json_reply(401, {"message": "Bad credentials"})
            return
        try:
            with self.server.lock:
                status, value = self.dispatch()
        except (KeyError, TypeError, ValueError, subprocess.SubprocessError):
            status, value = 422, {"message": "Invalid fixture API request"}
        self.json_reply(status, value)

    def dispatch(self):
        f = self.server.fixture
        url = urlsplit(self.path)
        route = (self.command, url.path.removeprefix(GH_REPO))
        file_path = "/contents/" + REMOTE_FILE
        if not (url.path == GH_REPO or url.path.startswith(GH_REPO + "/")):
            return 404, {"message": "Not Found"}
        match route:
            case ("GET", ""):
                return 200, {"private": True, "default_branch": "main"}
            case ("GET", "/git/ref/heads/main"):
                if not f.head:
                    return 409, {"message": "Git Repository is empty."}
                return 200, {"object": {"sha": f.head}}
            case ("GET", path) if path == file_path:
                ref = parse_qs(url.query).get("ref", [""])[0]
                if f.head and ref in ("main", f.head):
                    body = f.backup
                    sha = f.git("rev-parse", f"{f.head}:{REMOTE_FILE}").decode().strip()
                    return 200, {"type": "file", "size": len(body), "sha": sha,
                                 "encoding": "base64", "content": base64.b64encode(body).decode()}
            case ("PUT", path) if path == file_path and not f.head:
                data = json.loads(self.body())
                if "branch" not in data:
                    blob = f.blob(base64.b64decode(data["content"], validate=True))
                    f.advance(f.commit(f.tree(blob), data["message"], ""))
                    return 201, {"content": {"sha": blob}}
            case ("POST", "/git/blobs"):
                data = json.loads(self.body())
                if data["encoding"] == "base64":
                    return 201, {"sha": f.blob(base64.b64decode(data["content"], validate=True))}
            case ("GET", path) if f.head and path == "/git/commits/" + f.head:
                return 200, {"tree": {"sha": f.git("rev-parse", f.head + "^{tree}").decode().strip()}}
            case ("POST", "/git/trees") if f.head:
                data = json.loads(self.body())
                entries = data["tree"]
                base = f.git("rev-parse", f.head + "^{tree}").decode().strip()
                if data["base_tree"] == base and len(entries) == 1 and entries[0]["path"] == REMOTE_FILE:
                    return 201, {"sha": f.tree(entries[0]["sha"])}
            case ("POST", "/git/commits") if f.head:
                data = json.loads(self.body())
                if data["parents"] == [f.head]:
                    return 201, {"sha": f.commit(data["tree"], data["message"], f.head)}
            case ("PATCH", "/git/refs/heads/main") if f.head:
                data = json.loads(self.body())
                if data["force"] is False and re.fullmatch(r"[0-9a-f]{40}", data["sha"]):
                    parent = f.git("rev-parse", data["sha"] + "^").decode().strip()
                    if parent == f.head:
                        f.advance(data["sha"])
                        return 200, {"object": {"sha": f.head}}
                return 422, {"message": "Update is not a fast forward"}
        return 404, {"message": "Not Found"}

    do_GET = request
    do_PUT = request
    do_POST = request
    do_PATCH = request


class GithubProxy(FixtureHandler):
    def do_CONNECT(self):
        # Terminate exactly one test authority in this process. No socket
        # connects to the actual API or to a host supplied by the client.
        if self.path != "api.github.com:443":
            self.reply(403)
            return
        self.send_response_only(200)
        self.end_headers()
        self.close_connection = True
        with self.server.tls.wrap_socket(self.connection, server_side=True) as peer:
            GithubHandler(peer, self.client_address, self.server)


def fixture_tls(root, openssl):
    trust = root / "trust"
    trust.mkdir()
    cert, key = trust / "fixture.pem", root / "fixture.key"
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=api.github.com", "-addext", "subjectAltName=DNS:api.github.com",
                    "-keyout", str(key), "-out", str(cert)],
                   env=environment(root / "openssl-home"), capture_output=True, timeout=20, check=True)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    return tls, cert


def env_for_client(home, proxies):
    env = environment(home)
    env.update(HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
               ALL_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1,localhost")
    env.update(proxies)
    return env


def settings(env):
    path = Path(env["XDG_CONFIG_HOME"]) / "magpie" / "settings.json"
    return json.loads(path.read_text(encoding="utf-8"))


def read_sealed(server, previous=None):
    with server.lock:
        blob = server.fixture.backup
    require(blob and blob != previous, "the remote setup did not receive a new encrypted backup")
    envelope = json.loads(blob)
    require(envelope.get("format") == "magpie-backup"
            and envelope.get("version") == 1 and envelope.get("kdf") == "pbkdf2-sha256",
            "the remote setup does not use Magpie's encrypted backup format")
    require(len(base64.b64decode(envelope["nonce"], validate=True)) == 12
            and len(base64.b64decode(envelope["data"], validate=True)) > 16,
            "the remote setup is missing an encrypted payload")
    for text in (PASSPHRASE, server.fixture.credential, "synthetic-primary", "synthetic-refresh"):
        require(text.encode() not in blob, "an unencrypted fixture credential appeared in the remote backup")
    return blob


def check_wrong_passphrase(binary, root, proxy, args, credential, server, sealed):
    env = env_for_client(root, proxy)
    wrong = subprocess.run(
        [str(binary), *args], input=f"{credential}\nfixture-wrong-passphrase\n",
        text=True, encoding="utf-8", capture_output=True, env=env, timeout=120,
    )
    require(wrong.returncode != 0 and "passphrase doesn't open the file on the server" in wrong.stderr,
            "the wrong passphrase did not produce Magpie's backup authentication error")
    require(read_sealed(server) == sealed, "a client with the wrong passphrase rewrote the remote backup")


def exchange(first, second, root, server, endpoint, proxies):
    fixture = server.fixture
    a, b = (env_for_client(root / name, proxies) for name in ("first", "second"))
    seed(a)
    run(first, a, "settings", "set", "lightweight", "true")
    run(second, b, "settings", "set", "lightweight", "false")

    on = (fixture.command, "on", *fixture.on_args(endpoint),
          "agents=no", "library=no", "memory=no", "usage=no", "sign-ins=yes")
    secrets = f"{fixture.credential}\n{PASSPHRASE}\n"
    run(first, a, *on, input_text=secrets)
    original = read_sealed(server)
    run(second, b, *on, input_text=secrets)
    verify(b)
    check_wrong_passphrase(second, root / "wrong-passphrase", proxies, on, fixture.credential, server, original)

    # Each peer publishes a distinct legal change via its real CLI. The
    # other peer must import that bundle from the same remote, not a local copy.
    for sender, receiver, local, other, lang, name in (
        (second, first, b, a, "ja", "Fixture Ｂ 北京 → 日本語 🐦"),
        (first, second, a, b, "zh-TW", "Fixture Ａ 日本語 → 北京 🐦"),
    ):
        run(sender, local, "provider", "set", "fixture", "name=" + name)
        run(sender, local, "settings", "set", "lang", lang)
        run(sender, local, fixture.command, "now")
        original = read_sealed(server, original)
        run(receiver, other, fixture.command, "now")
        verify(other, lang=lang, name=name)

    require(settings(a).get("lightweight") is True, "the first client's local preference changed")
    require(settings(b).get("lightweight") is False, "the second client's local preference changed")
    with server.lock:
        fixture.check_roundtrip()
    print(f"PASS {fixture.command}: {first.name!a} and {second.name!a} exchanged encrypted changes both ways")


def direction(first, second, root, backend, openssl):
    root.mkdir()
    fixture, handler = (S3Fixture(), S3Handler) if backend == "s3" else (GithubFixture(root), GithubProxy)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        server.fixture = fixture
        server.lock = threading.Lock()
        endpoint = f"http://127.0.0.1:{server.server_port}"
        proxies = {}
        if backend == "github":
            server.tls, cert = fixture_tls(root, openssl)
            proxies = {"HTTPS_PROXY": endpoint, "SSL_CERT_FILE": str(cert), "SSL_CERT_DIR": str(root / "trust")}
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            exchange(first, second, root, server, endpoint, proxies)
        finally:
            server.shutdown()
            worker.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("lite", type=Path)
    parser.add_argument("--backend", choices=("s3", "github"), default="s3")
    args = parser.parse_args()
    openssl = None
    if args.backend == "github":
        openssl = shutil.which("openssl")
        if not openssl or sys.platform != "linux":
            parser.error("GitHub fixture requires Linux and OpenSSL for child-only TLS trust")
    with tempfile.TemporaryDirectory(prefix="magpie-lite-remote-sync-") as tmp:
        root = Path(tmp)
        upstream, lite = args.upstream.resolve(), args.lite.resolve()
        direction(upstream, lite, root / "upstream-first", args.backend, openssl)
        direction(lite, upstream, root / "lite-first", args.backend, openssl)


if __name__ == "__main__":
    main()
