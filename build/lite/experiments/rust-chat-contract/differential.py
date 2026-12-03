#!/usr/bin/env python3
"""Compare the Go and Rust callers of the same real Bun provider fixtures."""
import argparse
from contextlib import contextmanager
import hashlib
import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading


HEADERS = ("content-type", "request-id", "x-request-id", "cache-control", "x-accel-buffering",
           "retry-after", "x-ratelimit-remaining-requests", "set-cookie", "x-vendor-fixture")
SAMPLE = "你好 – مرحبًا – café 🪶"
MODEL = "vendor-model-revision-2026-12"
USAGE = {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15,
         "prompt_tokens_details": {"cached_tokens": 4}}
CALL = {"id": "call_fixture", "type": "function",
        "function": {"name": "lookup", "arguments": '{"city":"杭州","note":"قهوة"}'}}
ERROR = {"error": {"type": "invalid_request_error", "message": "fixture rejected this input",
                   "param": "messages", "code": "fixture_rejected"}}
CASES = {"sse-tools": (1, True, 201), "sse-again": (0, True, 200),
         "json-default": (0, None, 200), "json-false": (1, False, 201),
         "vendor-reject": (1, True, 422), "vendor-wrong-mode": (1, False, 200)}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def make_reply(case, status, upstream_stream):
    if status >= 400:
        return "application/json; charset=utf-8", compact(ERROR)
    identity = {"id": "fixture-chat", "model": MODEL, "created": 1796306380}
    if not upstream_stream or case == "vendor-wrong-mode":
        reply = {**identity, "object": "chat.completion", "choices": [{"index": 0, "finish_reason": "tool_calls",
                 "message": {"role": "assistant", "content": SAMPLE, "tool_calls": [CALL]}}], "usage": USAGE}
        return "application/json; charset=utf-8", compact(reply)
    copy = {**identity, "object": "chat.completion.chunk"}
    first = {"role": "assistant", "content": SAMPLE, "tool_calls": [{"index": 0, "id": CALL["id"], "type": "function",
             "function": {"name": "lookup", "arguments": '{"city":"杭'}}]}
    second = {"tool_calls": [{"index": 0, "function": {"arguments": '州","note":"قهوة"}'}}]}
    events = [{**copy, "choices": [{"index": 0, "delta": delta, "finish_reason": stop}]}
              for delta, stop in ((first, None), (second, None), ({}, "tool_calls"))]
    events.append({**copy, "choices": [], "usage": USAGE})
    return "text/event-stream; charset=utf-8", b"".join(b"data: " + compact(x) + b"\n\n" for x in events) + b"data: [DONE]\n\n"


def fixtures(config, bench):
    config.mkdir(parents=True)
    keys = dict(zip(("fakeco", "fakeco#second", "fakeco#third"), bench.FAKE_KEYS))
    keys["lite-fixture-alt"] = bench.ALT_KEY
    (config / "plugin-auth.json").write_bytes(compact({k: {"type": "api", "key": v} for k, v in keys.items()}))
    (config / "plugins.json").write_bytes(compact({"plugins": [{"spec": str(p)} for p in (bench.FAKE_PLUGIN, bench.SECOND_PLUGIN)]}))
    (config / "settings.json").write_text('{"noStats": false}')


@contextmanager
def gateway(args, bench, binary, variant, origin, out):
    with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as tmp:
        home = Path(tmp)
        address = bench.free_address()
        env = bench.environment(home)
        env.update(MAGPIE_LITE_RUST_FIXTURE="1", MAGPIE_LITE_RUST_CATALOG=str(args.catalog.resolve()),
                   MAGPIE_ADDR=address, MAGPIE_BUN=str(args.bun.resolve()), FAKE_BASE=origin + "/v1",
                   FAKE_API=origin + "/v1", HTTP_PROXY=origin, HTTPS_PROXY=origin,
                   http_proxy=origin, https_proxy=origin, NO_PROXY="127.0.0.1,localhost",
                   no_proxy="127.0.0.1,localhost", MAGPIE_DRAIN="0")
        if variant != "go" and not args.framed:
            env.update(MAGPIE_LITE_NATIVE_UPLOAD="socket", MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(out / f"{variant}-uploads.txt"))
        fixtures(home / "config/magpie", bench)
        with (out / f"{variant}.log").open("w") as log:
            proc = subprocess.Popen([str(binary.resolve()), "serve"], env=env, stdout=log, stderr=log)
            try:
                models = bench.ready(proc, "http://" + address, ["fake-1", "lite-fixture-alt-1"])
                yield address, models
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise


