#!/usr/bin/env python3
"""Prepare only the frozen candidate's isolated transport source trial.

This does not authorize a source-lock update or establish behavior compatibility.
It reads immutable Git objects, uses no worktree/index, and never runs Go or Bun.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess


HERE = Path(__file__).resolve().parent
ADDED = "internal/plugin/native_upload_probe.go"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked(data, expected, label):
    actual = digest(data)
    if actual != expected:
        raise RuntimeError(f"{label}: expected {expected}, got {actual}")
    return data


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def block(data, name, language):
    """A textual preservation check, not a parser or a semantic proof."""
    prefix = rb"func (?:\([^\n]*\) )?" if language == "go" else rb"(?:async )?function "
    found = list(re.finditer(rb"^" + prefix + re.escape(name.encode()) + rb"\(", data, re.M))
    if len(found) != 1:
        raise RuntimeError(f"expected one {language} function declaration: {name}")
    start = found[0].start()
    end = data.find(b"\n}\n", start)
    if end < 0:
        raise RuntimeError(f"missing textual function boundary: {name}")
    return data[start:end + 3]


def compare_files(root, expected):
    return {name: {"expected": value, "actual": digest((root / name).read_bytes())}
            for name, value in expected.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="Git repository retaining frozen objects")
    parser.add_argument("--out", type=Path, required=True, help="A new directory outside the Git repository")
    parser.add_argument("--candidate-root", type=Path, help="Optional clean checkout of the exact candidate tree; only then emit a Go overlay")
    args = parser.parse_args()
    repo, out = args.repo.resolve(), args.out.resolve()
    lock = json.loads((HERE / "source-lock.proposal.json").read_text())
    tree, base = lock["candidate_tree"], lock["lite_base"]
    if out.exists() or out == repo or repo in out.parents:
        parser.error("--out must be new and outside the repository")
    if git(repo, "cat-file", "-t", tree).strip() != b"tree":
        parser.error("candidate object is not the frozen tree")
    original = {}
    for name, expected in lock["candidate_inputs"].items():
        original[name] = checked(git(repo, "show", f"{tree}:{name}"), expected, f"candidate {name}")
    if subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{tree}:{ADDED}"],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        parser.error("the candidate already contains the probe helper")
    target = args.candidate_root.resolve() if args.candidate_root else None
    if target:
        if git(target, "rev-parse", "HEAD^{tree}").decode().strip() != tree:
            parser.error("--candidate-root does not have the frozen candidate tree")
        if git(target, "status", "--porcelain", "--untracked-files=all").strip():
            parser.error("--candidate-root must be clean before preparing the overlay")
        for name, expected in lock["candidate_inputs"].items():
            checked((target / name).read_bytes(), expected, f"checkout {name}")
    patches = []
    for stage in lock["stages"]:
        data = checked(git(repo, "show", f"{base}:{stage['patch']}"), stage["patch_sha256"], stage["patch"])
        patches.append((stage, data))
    out.mkdir(parents=True)
    source = out / "source"
    for name, data in original.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    report = {"status": "source_only_in_progress", "behavior_executed": False,
              "lite_base": base, "upstream": lock["upstream"], "candidate_tree": tree,
              "old_body_guard": compare_files(source, lock["old_body_inputs"]), "stages": []}
    report_path = out / "source-check.json"

    def save():
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    save()
    old_names = ("carrier_inputs", "carrier_outputs", "graceful_error_outputs")
    for index, (stage, data) in enumerate(patches):
        check = subprocess.run(["git", "apply", "--no-index", "--check", "-"], cwd=source,
                               input=data, capture_output=True)
        entry = {"patch": stage["patch"], "patch_source_commit": base,
                 "patch_sha256": digest(data), "context_check_exit_code": check.returncode,
                 "context_stderr": check.stderr.decode(), "applied": False}
        report["stages"].append(entry)
        save()
        check.check_returncode()
        subprocess.run(["git", "apply", "--no-index", "-"], cwd=source, input=data, check=True)
        entry["applied"] = True
        entry["candidate_outputs"] = compare_files(source, stage["expected_outputs"])
        entry["old_socket_guard"] = compare_files(source, lock["old_socket_stage_guards"][old_names[index]])
        save()
        for name, expected in stage["expected_outputs"].items():
            checked((source / name).read_bytes(), expected, f"after {stage['patch']}: {name}")
    preserved = []
    for language in ("go", "js"):
        name = f"internal/plugin/host.{language}"
        final = (source / name).read_bytes()
        for function in lock[f"unchanged_{language}_functions"]:
            before, after = block(original[name], function, language), block(final, function, language)
            if before != after:
                raise RuntimeError(f"protected function changed: {function}")
            preserved.append({"path": name, "function": function, "sha256": digest(before)})
    report["textually_unchanged_contract_functions"] = preserved
    tools = out / "tools"
    tools.mkdir()
    for name, expected in lock["old_socket_stage_guards"]["helper_inputs"].items():
        data = git(repo, "show", f"{base}:build/lite/experiments/plugin-body-transport/{name}")
        (tools / name).write_bytes(checked(data, expected, f"helper input {name}"))
    helper = lock["helper_patch"]
    patch = checked(git(repo, "show", f"{base}:{helper['path']}"), helper["sha256"], helper["path"])
    subprocess.run(["git", "apply", "--no-index", "--check", "-"], cwd=tools, input=patch, check=True)
    subprocess.run(["git", "apply", "--no-index", "-"], cwd=tools, input=patch, check=True)
    for name, expected in helper["expected_outputs"].items():
        checked((tools / name).read_bytes(), expected, f"helper output {name}")
    report["helper_patch"] = {"path": helper["path"], "patch_sha256": digest(patch),
                              "outputs": compare_files(tools, helper["expected_outputs"])}
    report["status"] = "source_only_passed_pending_behavior_review"
    report["interpretation"] = "Exact frozen sources and patch outputs only; old strict guards remain unchanged and mismatched. No behavior compatibility or resource verdict."
    if target:
        overlay = {str(target / name): str(source / name) for name in (*original, ADDED)}
        (out / "overlay.json").write_text(json.dumps({"Replace": overlay}, indent=2) + "\n")
        report["overlay_candidate_root"] = str(target)
        (tools / "checkout-path.txt").write_text(str(target) + "\n")
    save()
    print(report_path)


if __name__ == "__main__":
    main()
