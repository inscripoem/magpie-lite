#!/usr/bin/env python3
"""Prepare Go overlays without changing Magpie's product source."""

import argparse
import hashlib
import json
from pathlib import Path
from shlex import quote


HERE = Path(__file__).resolve().parent


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"host.go changed at the expected anchor: {old[:70]!r}")
    return text.replace(old, new, 1)


def borrowed_host(original):
    text = replace_once(original, '''func (c *call) push(m message) bool {
\tc.h.mu.Lock()''', '''func (c *call) push(m message) bool {
\treturn c.pushWire(m, nil)
}

// pushWire completes all access to encoded before returning. The reader's
// next ReadSlice can overwrite it. Only the decoded payload enters the queue.
func (c *call) pushWire(m message, encoded []byte) bool {
\tc.h.mu.Lock()''')
    text = replace_once(text, '''\t\traw, err := base64.StdEncoding.DecodeString(m.Data)
''', '''\t\tvar raw []byte
\t\tvar err error
\t\tif encoded != nil {
\t\t\traw = make([]byte, base64.StdEncoding.DecodedLen(len(encoded)))
\t\t\tvar n int
\t\t\tn, err = decodeBorrowed(raw, encoded)
\t\t\traw = raw[:n]
\t\t} else {
\t\t\traw, err = base64.StdEncoding.DecodeString(m.Data)
\t\t}
''')
    text = replace_once(text, '''\t\t\tif m, ok := chunkFrame(line); ok {
\t\t\t\th.dispatch(m)
''', '''\t\t\tif m, encoded, ok := chunkFrameWire(line); ok {
\t\t\t\th.dispatchWire(m, encoded)
''')
    first = text.index("func chunkFrame(line")
    last = text.index("// readLine", first)
    parser = text[first:last]
    parser = replace_once(parser, '''func chunkFrame(line []byte) (message, bool) {''', '''func chunkFrame(line []byte) (message, bool) {
\tm, encoded, ok := chunkFrameWire(line)
\tm.Data = string(encoded)
\treturn m, ok
}

func chunkFrameWire(line []byte) (message, []byte, bool) {''')
    parser = parser.replace("return message{}, false", "return message{}, nil, false")
    parser = replace_once(parser, '''return message{ID: id, Event: "chunk", Data: string(data)}, true''',
                          '''return message{ID: id, Event: "chunk"}, data, true''')
    text = text[:first] + parser + text[last:]
    text = replace_once(text, '''\t\tline = append(line, part...)
\t\tif errors.Is(err, bufio.ErrBufferFull) {
\t\t\tcontinue
\t\t}
\t\treturn line, err''', '''\t\tif !errors.Is(err, bufio.ErrBufferFull) {
\t\t\tif line == nil {
\t\t\t\treturn part, err
\t\t\t}
\t\t\treturn append(line, part...), err
\t\t}
\t\tline = append(line, part...)''')
    text = replace_once(text, '''// errLineTooLong once max is passed.
func readLine''', '''// errLineTooLong once max is passed. The returned slice can borrow the
// reader's storage until the next read.
func readLine''')
    text = replace_once(text, '''func (h *host) dispatch(m message) {
\tif m.ID == 0 {''', '''func (h *host) dispatch(m message) {
\th.dispatchWire(m, nil)
}

func (h *host) dispatchWire(m message, encoded []byte) {
\tif m.ID == 0 {''')
    text = replace_once(text, "\t\t\tc.push(m)\n", "\t\t\tc.pushWire(m, encoded)\n")
    return text


GO_CODEC = '''
func decodeBorrowed(dst, src []byte) (int, error) {
\treturn base64.StdEncoding.Decode(dst, src)
}
'''


RUST_CODEC = '''
func rustDecodeBorrowed(dst, src []byte) int {
\tif len(src) == 0 || len(dst) == 0 {
\t\treturn -1
\t}
\treturn int(C.lite_decode_base64((*C.uchar)(unsafe.Pointer(&src[0])), C.size_t(len(src)),
\t\t(*C.uchar)(unsafe.Pointer(&dst[0])), C.size_t(len(dst))))
}

func decodeBorrowed(dst, src []byte) (int, error) {
\tif n := rustDecodeBorrowed(dst, src); n >= 0 {
\t\treturn n, nil
\t}
\treturn base64.StdEncoding.Decode(dst, src)
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Magpie repository root")
    parser.add_argument("work", type=Path, help="directory for the generated overlays and build artifacts")
    args = parser.parse_args()
    package = args.root.resolve() / "internal" / "plugin"
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    for name in ("codec", "diff", "link"):
        (work / f"{name}_test.go").write_bytes((HERE / "fixtures" / f"{name}_test.go.in").read_bytes())
    source = package / "host.go"
    original = source.read_text(encoding="utf-8")
    (work / "source.json").write_text(json.dumps({"source": str(source),
        "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}, indent=2) + "\n")
    borrowed = borrowed_host(original)
    rust = replace_once(borrowed, "package plugin\n", '''package plugin

/*
#include <stddef.h>
#cgo linux LDFLAGS: ''' + quote("-L" + str(work)) + ''' -llitecodec
ptrdiff_t lite_decode_base64(const unsigned char *src, size_t src_len, unsigned char *dst, size_t dst_len);
*/
import "C"
''')
    rust = replace_once(rust, '\t"time"\n', '\t"time"\n\t"unsafe"\n')
    for name, content in [("control", original), ("go", borrowed + GO_CODEC), ("rust", rust + RUST_CODEC)]:
        host = work / f"host-{name}.go"
        host.write_text(content)
        replacements = {str(source): str(host), str(package / "zz_lite_codec_test.go"): str(work / "codec_test.go")}
        if name != "control":
            replacements[str(package / "zz_lite_codec_diff_test.go")] = str(work / "diff_test.go")
        if name == "rust":
            replacements[str(package / "zz_lite_codec_link_test.go")] = str(work / "link_test.go")
        (work / f"{name}.json").write_text(json.dumps({"Replace": replacements}, indent=2) + "\n")


if __name__ == "__main__":
    main()
