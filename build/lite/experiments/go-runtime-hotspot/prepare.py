#!/usr/bin/env python3
"""Generate an exact overlay for one bounded bare-error output-buffer trial."""
import argparse
import difflib
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
SOURCE = "internal/gateway/sse_bare.go"
SOURCE_SHA256 = "593eb7d2ba1287018a6b55d92a06a3af2583e37e702c94fffca958691c11a607"


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("review the changed source anchor before rebasing")
    return source.replace(old, new)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--go", type=Path, required=True)
    args = parser.parse_args()
    repo, out = args.repo.resolve(), args.out.resolve()
    raw = (repo / SOURCE).read_bytes()
    if sha256(raw).hexdigest() != SOURCE_SHA256:
        raise SystemExit("sse_bare.go changed; review its reader semantics before rebasing")
    out.mkdir(parents=True, exist_ok=False)
    source = raw.decode()
    candidate = replace_once(source,
        "return &bareErrorReader{r: r, blank: true}",
        "return &bareErrorReader{r: r, blank: true, reuse: liteBareOutputReuse}")
    candidate = replace_once(candidate,
        "type bareErrorReader struct {\n",
        "type bareErrorReader struct {\n\treuse bool // fixture choice, fixed at construction\n\tsent int // output bytes already copied to the caller\n")
    original_tail = """\tn := copy(p, b.out)
\tb.out = b.out[n:]
\tif len(b.out) == 0 {
\t\tb.out = nil
\t}
\treturn n, nil
"""
    candidate_tail = """\tif !b.reuse {
\t\tn := copy(p, b.out)
\t\tb.out = b.out[n:]
\t\tif len(b.out) == 0 {
\t\t\tb.out = nil
\t\t}
\t\treturn n, nil
\t}
\tn := copy(p, b.out[b.sent:])
\tb.sent += n
\tif b.sent == len(b.out) {
\t\tb.sent = 0
\t\tif cap(b.out) <= 64<<10 {
\t\t\tb.out = b.out[:0]
\t\t} else {
\t\t\tb.out = nil
\t\t}
\t}
\treturn n, nil
"""
    candidate = replace_once(candidate, original_tail, candidate_tail)
    production = replace_once(source, "type bareErrorReader struct {\n",
                              "type bareErrorReader struct {\n\tsent int // output bytes already copied to the caller\n")
    production_tail = candidate_tail[candidate_tail.index("\tn := copy(p, b.out[b.sent:])"):]
    production = replace_once(production, original_tail, production_tail)
    production_path = out / "production-sse_bare.go.txt"
    production_path.write_text(production)
    subprocess.run([str(args.go.parent / "gofmt"), "-w", str(production_path)], check=True)
    (out / "production.patch").write_text("".join(difflib.unified_diff(
        source.splitlines(keepends=True), production_path.read_text().splitlines(keepends=True),
        fromfile="a/" + SOURCE, tofile="b/" + SOURCE)))
    renamed = source
    for before, after in {
        "bareErrors": "liteBarePinnedErrors", "bareErrorReader": "liteBarePinnedReader",
        "bareLimit": "liteBarePinnedLimit", "mayBeBare": "liteBarePinnedMayBeBare",
        "sseField": "liteBarePinnedSSEField", "bareError": "liteBarePinnedError",
    }.items():
        renamed = re.sub(r"\b" + before + r"\b", after, renamed)
    files = {
        SOURCE: candidate,
        "internal/gateway/lite_bare_output_fixture.go": (HERE / "fixture.go.tmpl").read_text(),
        "internal/gateway/lite_bare_output_contract_test.go": (HERE / "contract_test.go.tmpl").read_text(),
        "internal/gateway/lite_bare_output_pinned_test.go": renamed,
    }
    replacements = {}
    for name, content in files.items():
        if name != SOURCE and (repo / name).exists():
            raise SystemExit("virtual source already exists in the repository: " + name)
        target = out / "source" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        subprocess.run([str(args.go.parent / "gofmt"), "-w", str(target)], check=True)
        replacements[str(repo / name)] = str(target)
    (out / "overlay.json").write_text(json.dumps({"Replace": replacements}, indent=2) + "\n")
    manifest = {
        "original_source": {SOURCE: SOURCE_SHA256},
        "generated_sources": {name: sha256(Path(target).read_bytes()).hexdigest()
                              for name, target in replacements.items()},
        "generator_sources": {name: sha256((HERE / name).read_bytes()).hexdigest()
                              for name in ("prepare.py", "fixture.go.tmpl", "contract_test.go.tmpl")},
        "change": "Only the output-buffer consumption path reuses capacity up to 64 KiB; input copying and bare-JSON classification remain original.",
    }
    (out / "source-lock.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(out / "overlay.json")


if __name__ == "__main__":
    main()
