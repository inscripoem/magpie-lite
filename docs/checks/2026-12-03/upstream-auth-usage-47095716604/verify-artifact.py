"""Independently check this frozen CI artifact; does not invoke Go or Bun."""
import argparse
import collections
import hashlib
import json
import re
import subprocess
import zipfile
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--repo", type=Path, required=True, help="Git repository retaining the frozen objects")
parser.add_argument("--evidence", type=Path, default=Path(__file__).resolve().parent)
parser.add_argument("--output", type=Path, required=True, help="Write the independent check result here")
args = parser.parse_args()
ROOT = args.repo.resolve()
SCRATCH = args.evidence.resolve()
ZIP = SCRATCH / "artifact.zip"
PAYLOAD = SCRATCH / "artifact"
HEAD = "c75cc0f5183a4d83abdd41b62fda013c8e878766"
LITE = "f4fe9511b3a4408d0632f73e6ab58edcfc9ea9a0"
UPSTREAM = "aacffe670990772e0373f37ab3cb0e19df685fc8"
TREE = "dcf7117cb0030184fff35c359f2bb70d77789f74"
SYNTHETIC = "5bee9b7e13f90dbdf9d9cbf466726687656be257"
PREFIX = "github.com/yetone/magpie/"
ZIP_SHA = "3f08bda52c903d1cb51684492574a8a7704f4c3cf551a09f538e729a5b3e6627"

def require(condition, message):
    if not condition:
        raise AssertionError(message)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)

plan = json.loads(git("show", HEAD + ":docs/checks/2026-12-03/upstream-aacffe670/behavior-next-plan.json"))
required = {(PREFIX + pkg, test) for pkg, tests in plan["required_tests"].items() for test in tests}
require(len(required) == 19 and len({x[0] for x in required}) == 4, "frozen plan size")
expected_children = {
    (PREFIX + "internal/gateway", "TestClaudeCodeNotLoggedInIsNotAskedAgain/" + suffix)
    for suffix in (
        "Login_expired_·_Please_run_/login",
        "Not_logged_in_·_Please_run_/login",
        "Words_a_later_Claude_Code_says_of_a_sign-in",
    )
} | {
    (PREFIX + "internal/gateway", "TestSignInWordsFromAnotherVendorRest/" + suffix)
    for suffix in ("Not_logged_in_·_Please_run_/login", "OAuth_access_token_has_been_revoked")
} | {
    (PREFIX + "internal/gateway", "TestPluginToldUsageBooksEachCallOnce/" + suffix)
    for suffix in (
        "Claude_Code,_streamed", "Claude_Code,_whole",
        "translated,_streamed", "translated_for_a_Chat_client",
    )
}
require(len(expected_children) == 9, "independent child expectation")
expected_packages = {x[0] for x in required}

raw = (PAYLOAD / "go/tests.jsonl").read_text()
events = [json.loads(line) for line in raw.splitlines() if line.strip()]
require(events, "empty Go JSON")
life = collections.defaultdict(list)
packages = collections.defaultdict(list)
counts = collections.Counter()
for index, event in enumerate(events):
    require(isinstance(event, dict), "non-object event")
    action, package, name = event["Action"], event["Package"], event.get("Test")
    counts[action] += 1
    require(package in expected_packages, "unexpected package " + package)
    require(action in {"start", "run", "pass", "output"}, "unexpected action " + action)
    if action == "output":
        continue
    if name:
        require(action in {"run", "pass"}, "unexpected test lifecycle")
        life[package, name].append((action, index))
    else:
        require(action in {"start", "pass"}, "unexpected package lifecycle")
        packages[package].append((action, index))
actual_top = {key for key in life if "/" not in key[1]}
actual_children = set(life) - actual_top
require(actual_top == required, "missing or unexpected top-level test")
require(actual_children == expected_children, "missing or unexpected child test")
require(set(packages) == expected_packages, "missing or unexpected package")
for key, sequence in life.items():
    require([x[0] for x in sequence] == ["run", "pass"], "missing/duplicate run or pass: " + str(key))
    package, name = key
    start, finish = packages[package]
    require(start[0] == "start" and finish[0] == "pass", "bad package sequence")
    require(start[1] < sequence[0][1] < sequence[1][1] < finish[1], "test outside package lifecycle")
    if "/" in name:
        parent = life[package, name.split("/", 1)[0]]
        require(parent[0][1] < sequence[0][1] < sequence[1][1] < parent[1][1], "child outside parent")
for package, sequence in packages.items():
    require([x[0] for x in sequence] == ["start", "pass"], "package not exactly one start/pass")

result = json.loads((PAYLOAD / "go/result.json").read_text())
selector = "^(" + "|".join(name for tests in plan["required_tests"].values() for name in tests) + ")$"
command = [
    "/opt/hostedtoolcache/go/1.26.8/x64/bin/go", "test", "-json", "-p", "1", "-tags", "nogui",
    "-count", "1", "-timeout", "45m", "-run", selector,
    "./internal/plugin", "./internal/cli", "./internal/provider", "./internal/gateway",
]
require(result["command"] == command, "actual command differs")
for field, expected in {
    "exit_code": 0, "bun": True, "passed_tests": 28, "skipped_tests": 0,
    "passed_packages": 4, "failed_packages": 0, "failures": [], "skipped": [],
}.items():
    require(result[field] == expected, "bad result field " + field)
