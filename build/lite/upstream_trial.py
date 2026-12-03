#!/usr/bin/env python3
"""Preview a merge of committed Lite and upstream trees without a checkout."""
import argparse
import hashlib
import json
import os
import subprocess
import sys

from compat import ROOT, protected


def git(repo, *args, accepted=(0,)):
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True,
                            env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
    if result.returncode not in accepted:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(detail or f"git {args[0]} exited {result.returncode}")
    return result


def commit(repo, ref):
    return git(repo, "rev-parse", "--verify", "--end-of-options",
               f"{ref}^{{commit}}").stdout.decode("ascii").strip()


def fields(output):
    return output.decode("utf-8", "surrogateescape").removesuffix("\0").split("\0") if output else []


def changes(repo, start, end):
    result = git(repo, "diff", "--name-status", "--no-renames", "-z", start, end, "--")
    rows = fields(result.stdout)
    return dict(zip(rows[1::2], rows[::2], strict=True))


def inspect(repo, lite_ref, upstream_ref):
    lite = commit(repo, lite_ref)
    upstream = commit(repo, upstream_ref)
    lock = json.loads(git(repo, "show", f"{lite}:lite-upstream.json").stdout)
    pin = commit(repo, lock["commit"])
    for head in (lite, upstream):
        ancestry = git(repo, "merge-base", "--is-ancestor", pin, head, accepted=(0, 1))
        if ancestry.returncode:
            raise RuntimeError(f"{head} must descend from the pinned {pin}; check the ref and fetch its history")

    ours = changes(repo, pin, lite)
    theirs = changes(repo, pin, upstream)
    result = {
        "pinned_upstream": pin,
        "lite_commit": lite,
        "upstream_commit": upstream,
        "upstream_contract_changes": sorted(p for p in theirs if protected(p)),
        "upstream_other_changes": sorted(p for p in theirs if not protected(p)),
        "paths_changed_on_both_sides": sorted(ours.keys() & theirs.keys()),
    }
    merged = git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages",
                 "-z", lite, upstream, accepted=(0, 1))
    tree, *paths = fields(merged.stdout)
    if merged.returncode:
        return {**result, "status": "conflicts", "conflicting_paths": sorted(set(filter(None, paths)))}

    # Use the merged tree's actual bytes. Adjacent upstream edits can leave
    # a valid Git merge while changing the hash of a reviewed Lite patch.
    residual = changes(repo, upstream, tree)
    reviewed = lock.get("reviewed_changes", {})
    retained = []
    review = []
    for path in sorted(p for p in residual if protected(p)):
        status = residual[path]
        digest = None
        if status != "D":
            blob = git(repo, "cat-file", "blob", f"{tree}:{path}").stdout
            digest = hashlib.sha256(blob).hexdigest()
        prior = reviewed.get(path, {}).get("sha256")
        if status == "M" and prior is not None and digest == prior:
            retained.append(path)
        else:
            review.append({"path": path, "change": status, "candidate_sha256": digest,
                           "reviewed_sha256": prior})

    return {
        **result,
        "status": "clean",
        "candidate_tree": tree,
        "retained_reviewed_contract_paths": retained,
        "contract_paths_requiring_review": review,
        "local_contract_paths_matching_upstream": sorted(p for p in ours if protected(p) and p not in residual),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", help="a locally available upstream commit or ref")
    parser.add_argument("--lite-ref", default="HEAD", help="committed Lite snapshot to preview")
    args = parser.parse_args()
    try:
        print(json.dumps(inspect(ROOT, args.lite_ref, args.upstream), indent=2))
    except (RuntimeError, ValueError, KeyError) as error:
        print(f"could not preview upstream merge: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
