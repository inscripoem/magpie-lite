#!/usr/bin/env python3
"""Verify frozen evidence and derive its component-only summary without running JS."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
EVIDENCE = ROOT / "evidence/final-2026-12-03"


def read(relative):
    return json.loads((EVIDENCE / relative).read_text())


def derive():
    build = read("build.json")
    memory = read("memory/result.json")
    assert memory["complete"] and len(memory["runs"]) == 9
    assert memory["gc"] == "no explicit GC"
    assert [(r["trial"], r["label"]) for r in memory["runs"]] == [
        (1, "bare"), (1, "runtime"), (1, "bun"),
        (2, "runtime"), (2, "bun"), (2, "bare"),
        (3, "bun"), (3, "bare"), (3, "runtime"),
    ]
    summary = {
        "scope": "Unequal-capability idle components only; not compatible hosts, application startup or a 30-request result",
        "units": "bytes; display MB uses 1,000,000 bytes",
        "observations": "three rotated rounds, five idle samples per process after capabilities marker; no explicit GC",
        "components": {},
    }
    for label in ("bare", "runtime", "bun"):
        runs = [r for r in memory["runs"] if r["label"] == label]
        assert len(runs) == 3 and {r["trial"] for r in runs} == {1, 2, 3}
        rounds = []
        for run in runs:
            assert run == read(f"memory/{run['trial']}-{label}.json")
            assert run["exit"] == 0 and run["stderr"] == ""
            assert run["binary_bytes"] == build["binaries"][label]["bytes"]
            assert run["binary_sha256"] == build["binaries"][label]["sha256"]
            values = run["observations"]
            assert len(values) == 5 and [v["index"] for v in values] == list(range(5))
            assert len({(v["identity"]["pid"], v["identity"]["birth"], v["image_device"], v["image_inode"]) for v in values}) == 1
            for v in values:
                assert v["identity"]["state"] != "Z" and v["threads"] > 0
                assert 0 < v["pss_bytes"] <= v["rss_bytes"] <= v["process_peak_rss_bytes"]
            rounds.append({
                "trial": run["trial"],
                "sampled_max_pss_bytes": max(v["pss_bytes"] for v in values),
                "sampled_max_rss_bytes": max(v["rss_bytes"] for v in values),
                "observed_process_vmhwm_bytes": max(v["process_peak_rss_bytes"] for v in values),
                "ready_ms": run["ready_ms"],
            })
        summary["components"][label] = {
            "binary_bytes": runs[0]["binary_bytes"],
            "binary_sha256": runs[0]["binary_sha256"],
            "rounds": rounds,
            "median_sampled_max_pss_bytes": median(r["sampled_max_pss_bytes"] for r in rounds),
            "max_sampled_pss_bytes": max(r["sampled_max_pss_bytes"] for r in rounds),
            "median_sampled_max_rss_bytes": median(r["sampled_max_rss_bytes"] for r in rounds),
            "max_sampled_rss_bytes": max(r["sampled_max_rss_bytes"] for r in rounds),
            "median_ready_ms": median(r["ready_ms"] for r in rounds),
        }
    for label, folder in [("bare", "functional-bare-final"), ("runtime", "functional-runtime")]:
        functional = read(f"{folder}/result.json")
        assert functional["complete"] and functional["boa_binary_sha256"] == build["binaries"][label]["sha256"]
        assert functional["bun_binary_sha256"] == build["binaries"]["bun"]["sha256"]
        cases = functional["boa_cases"]
        for name, missing in [("current-host", "node:async_hooks"), ("b6-host", "node:async_hooks"), ("b6-opens", "node:path"), ("b6-pi", "node:async_hooks")]:
            case = cases[name]
            assert case["parse"] == "accepted" and case["loading"]["state"] == "rejected"
            assert case["loading"]["error"]["message"] == f"TypeError: could not open file `{missing}`"
            assert case["link"] == "not_attempted" and case["execution"]["state"] == "not_attempted"
        fake = cases["b6-installed-fake"]
        assert fake["parse"] == "accepted" and fake["loading"]["state"] == "fulfilled" and fake["link"] == "accepted"
        assert fake["execution"]["state"] == "rejected" and fake["execution"]["error"]["message"] == "ReferenceError: process is not defined"
        pure = cases["pure-esm-promise"]
        assert pure["parse"] == "accepted" and pure["loading"]["state"] == "fulfilled" and pure["link"] == "accepted"
        assert pure["execution"]["state"] == "fulfilled" and pure["execution"]["default"] == "42"
        control = functional["bun_host"]
        assert control == read(f"{folder}/bun-host/result.json")
        assert control["passed"] and control["graceful_exit"] and control["vendor_requests"] == 1
        assert control["accounts"] == ["fakeco", "fakeco#2"] and len(control["models"]) == 4
        assert read(f"{folder}/bun-host/vendor.json") == [{"path": "/models", "authorization": ""}]
        assert (EVIDENCE / folder / "bun-host/stderr.log").read_text() == ""
        for name, case in cases.items():
            assert case["source_sha256"] == read("inputs.json")[name]["sha256"]
    web = read("web-fetch.json")
    assert web["complete"] and web["boa_sha256"] == build["binaries"]["runtime"]["sha256"]
    assert web["bun_sha256"] == build["binaries"]["bun"]["sha256"]
    assert web["boa"]["outcome"]["state"] == "fulfilled"
    response = web["boa"]["outcome"]["response"]
    assert response["status"] == web["bun"]["status"] == 200
    assert response["text"] == web["bun"]["text"] == web["body_utf8"]
    for api in ("getReaderType", "cloneType", "readableStreamType"):
        assert response[api] == "undefined" and web["bun"][api] == "function"
    assert response["bodyType"] == "undefined" and web["bun"]["bodyType"] == "object"
    assert web["vendor_requests"] == ["/body", "/body"]
    failed = read("failures/memory-failed.json")
    assert not failed["complete"] and failed["runs"] == []
    assert "FileNotFoundError" in (EVIDENCE / "failures/memory-failed.log").read_text()
    for rel, digest in build["source_sha256"].items():
        assert sha256((ROOT / rel).read_bytes()).hexdigest() == digest, rel
        assert (ROOT / rel).read_bytes() == (EVIDENCE / "measured-sources" / rel).read_bytes(), rel
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-summary", action="store_true")
    args = parser.parse_args()
    summary = derive()
    path = EVIDENCE / "summary.json"
    if args.write_summary:
        assert not path.exists(), "the frozen summary already exists"
        path.write_text(json.dumps(summary, indent=2) + "\n")
    else:
        assert json.loads(path.read_text()) == summary
        manifest = ROOT / "SHA256SUMS"
        assert manifest.is_file()
        listed = set()
        for line in manifest.read_text().splitlines():
            expected, name = line.split("  ", 1)
            target = ROOT / name
            assert target.resolve().is_relative_to(ROOT)
            assert sha256(target.read_bytes()).hexdigest() == expected, name
            listed.add(name)
        actual = {str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if p.is_file() and p != manifest}
        assert actual == listed, "the file set changed after freezing"
    print("Verified three rotated component rounds, raw source/binary identity, actual host failures, Bun controls and fetch boundary; no runtime was started.")


if __name__ == "__main__":
    main()