require((PAYLOAD / "go/stderr.log").read_bytes() == b"", "nonempty Go stderr")
require((PAYLOAD / "go-version.txt").read_text() == "go version go1.26.8 linux/amd64\n", "Go version")
require((PAYLOAD / "bun-version.txt").read_text() == "1.4.2\n", "Bun version")
unit = (PAYLOAD / "checker-unit-tests.txt").read_text()
require(re.search(r"Ran 14 tests in [\d.]+s\n\nOK\n$", unit) is not None, "checker units")

assertions = json.loads((PAYLOAD / "assertions.json").read_text())
for field, expected in {
    "passed": True, "required_top_level_tests": 19, "required_packages": 4,
    "test_pass_events": 28, "child_pass_events": 9, "skipped_selected_tests": 0,
}.items():
    require(assertions[field] == expected, "assertions differ " + field)
require(assertions["packages"] == sorted(expected_packages), "assertions packages")
require(len(assertions["tests"]) == 28, "assertions length")
reported = {(x["package"], x["name"]) for x in assertions["tests"]}
require(reported == set(life), "assertions test set")
require(all(x["run"] == x["pass"] == 1 for x in assertions["tests"]), "assertions count")

manifest = json.loads((PAYLOAD / "test-manifest.json").read_text())
for field, expected in {
    "upstream": UPSTREAM, "lite_base": LITE, "tree": TREE, "runner": "ubuntu-latest",
    "go_version": "1.26.8", "bun_version": "1.4.2", "required_top_level_tests": 19,
    "required_packages": 4, "expected_child_pass_events": 9,
    "required_tests": plan["required_tests"],
}.items():
    require(manifest[field] == expected, "manifest field " + field)
source_files = (PAYLOAD / "source-files.txt").read_text().splitlines()
require(source_files == manifest["source_files"] and len(set(source_files)) == len(source_files) == 22, "source manifest size")

metadata, hashes, blobs = {}, {}, {}
for line in (PAYLOAD / "sources.txt").read_text().splitlines():
    if re.match(r"^[0-9a-f]{64}  ", line):
        digest, path = line.split("  ", 1)
        require(path not in hashes, "duplicate source hash")
        hashes[path] = digest
    elif line.startswith("source_blob="):
        oid, path = line[len("source_blob="):].split(" ", 1)
        require(path not in blobs, "duplicate source blob")
        blobs[path] = oid
    else:
        key, value = line.split("=", 1)
        require(key not in metadata, "duplicate metadata")
        metadata[key] = value
require(metadata == {"workflow_head": HEAD, "lite_base": LITE, "upstream": UPSTREAM,
                     "tree": TREE, "commit": SYNTHETIC}, "source identities")
require(set(blobs) == set(source_files) and len(hashes) == 25, "source digest coverage")
require(git("cat-file", "-t", LITE).strip() == b"commit", "Lite type")
require(git("cat-file", "-t", UPSTREAM).strip() == b"commit", "upstream type")
require(git("cat-file", "-t", TREE).strip() == b"tree", "candidate type")
runner_source = "/home/runner/work/_temp/magpie-auth-usage-trial/source/"
verified_sources = []
for path in source_files:
    candidate_oid = git("rev-parse", TREE + ":" + path).decode().strip()
    upstream_oid = git("rev-parse", UPSTREAM + ":" + path).decode().strip()
    digest = sha(git("show", TREE + ":" + path))
    require(candidate_oid == upstream_oid == blobs[path], "source blob mismatch " + path)
    require(digest == hashes[runner_source + path], "source SHA mismatch " + path)
    verified_sources.append({"path": path, "candidate_and_upstream_blob": candidate_oid, "sha256": digest})
helper_hashes = {}
for path in ("build/lite/upstream_auth_usage.py", "build/lite/test_upstream_auth_usage.py"):
    digest = sha(git("show", HEAD + ":" + path))
    require(digest == hashes[path], "orchestrator helper hash " + path)
    helper_hashes[path] = digest
verify_hash = sha(git("show", TREE + ":build/lite/verify.py"))
require(verify_hash == hashes[runner_source + "build/lite/verify.py"], "candidate harness hash")
helper_hashes["candidate/build/lite/verify.py"] = verify_hash
require(re.search(rb"^go 1\.26\.8$", git("show", TREE + ":go.mod"), re.M), "source Go pin")
require(re.search(rb'^const BunVersion = "1\.4\.2"$', git("show", TREE + ":internal/plugin/bun.go"), re.M), "source Bun pin")

