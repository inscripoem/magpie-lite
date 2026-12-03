#!/usr/bin/env python3
"""Build the paired stock-runtime CLI with exact functional and asset inputs."""
import argparse
from hashlib import file_digest
import json
import mmap
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--go", required=True, type=Path)
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--assets-sha256", required=True)
    parser.add_argument("--functional-lock", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.repo, args.go, args.assets, args.out = (path.resolve() for path in (args.repo, args.go, args.assets, args.out))
    if digest(args.assets) != args.assets_sha256:
        raise SystemExit("the verified frontend ZIP digest differs")
    version = subprocess.check_output([str(args.go), "version"], text=True).strip()
    if not version.startswith("go version go1.26.8 "):
        raise SystemExit("the measured build requires Go 1.26.8")
    args.out.mkdir(parents=True, exist_ok=False)
    generated = args.out / "generated"
    subprocess.run([sys.executable, "-B", str(HERE / "prepare.py"), "--repo", str(args.repo),
                    "--out", str(generated), "--go", str(args.go)], check=True)
    prior = json.loads(args.functional_lock.read_bytes())
    current = json.loads((generated / "source-lock.json").read_bytes())
    normalize = lambda rows: {Path(name).name: sha for name, sha in rows.items()}
    if normalize(prior["generated_sources"]) != normalize(current["generated_sources"]):
        raise SystemExit("the functional/race-checked Go source bytes changed")
    overlay = json.loads((generated / "overlay.json").read_bytes())
    overlay["Replace"][str(args.repo / "internal/gui/assets.zip")] = str(args.assets)
    save(args.out / "overlay.json", overlay)
    binary = args.out / "magpie"
    command = [str(args.go), "build", "-buildvcs=false", "-trimpath", "-tags", "nogui packedassets grpcnotrace",
               "-ldflags", "-s -w -X main.version=dev", "-overlay", str(args.out / "overlay.json"), "-o", str(binary), "."]
    caches = json.loads(subprocess.check_output([str(args.go), "env", "-json", "GOPATH", "GOMODCACHE", "GOCACHE"], text=True))
    manifest = {
        "base_commit": subprocess.check_output(["git", "-C", str(args.repo), "rev-parse", "HEAD"], text=True).strip(),
        "go_version": version, "go_executable_sha256": digest(args.go), "command": command,
        "assets": {"path": str(args.assets), "sha256": args.assets_sha256, "bytes": args.assets.stat().st_size},
        "functional_lock": {"path": str(args.functional_lock), "sha256": digest(args.functional_lock)},
        "generated_lock_sha256": digest(generated / "source-lock.json"),
        "functional_generated_sources_identical": True, "overlay": overlay,
        "overlay_sha256": digest(args.out / "overlay.json"), "pinned_caches": caches,
        "base_sources": {name: digest(args.repo / name) for name in [
            "internal/gateway/sse_bare.go", "internal/gateway/gateway.go", "internal/plugin/host.go",
            "internal/plugin/host.js", "build/lite/benchmark.py", "build/lite/benchmark_provider.mjs",
            "internal/plugin/testdata/fake/index.js", "lite-upstream.json"]},
    }
    temporary = args.out / "tmp"
    temporary.mkdir()
    with tempfile.TemporaryDirectory(prefix="lite-bare-cli-build-home-") as home:
        env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL") if key in os.environ}
        env.update(caches)
        env.update(HOME=home, GOENV="off", GOTOOLCHAIN="local", GOPROXY="off", GOFLAGS="-mod=readonly",
                   CGO_ENABLED="0", GOTMPDIR=str(temporary), GOMAXPROCS="4")
        with (args.out / "build.stdout").open("w") as stdout, (args.out / "build.stderr").open("w") as stderr:
            result = subprocess.run(command, cwd=args.repo, env=env, stdout=stdout, stderr=stderr)
    manifest["exit_code"] = result.returncode
    save(args.out / "build-source-lock.json", manifest)
    if result.returncode:
        raise SystemExit(result.returncode)
    with binary.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as image:
        offset = image.find(args.assets.read_bytes())
    if offset < 0:
        raise SystemExit("the actual CLI did not embed the verified frontend ZIP")
    manifest["binary"] = {"path": str(binary), "sha256": digest(binary), "bytes": binary.stat().st_size,
                          "verified_assets_offset": offset}
    save(args.out / "build-source-lock.json", manifest)
    print(json.dumps(manifest["binary"], indent=2))


if __name__ == "__main__":
    main()
