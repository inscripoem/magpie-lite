#!/usr/bin/env python3
"""Recreate exact b6 Bun fixtures and the reviewed transport patch replay."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile


LITE = "a18a51d00b859ddc8712ead258d6037205fadf45"
UPSTREAM = "b6c843dbad7029f16d0d74a994b7c490b2299e10"
UPSTREAM_TREE = "5887893042235ec9ab2d9abc9e150eb46c96e9cc"
MERGED_TREE = "6f0aa4bee4e2f3fda5a9cf88dff017e752f931aa"
HOST = "internal/plugin/host.js"
GO_HOST = "internal/plugin/host.go"
TRIAL_ID = {"lite_commit": LITE, "upstream_commit": UPSTREAM, "candidate_tree": MERGED_TREE}
STOCK = {
    "host.js": (HOST, "126add51950508571124cd1b410c1bae4d4bb46f8b7a5e65b73126b70529befc"),
    "opens.js": ("internal/plugin/opens.js", "7457bb2fb573fed3ee1afe203ac41f591c6f4abf6d1217c9dcc02579d2136a37"),
    "pi.js": ("internal/plugin/pi.js", "f1950b4832339c86282d7267d919dd5625c38f9d31ac5facad3f495b6f2053c8"),
    "fake/index.js": ("internal/plugin/testdata/fake/index.js", "0b8f0cb85b2f512da255797f02a0fb64a06fe839920e157120c083fa4b7a9d55"),
}
PATCHES = (
    ("transport", "plugin-body-transport/transport.patch", "009b3ad3ec8169483366b28932fbde2f320d43f8ca1009e0776b357866c7dc41"),
    ("socket", "plugin-socket-transport/carrier.patch", "f2893efc35812282eba1c757fbb20c6cfee34098ff55ae523a526722220e488c"),
    ("half-close", "plugin-socket-transport/half-close.patch", "4b51f45e997e9e671068eda64dbb63e6894aeeeea2ca00b6c2aa98ec4f3970fa"),
)
CATALOG = "internal/catalog/bundled/api.json.gz"
CATALOG_GZIP_SHA = "c15852eee5361ba0e9729aef952fa41df79c7230759a1a4eb2dce8126bcd5884"
CATALOG_SHA = "39bc367138d954d64ee61dafa3d591a8a7d638a28a84f58b9e160b1bd9da4f91"


def check(condition, message):
    if not condition:
        raise SystemExit(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    repo, out = args.repo.resolve(strict=True), args.out.resolve()
    check(not out.exists(), f"output already exists at {out}")
    check(git(repo, "rev-parse", f"{UPSTREAM}^{{tree}}").decode().strip() == UPSTREAM_TREE,
          "pure upstream tree differs")
    check(git(repo, "merge-tree", "--write-tree", LITE, UPSTREAM).decode().strip() == MERGED_TREE,
          "actual upstream merge tree differs")

    checks = repo / "docs/checks/2026-12-03"
    trial_path = checks / "upstream-trial-b6c843db.json"
    archive_path = checks / "upstream-transport-apply-b6c843db.json"
    trial = json.loads(trial_path.read_bytes())
    archive = json.loads(archive_path.read_bytes())
    check(trial["status"] == "clean" and all(trial[key] == value for key, value in TRIAL_ID.items()),
          "archived merge trial differs")
    check(all(archive[key] == value for key, value in TRIAL_ID.items()), "archived transport trial differs")
    experiments = repo / "build/lite/experiments"
    replay = subprocess.check_output(["python3", "-B", str(experiments / "plugin-socket-transport/check_trial.py"),
                                      str(repo), str(trial_path)])
    check(json.loads(replay) == archive, "transport replay differs from the archived exact hashes")

    with tempfile.TemporaryDirectory(prefix=".b6-runtime-", dir=out.parent) as directory:
        work = Path(directory)
        snapshot = work / "snapshot"
        scratch = work / "apply"
        for name, (source, expected) in STOCK.items():
            stock = git(repo, "show", f"{UPSTREAM}:{source}")
            check(sha(stock) == expected, f"pure upstream hash drift in {source}")
            check(stock == git(repo, "show", f"{MERGED_TREE}:{source}"), f"merged fixture drift in {source}")
            target = snapshot / "stock" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(stock)
        catalog = git(repo, "show", f"{UPSTREAM}:{CATALOG}")
        check(sha(catalog) == CATALOG_GZIP_SHA, "embedded source catalog drift")
        catalog = gzip.decompress(catalog)
        check(sha(catalog) == CATALOG_SHA, "decompressed catalog drift")
        (snapshot / "stock/catalog.json").write_bytes(catalog)

        for name, hashes in archive["base"].items():
            original = git(repo, "show", f"{MERGED_TREE}:{name}")
            check(sha(original) == hashes["actual"], f"merged source drift in {name}")
            target = scratch / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(original)
        patch_hashes = {}
        for (label, relative, expected), stage in zip(PATCHES, archive["stages"], strict=True):
            patch = experiments / relative
            check(patch.name == stage["patch"] and stage["applies"], f"archived stage differs for {label}")
            check(sha(patch.read_bytes()) == expected, f"patch hash drift in {relative}")
            patch_hashes[relative] = expected
            subprocess.run(["git", "apply", "--no-index", str(patch)], cwd=scratch, check=True)
            for name, hashes in stage["files"].items():
                check(sha((scratch / name).read_bytes()) == hashes["actual"],
                      f"{label} output hash drift in {name}")
            target = snapshot / label / "host.js"
            target.parent.mkdir()
            target.write_bytes((scratch / HOST).read_bytes())
        files = {p.relative_to(snapshot).as_posix(): {"sha256": sha(p.read_bytes()), "bytes": p.stat().st_size}
                 for p in sorted(snapshot.rglob("*")) if p.is_file()}
        manifest = {**TRIAL_ID, "pure_upstream_tree": UPSTREAM_TREE,
                    "pure_upstream_go_host_sha256": sha(git(repo, "show", f"{UPSTREAM}:{GO_HOST}")),
                    "archived_merge_trial_sha256": sha(trial_path.read_bytes()),
                    "archived_transport_replay_sha256": sha(archive_path.read_bytes()),
                    "patch_sha256": patch_hashes, "files": files}
        (snapshot / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        snapshot.rename(out)
    print(out / "manifest.json")


if __name__ == "__main__":
    main()
