#!/usr/bin/env python3
"""Prepare only the pinned synthetic Rust/Bun benchmark's staged host."""
import argparse
import hashlib
import json
from pathlib import Path

HOST_SHA = "aeca6e9a4a54407627cb679c3018a7af13f68e888ab8c41a6ab543dab9a4f0e5"
BASE_SHA = "3b4ded79b8a0debd63d8d8315062ea4bf8d4e62598d39f83334127d146b7e812"
LAUNCHER_SHA = "cb2b37125c3fc8606183e648f9f9c2f6b42dff884ed006168ce3b3119e34561c"
MANIFEST_SHA = "f8450d59d9b758d6637e4640ce6e4fc6c57dcd24122e222fe777133254012aea"
CATALOG_SHA = "39bc367138d954d64ee61dafa3d591a8a7d638a28a84f58b9e160b1bd9da4f91"
BUN_SHA = "a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c"

PRIVATE_VIEWS = """const uploadBuffer = Buffer
const uploadBufferFrom = Buffer.from
const uploadBufferSubarray = Buffer.prototype.subarray
const uploadArrayBufferIsView = ArrayBuffer.isView
const uploadUint8Prototype = Uint8Array.prototype
const uploadGetPrototype = Object.getPrototypeOf
const uploadTypedGetter = Function.call.bind(Object.prototype.__lookupGetter__)
const uploadViewBuffer = uploadTypedGetter(uploadUint8Prototype, "buffer")
const uploadViewOffset = uploadTypedGetter(uploadUint8Prototype, "byteOffset")
const uploadViewLength = uploadTypedGetter(uploadUint8Prototype, "byteLength")
const uploadBufferByteLength = uploadTypedGetter(Buffer.prototype, "byteLength")
const uploadBufferLength = uploadTypedGetter(Buffer.prototype, "length")

function canWriteUploadView(chunk) {
  return Buffer === uploadBuffer && Buffer.from === uploadBufferFrom &&
    Buffer.prototype.subarray === uploadBufferSubarray && ArrayBuffer.isView === uploadArrayBufferIsView &&
    uploadGetPrototype(chunk) === uploadUint8Prototype &&
    uploadTypedGetter(chunk, "buffer") === uploadViewBuffer &&
    uploadTypedGetter(chunk, "byteOffset") === uploadViewOffset &&
    uploadTypedGetter(chunk, "byteLength") === uploadViewLength &&
    uploadTypedGetter(Buffer.prototype, "byteLength") === uploadBufferByteLength &&
    uploadTypedGetter(Buffer.prototype, "length") === uploadBufferLength
}

"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require_bytes(path, expected):
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError(f"input SHA-256 differs: {path}")
    return data


def replace_once(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"expected one source anchor: {before!r}")
    return source.replace(before, after)


def views(source):
    marker = "// Synthetic experiment only. The same Go permit"
    source = replace_once(source, marker, PRIVATE_VIEWS + marker)
    source = replace_once(source, "  const writeAll = async (data) => {",
                          "  const writeAll = async (data, direct = false) => {")
    source = replace_once(source, "      const sent = socket.write(data.subarray(offset))",
                          """      // The native synchronous writer already sees the view's byte range.
      // Avoid creating its ArrayBuffer and another view per retry.
      const sent = direct ? socket.write(data, offset, data.byteLength - offset)
        : socket.write(data.subarray(offset))""")
    before = """        const bytes = Buffer.isBuffer(chunk) ? chunk : ArrayBuffer.isView(chunk)
          ? Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength) : Buffer.from(chunk)
        if (!bytes.length) continue
        await writeAll(Buffer.from(bytes.length.toString(16) + "\\r\\n"))
        await writeAll(bytes)"""
    after = """        const buffer = Buffer.isBuffer(chunk)
        const view = !buffer && ArrayBuffer.isView(chunk)
        const direct = view && canWriteUploadView(chunk)
        const bytes = buffer || direct ? chunk : view
          ? Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength) : Buffer.from(chunk)
        const length = direct ? bytes.byteLength : bytes.length
        if (!length) continue
        await writeAll(Buffer.from(length.toString(16) + "\\r\\n"))
        await writeAll(bytes, direct)"""
    return replace_once(source, before, after)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("adapter", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    source = require_bytes(args.adapter / "host.js", HOST_SHA).decode()
    launcher = require_bytes(args.adapter / "fixture-bun", LAUNCHER_SHA)
    manifest = require_bytes(args.adapter / "manifest.json", MANIFEST_SHA)
    catalog_name = f"{CATALOG_SHA}.catalog.json"
    catalog = require_bytes(args.adapter / catalog_name, CATALOG_SHA)
    config = json.loads((args.adapter / "config.json").read_bytes())
    if config != dict(bun=config["bun"], hostSha256=BASE_SHA, patchedSha256=HOST_SHA,
                      manifestSha256=MANIFEST_SHA):
        raise ValueError("adapter config differs")
    with Path(config["bun"]).open("rb") as bun:
        if hashlib.file_digest(bun, "sha256").hexdigest() != BUN_SHA:
            raise ValueError("Bun executable differs")

    for name, patched in (("control", source), ("views", views(source))):
        dest = args.out / name
        dest.mkdir(mode=0o700, parents=True)
        host = patched.encode()
        (dest / "host.js").write_bytes(host)
        (dest / "manifest.json").write_bytes(manifest)
        (dest / catalog_name).write_bytes(catalog)
        (dest / "fixture-bun").write_bytes(launcher)
        (dest / "fixture-bun").chmod(0o700)
        (dest / "config.json").write_text(json.dumps(
            {**config, "patchedSha256": digest(host)}, indent=2) + "\n")
        print(f"{name} {digest(host)}")


if __name__ == "__main__":
    main()
