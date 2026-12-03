#!/usr/bin/env python3
"""Prepare an opt-in, exact-source Go+Bun catalog-index trial without editing the checkout."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
LOCK = {
    "internal/catalog/bundled.go": "e0998c0964d1108cf7fc0d659efc9e1e0e7a407e20d85fbeb928110b3d06b62f",
    "internal/catalog/catalog.go": "9a6ac7586a832a20968137d770d123d25280c8541fd88bb49e58116c980b7533",
    "internal/plugin/host.go": "56b77bff4cbc9558ee9a3306dd820b93f27e1006ff2314f9c7be336eac54bc39",
    "internal/plugin/host.js": "4c085e3d048aec12e2355ab3ef209105d11fd77cd87eb10297b5663e3e0d2420",
}
RENAME = {
    "Member": "bunIndexMember",
    "Manifest": "bunIndexManifest",
    "magic": "bunIndexMagic",
    "prefix": "bunIndexPrefix",
    "maxCatalog": "bunIndexMaxCatalog",
    "maxManifest": "bunIndexMaxManifest",
    "maxProviders": "bunIndexMaxProviders",
    "errUnsupported": "errUnsupportedBunIndex",
    "whitespace": "bunIndexWhitespace",
    "quotedEnd": "bunIndexQuotedEnd",
    "valueEnd": "bunIndexValueEnd",
    "members": "bunIndexMembers",
    "ReadManifest": "readBunIndexManifest",
    "isCurrent": "isCurrentBunIndex",
    "indexReadFlags": "bunIndexReadFlags",
    "Publish": "publishBunIndexFile",
    "readSnapshot": "readBunIndexTestSnapshot",
}


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise SystemExit("overlay anchor changed: " + old)
    return text.replace(old, new)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def named(text):
    pattern = re.compile(r"\b(" + "|".join(RENAME) + r")\b")
    # Preserve JSON field names and literal test inputs while renaming Go
    # package identifiers to avoid touching existing helpers.
    parts = re.split(r'''(`[^`]*`|"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])')''', text)
    for i in range(0, len(parts), 2):
        parts[i] = pattern.sub(lambda match: RENAME[match[0]], parts[i])
    return "".join(parts).replace("package sidecar", "package catalog", 1)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("repo", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--writer", type=Path, default=HERE / "writer")
    p.add_argument("--gofmt", type=Path)
    a = p.parse_args()
    repo, out = a.repo.resolve(), a.out.resolve()
    source = {}
    for rel, approved in LOCK.items():
        data = (repo / rel).read_bytes()
        if sha(data) != approved:
            raise SystemExit(f"base source drift in {rel}")
        source[rel] = data.decode("utf-8")

    bundled = "internal/catalog/bundled.go"
    source[bundled] = replace_once(
        source[bundled],
        '\t\treturn\n\t}\n\tif had {\n\t\t// an older catalog',
        '\t\treturn\n\t}\n\tpublishPluginCatalogIndex(b, "seed")\n\tif had {\n\t\t// an older catalog',
    )
    catalog = "internal/catalog/catalog.go"
    source[catalog] = replace_once(
        source[catalog],
        '\t// the lab catalog beside it is best effort:',
        '\tif ctx.Err() == nil {\n\t\tpublishPluginCatalogIndex(b, "sync")\n\t}\n'
        '\t// the lab catalog beside it is best effort:',
    )
    go_host = "internal/plugin/host.go"
    source[go_host] = replace_once(
        source[go_host],
        "\tcmd.Env = hostEnv(cmd.Env)\n\tin, err := cmd.StdinPipe()",
        "\tcmd.Env = hostEnv(cmd.Env)\n"
        "\tif index := catalog.PluginCatalogIndexPath(); index != \"\" {\n"
        "\t\tcmd.Env = append(cmd.Env, \"MAGPIE_LITE_CATALOG_INDEX_PATH=\"+index,\n"
        "\t\t\t\"MAGPIE_LITE_CATALOG_INDEX_LIVE=\"+catalog.CachePath())\n"
        "\t}\n\tin, err := cmd.StdinPipe()",
    )
    js = "internal/plugin/host.js"
    reader = (HERE / "reader.inc.js").read_text(encoding="utf-8")
    source[js] = replace_once(source[js], "let modelsDev\nlet modelsDevMtime", reader + "\nlet modelsDev\nlet modelsDevMtime")
    source[js] = replace_once(source[js], "const md = readJSON(modelsDevPath)",
                              "const md = readMdevIndex(modelsDevPath) ?? readJSON(modelsDevPath)")
    source[js] = replace_once(source[js], "          modelsDev = md\n          modelsDevMtime = mtime",
                              "          closeMdevIndex(modelsDev)\n          modelsDev = md\n          modelsDevMtime = mtime")
    source[js] = replace_once(source[js], "  const md = mdev()\n  const gen = genOf(key)",
                              "  const md = mdevToken(mdev())\n  const gen = genOf(key)")
    source[js] = replace_once(source[js], "{ gen, md: mdev(), info: p }", "{ gen, md: mdevToken(mdev()), info: p }")
    added = {
        "internal/catalog/bun_index.go": named((a.writer / "index.go").read_text(encoding="utf-8")),
        "internal/catalog/bun_index_hooks.go": (HERE / "writer-hooks.go.txt").read_text(encoding="utf-8"),
        "internal/catalog/bun_index_overlay_test.go": named(
            (a.writer / "index_test.go").read_text(encoding="utf-8")
        ).replace("func Test", "func TestLiteBunIndex"),
    }
    for filename in ("open_unix.go", "open_other.go", "cutoff_linux_test.go"):
        added["internal/catalog/bun_index_" + filename] = named(
            (a.writer / filename).read_text(encoding="utf-8")
        ).replace("func Test", "func TestLiteBunIndex")
    if any((repo / name).exists() for name in added):
        raise SystemExit("one of the new overlay source paths already exists")
    source.update(added)
    out.mkdir()
    replacements = {}
    hashes = {}
    for rel, text in source.items():
        dest = out / "source" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = text.encode("utf-8")
        if a.gofmt is not None and rel.endswith(".go"):
            payload = subprocess.check_output([str(a.gofmt)], input=payload)
        dest.write_bytes(payload)
        replacements[str(repo / rel)] = str(dest)
        hashes[rel] = sha(payload)
    (out / "overlay.json").write_text(json.dumps({"Replace": replacements}, indent=2) + "\n", encoding="utf-8")
    (out / "source-hashes.json").write_text(json.dumps({"approved": LOCK, "generated": hashes}, indent=2) + "\n",
                                          encoding="utf-8")
    shutil.copyfile(HERE / "reader.inc.js", out / "reader.inc.js")
    print(out / "overlay.json")


if __name__ == "__main__":
    main()