archive = ZIP.read_bytes()
require(len(archive) == 9604 and sha(archive) == ZIP_SHA, "archive size/SHA")
zip_entries = []
with zipfile.ZipFile(ZIP) as z:
    require(z.testzip() is None, "archive CRC")
    require(len(z.namelist()) == len(set(z.namelist())) == 10, "archive duplicate/member count")
    require(set(z.namelist()) == {str(p.relative_to(PAYLOAD)) for p in PAYLOAD.rglob("*") if p.is_file()}, "extracted members")
    for info in z.infolist():
        data = z.read(info.filename)
        require(data == (PAYLOAD / info.filename).read_bytes(), "extracted byte mismatch")
        zip_entries.append({"path": info.filename, "size_in_bytes": len(data),
                            "crc32": f"{info.CRC:08x}", "sha256": sha(data)})

github = json.loads((SCRATCH / "github-metadata.json").read_text())
run, jobs, artifacts = github["run"], github["jobs"], github["artifacts"]
require((run["id"], run["head_sha"], run["run_attempt"], run["status"], run["conclusion"], run["event"]) ==
        (47095716604, HEAD, 1, "completed", "success", "workflow_dispatch"), "actual run")
require(len(jobs) == 1 and jobs[0]["id"] == 144216022773, "job identity")
require(jobs[0]["status"] == "completed" and jobs[0]["conclusion"] == "success", "job result")
require(all(s["status"] == "completed" and s["conclusion"] == "success" for s in jobs[0]["steps"]), "job steps")
require(len(artifacts) == 1, "artifact count")
artifact = artifacts[0]
require((artifact["id"], artifact["name"], artifact["size_in_bytes"], artifact["digest"]) ==
        (15712724837, "lite-upstream-auth-usage", 9604, "sha256:" + ZIP_SHA), "artifact metadata")
require(artifact["workflow_run"]["head_sha"] == HEAD and artifact["workflow_run"]["id"] == run["id"], "artifact source")
log = (SCRATCH / "job-144216022773.log").read_text()
for needle in (HEAD, "HEAD is now at 5bee9b7e1", "commit=" + SYNTHETIC,
               "tree=" + TREE, "GOPROXY: off", "GOSUMDB: off", "GOTOOLCHAIN: local",
               "CGO_ENABLED: 0", "Image: ubuntu-26.04", "Version: 20261122.9.1",
               "SHA256 digest of uploaded artifact zip is " + ZIP_SHA):
    require(needle in log, "missing log corroboration " + needle)

checks = {
    "independent_verification_passed": True,
    "source": metadata,
    "candidate_tree_merge_resolution": "CI executed merge-tree on the two frozen commits and enforced the expected tree; local review checked immutable tree blobs, without rerunning merge-tree or fetching the ephemeral CI commit.",
    "versions": {"go": "go version go1.26.8 linux/amd64", "bun": "1.4.2", "runner_image": "ubuntu-26.04", "runner_image_version": "20261122.9.1"},
    "go_json": {
        "nonempty_json_lines": len(events), "action_counts_including_package_events": dict(counts),
        "top_level_tests": len(actual_top), "child_tests": len(actual_children),
        "test_run_events": len(life), "test_pass_events": len(life), "package_start_events": len(packages),
        "package_pass_events": len(packages), "fail_events": 0, "skip_events": 0,
        "every_test_exactly_once_run_before_pass": True,
        "all_children_nested_inside_parent_lifecycle": True,
        "every_package_exactly_once_start_before_pass": True,
        "top_level_results": [{"package": p, "name": n, "run": 1, "pass": 1, "skip": 0, "fail": 0} for p,n in sorted(actual_top)],
        "child_results": [{"package": p, "name": n, "run": 1, "pass": 1, "skip": 0, "fail": 0} for p,n in sorted(actual_children)],
        "package_results": [{"package": p, "start": 1, "pass": 1, "skip": 0, "fail": 0} for p in sorted(packages)],
    },
    "actual_command": command,
    "actual_command_canonical_json_sha256": sha(json.dumps(command, separators=(",", ":")).encode()),
    "subprocess_exit_code": result["exit_code"], "bun_enabled": result["bun"],
    "checker_unit_tests": {"tests": 14, "passed": True},
    "verified_source_files": verified_sources,
    "verified_harness_sha256": helper_hashes,
    "workflow_sha256": sha(git("show", HEAD + ":.github/workflows/lite-upstream-auth-usage.yml")),
    "frozen_plan_sha256": sha(git("show", HEAD + ":docs/checks/2026-12-03/upstream-aacffe670/behavior-next-plan.json")),
    "artifact": {"id": artifact["id"], "name": artifact["name"], "size_in_bytes": len(archive), "sha256": ZIP_SHA,
                 "testzip_bad_member": None, "crc_all_members_passed": True, "entries": zip_entries},
    "raw_job_log_sha256": sha((SCRATCH / "job-144216022773.log").read_bytes()),
}
args.output.write_text(json.dumps(checks, ensure_ascii=False, indent=2) + "\n")
print(json.dumps({"passed": True, "tests": len(actual_top), "children": len(actual_children), "packages": len(packages), "source_files": len(verified_sources), "events": len(events), "zip_size": len(archive)}, ensure_ascii=False))