def client_request(address, models, case):
    index, stream, _ = CASES[case]
    request = {"model": models[index], "messages": [{"role": "user", "content": case}], "tools": [{
        "type": "function", "function": {"name": "lookup", "description": "look up a city",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}}]}
    if stream is not None:
        request["stream"] = stream
    if stream:
        request["stream_options"] = {"include_usage": True}
    conn = http.client.HTTPConnection(address, timeout=8)
    try:
        conn.request("POST", "/v1/chat/completions", compact(request), {"Content-Type": "application/json"})
        with conn.getresponse() as response:
            body = response.read()
            headers = {k: response.getheader(k) for k in HEADERS}
            ctype = headers["content-type"] or ""
            if "text/event-stream" in ctype:
                data = [line[6:] for line in body.splitlines() if line.startswith(b"data: ")]
                semantic = [None if item == b"[DONE]" else json.loads(item) for item in data]
            else:
                try:
                    semantic = json.loads(body)
                except (ValueError, TypeError):
                    semantic = body.decode(errors="replace")
            return {"request_model": request["model"], "status": response.status, "headers": headers,
                    "body_sha256": hashlib.sha256(body).hexdigest(), "body": semantic}
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("repo", "go", "rust", "bun", "catalog", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--framed", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.repo.resolve() / "build/lite"))
    import benchmark as bench

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    seen = []

    class Vendor(bench.Vendor):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            case = request["messages"][0]["content"]
            auth = self.headers.get("Authorization", "").removeprefix("Bearer ")
            if case not in CASES or self.path != "/v1/chat/completions" or auth not in (*bench.FAKE_KEYS, bench.ALT_KEY):
                self.send_error(403, "unexpected nonfixture request")
                return
            idx, _, status = CASES[case]
            if (idx == 1) != (auth == bench.ALT_KEY):
                self.send_error(403, "fixture provider mismatch")
                return
            seen.append({"case": case, "account": auth, "model": request.get("model"),
                         "stream": request.get("stream"), "stream_options": request.get("stream_options"),
                         "tool_name": request["tools"][0]["function"]["name"], "accept": self.headers.get("Accept")})
            ctype, payload = make_reply(case, status, request.get("stream"))
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            for key, value in (("Request-Id", "request-fixture"), ("X-Request-Id", "x-request-fixture"),
                               ("X-RateLimit-Remaining-Requests", "7"), ("Retry-After", "3"),
                               ("Set-Cookie", "ignored=synthetic"), ("X-Vendor-Fixture", "ignored")):
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(payload)

    server = bench.ThreadingHTTPServer(("127.0.0.1", 0), Vendor)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    binaries = {"go": args.go, "rust": args.rust}
    if args.candidate:
        binaries["candidate"] = args.candidate
    results = {"complete": False, "hashes": {tag: bench.digest_file(binary) for tag, binary in binaries.items()},
               "bun_sha256": bench.digest_file(args.bun), "variants": {}, "diff": {}}
    try:
        for tag, binary in binaries.items():
            responses = {}
            results["variants"][tag] = responses
            with gateway(args, bench, binary, tag, origin, out) as (address, models):
                for case in CASES:
                    start = len(seen)
                    value = client_request(address, models, case)
                    responses[case] = {**value, "vendor_calls": seen[start:]}
        base = results["variants"]["go"]
        for tag in binaries.keys() - {"go"}:
            values = results["variants"][tag]
            results["diff"][tag] = {case: [field for field in base[case] if base[case][field] != values[case][field]]
                                    for case in CASES}
        if args.candidate:
            old, new = results["variants"]["rust"], results["variants"]["candidate"]
            for case in CASES:
                changed = {field for field in old[case] if old[case][field] != new[case][field]}
                if case.startswith("sse-"):
                    if changed != {"headers"} or new[case]["headers"] != base[case]["headers"]:
                        raise RuntimeError(f"successful SSE header fix changed another field or missed Go's headers: {case}")
                elif changed:
                    raise RuntimeError(f"header fix changed the fixture's other response shapes: {case} {changed}")
        results["complete"] = True
    finally:
        server.shutdown()
        server.server_close()
        (out / "result.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(results["diff"], ensure_ascii=False))


if __name__ == "__main__":
    main()
