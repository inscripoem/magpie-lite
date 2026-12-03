#!/usr/bin/env python3
"""Replay frozen patches and export only the two materialized host files."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess


HOSTS = ("internal/plugin/host.go", "internal/plugin/host.js")
OUTPUTS = (*HOSTS, "internal/plugin/native_upload_probe.go")
PATCHES = ("build/lite/experiments/plugin-body-transport/transport.patch",
           "build/lite/experiments/plugin-socket-transport/carrier.patch",
           "build/lite/experiments/plugin-socket-transport/half-close.patch")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git(repo, *args, check=True):
    return subprocess.run(["git", *args], cwd=repo, check=check,
                          capture_output=True)


def replay(repo, record_path, out):
    before_bytes = record_path.read_bytes()
    before = json.loads(before_bytes)
    for key in ("lite_commit", "upstream_commit", "candidate_tree"):
        if not re.fullmatch("[0-9a-f]{40}", before[key]):
            raise ValueError(f"invalid frozen {key}")
    tree = before["candidate_tree"]
    if git(repo, "cat-file", "-t", tree).stdout.strip() != b"tree":
        raise ValueError("candidate object is not a tree")
    if tuple(item["path"] for item in before["patch_inputs"]) != PATCHES:
        raise ValueError("expected the frozen transport/carrier/half-close order")
    if any(item["source_commit"] != before["lite_commit"] for item in before["patch_inputs"]):
        raise ValueError("patch source commits differ from the frozen Lite commit")
    out.mkdir(parents=True, exist_ok=False)
    frozen = out / "frozen-patches"
    frozen.mkdir()
    for item in before["patch_inputs"]:
        patch = git(repo, "show", f"{item['source_commit']}:{item['path']}").stdout
        if digest(patch) != item["sha256"]:
            raise ValueError(f"frozen patch hash changed: {item['path']}")
        (frozen / Path(item["path"]).name).write_bytes(patch)

    report = copy.deepcopy(before)
    report["stages"] = []
    work = out / "candidate-worktree"
    git(repo, "worktree", "add", "--detach", "--no-checkout", str(work), before["lite_commit"])
    try:
        git(work, "read-tree", "--reset", tree)
        git(work, "checkout-index", "--force", "--", *HOSTS)
        report["worktree"] = str(work)
        report["index_tree_before_patches"] = git(work, "write-tree").stdout.decode().strip()
        if report["index_tree_before_patches"] != tree:
            raise ValueError("candidate index tree mismatch")
        base = {name: {"expected": value["expected"],
                       "actual": digest((work / name).read_bytes())}
                for name, value in before["original_strict_guard"].items()}
        if base != before["original_strict_guard"]:
            raise ValueError("candidate base hashes differ from the prior record")
        report["original_strict_guard"] = base
        report["original_strict_guard_matches"] = all(v["expected"] == v["actual"] for v in base.values())
        if report["original_strict_guard_matches"] != before["original_strict_guard_matches"]:
            raise ValueError("strict guard status differs from the prior record")
        for item, previous in zip(before["patch_inputs"], before["stages"], strict=True):
            patch = frozen / Path(item["path"]).name
            stats = git(work, "apply", "--numstat", str(patch)).stdout.decode().splitlines()
            touched = [line.split("\t", 2)[2] for line in stats]
            if not set(touched) <= set(OUTPUTS):
                raise ValueError("a frozen patch touches an unexpected path")
            checked = git(work, "apply", "--check", str(patch), check=False)
            if checked.returncode:
                raise ValueError(checked.stderr.decode())
            git(work, "apply", str(patch))
            stage = {"patch": item["path"], "patch_sha256": item["sha256"],
                     "context_check_exit_code": checked.returncode,
                     "stderr": checked.stderr.decode(), "applied": True,
                     "output_sha256": {name: digest((work / name).read_bytes()) for name in OUTPUTS}}
            if stage != previous:
                raise ValueError(f"stage status or output hashes changed: {item['path']}")
            report["stages"].append(stage)
        report["all_context_checks_passed"] = len(report["stages"]) == 3
        if report["all_context_checks_passed"] != before["all_context_checks_passed"]:
            raise ValueError("combined patch context status differs from the prior record")
        index_after = git(work, "write-tree").stdout.decode().strip()
        if index_after != tree:
            raise ValueError("patch replay changed the candidate index")
        export_args = ("diff", "--no-ext-diff", "--no-textconv", "--binary",
                       "--src-prefix=a/", "--dst-prefix=b/", "--", *HOSTS)
        exported = git(work, *export_args).stdout
        actual_paths = re.findall(rb"^diff --git a/(\S+) b/(\S+)$", exported, re.M)
        if actual_paths != [(name.encode(), name.encode()) for name in HOSTS]:
            raise ValueError("export contains missing or unexpected paths")
        if b"deleted file mode" in exported:
            raise ValueError("host export unexpectedly reports a deletion")
        if git(work, "diff", "--check", "--", *HOSTS, check=False).returncode:
            raise ValueError("host export contains whitespace errors")
        (out / "transport-result.diff").write_bytes(exported)
        report["export"] = {"command": ["git", *export_args], "paths": list(HOSTS),
                            "size_in_bytes": len(exported), "sha256": digest(exported),
                            "new_helper_excluded_from_diff": OUTPUTS[-1]}
        report["revalidation"] = {"previous_report_sha256": digest(before_bytes),
                                  "candidate_base_hashes_unchanged": True,
                                  "all_three_stage_statuses_and_hashes_unchanged": True,
                                  "index_tree_after_patches": index_after,
                                  "missing_unmaterialized_paths_excluded_from_export": True}
    finally:
        git(repo, "worktree", "remove", "--force", str(work))
    report["worktree_removed"] = True
    (out / "transport-apply.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["export"], indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--record", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="new scratch directory")
    args = parser.parse_args()
    replay(args.repo.resolve(), args.record.resolve(), args.out.resolve())


if __name__ == "__main__":
    main()
