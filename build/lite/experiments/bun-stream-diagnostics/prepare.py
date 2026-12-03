#!/usr/bin/env python3
"""Prepare a separate numeric diagnostic overlay over an exact reviewed host."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOSTS = {"3b4ded79b8a0debd63d8d8315062ea4bf8d4e62598d39f83334127d146b7e812": "portable socket",
         "aeca6e9a4a54407627cb679c3018a7af13f68e888ab8c41a6ab543dab9a4f0e5": "portable socket with catalog adapter"}


def digest(value):
    return sha256(value).hexdigest()


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError("the diagnostic overlay lost its unique source anchor: " + before[:80])
    return source.replace(before, after)


def overlay(source):
    source = replace(source, "async function fetchAs(id, record, key, params) {", """async function fetchAs(id, record, key, params) {
  const __diagHandle = __streamDiag.begin(id)
  record.__streamDiagHandle = __diagHandle""")
    source = replace(source, "    record.unconsumedBody = res.body", "    __streamDiag.response(__diagHandle)\n    record.unconsumedBody = res.body")
    head = '    await sendForFetch(record, { id, event: "head", status: res.status, headers: rh })'
    source = replace(source, head, "    __streamDiag.headBegin(__diagHandle)\n" + head + "\n    __streamDiag.headEnd(__diagHandle)")
    source = replace(source, '''    await sendForFetch(record, { id, error: { message: String(e?.message ?? e) } })
  }
}

// ---- the loop''', '''    await sendForFetch(record, { id, error: { message: String(e?.message ?? e) } })
  } finally {
    __streamDiag.end(__diagHandle)
  }
}

// ---- the loop''')
    source = replace(source, '''  } catch (e) {
    transitionFetch(record, "finishing")
    // a fetch hook''', '''  } catch (e) {
    __streamDiag.failed(__diagHandle)
    transitionFetch(record, "finishing")
    // a fetch hook''')
    source = replace(source, "async function uploadSocketResponse(id, record, permit, body) {", """async function uploadSocketResponse(id, record, permit, body) {
  const __diagHandle = record.__streamDiagHandle
  __streamDiag.socketBegin(__diagHandle)""")
    source = replace(source, "    for (let offset = 0; offset < data.byteLength;) {", "    for (let offset = 0, __diagLength = 0; offset < (__diagLength = data.byteLength);) {")
    source = replace(source, "      const sent = socket.write(data.subarray(offset))", """      __streamDiag.writeAttempt(__diagHandle, __diagLength - offset)
      const sent = socket.write(data.subarray(offset))
      __streamDiag.writeResult(__diagHandle, sent, __diagLength - offset)""")
    source = replace(source, "      if (offset < data.byteLength) await new Promise((resolve) => { wakeWriter = resolve })", """      if (offset < data.byteLength) {
        __streamDiag.waitBegin(__diagHandle)
        await new Promise((resolve) => { wakeWriter = resolve })
        __streamDiag.waitEnd(__diagHandle)
      }""")
    source = replace(source, "      drain() {\n        const wake = wakeWriter", "      drain() {\n        __streamDiag.drain(__diagHandle)\n        const wake = wakeWriter")
    source = replace(source, '''          ? Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength) : Buffer.from(chunk)
        if (!bytes.length) continue''', '''          ? Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength) : Buffer.from(chunk)
        const __diagChunkLength = bytes.length
        __streamDiag.chunk(__diagHandle, __diagChunkLength)
        if (!__diagChunkLength) continue''')
    source = replace(source, '''        fail(error)
        throw uploadError
      }
    }
    readingSource = false''', '''        fail(error)
        throw uploadError
      } finally {
        __streamDiag.release(__diagHandle)
      }
    }
    readingSource = false''')
    source = replace(source, '''  } finally {
    signal.removeEventListener("abort", onAbort)
    socket?.terminate()
  }
}

async function uploadResponse''', '''  } finally {
    __streamDiag.socketEnd(__diagHandle, confirmed, sourceFailed)
    signal.removeEventListener("abort", onAbort)
    socket?.terminate()
  }
}

async function uploadResponse''')
    return source


def prepare(host, out):
    original = host.read_bytes()
    name = HOSTS.get(digest(original))
    if name is None:
        raise ValueError("the input is not a reviewed synthetic socket host")
    if out.exists():
        raise ValueError("use a new output directory for this independent overlay")
    collector = (HERE / "collector.mjs").read_text().replace("export const ", "const ").replace("export function ", "function ")
    install = (HERE / "install.inc.js").read_text()
    modified = overlay(original.decode())
    source_id = digest(modified.encode() + collector.encode() + install.encode())
    install = replace(install, '"__STREAM_DIAG_BUILD_ID__"', json.dumps(source_id))
    prefix = 'import * as __streamDiagFs from "node:fs"\nimport * as __streamDiagPath from "node:path"\n' + collector + "\n" + install + "\n"
    if modified.count("await ") != original.decode().count("await "):
        raise ValueError("the overlay changed the number of existing await expressions")
    if modified.count("Buffer.from(") != original.decode().count("Buffer.from("):
        raise ValueError("the overlay changed a Buffer conversion")
    for expression in ("data.byteLength", "bytes.length", "chunk.buffer"):
        if modified.count(expression) != original.decode().count(expression):
            raise ValueError("the overlay changed an observed property-read count: " + expression)
    out.mkdir(parents=True, mode=0o700)
    (out / "control-host.js").write_bytes(original)
    (out / "diagnostic-host.js").write_text(prefix + modified)
    logs = out / "stream-diag"
    logs.mkdir(mode=0o700)
    (logs / ".stream-diag-fixture").write_text("magpie-lite-stream-diag-v1\n")
    manifest = {"format": 1, "source_profile": name, "source_id": source_id, "base_sha256": digest(original),
                "control_sha256": digest(original), "diagnostic_sha256": digest((prefix + modified).encode()),
                "source_sha256": {name: digest((HERE / name).read_bytes()) for name in ("prepare.py", "collector.mjs", "install.inc.js")},
                "await_token_occurrences": modified.count("await "), "diagnostic_directory": str(logs.resolve()),
                "instrumentation": "numeric-only scalar hooks; fixed preallocation; no added await/explicit GC/body read; output at process exit",
                "formal_overhead_measured": False}
    (out / "source-hashes.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.host.resolve(strict=True), args.out.resolve())))
