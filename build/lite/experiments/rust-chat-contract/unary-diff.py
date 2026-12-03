#!/usr/bin/env python3
"""Differential for normal unary Chat; require failure to expose no partial turn."""
import argparse
import json
from pathlib import Path
import sys
import threading
import time

import differential as fixture


CASES = {"unary-missing": (0, None, 200), "unary-false-length": (1, False, 201),
         "unary-cut": (1, False, 200), "unary-error": (1, False, 200),
         "unary-invalid": (1, False, 200), "unary-ignored-mode": (1, False, 200)}
GOOD = ("unary-missing", "unary-false-length")


def response(case):
    if case == "unary-ignored-mode":
        return "application/json", b'{"id":"fixture-whole","choices":[]}', False
    _, status = fixture.CASES[case][1:]
    mime, raw = fixture.make_reply("sse-tools", status, True)
    frames = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith(b"data: {")]
    frames[0]["choices"][0]["delta"].update(reasoning_content="先思考", reasoning="duplicate should stay unused")
    frames[1]["choices"][0]["delta"].update(reasoning=" — تحليل", content=" ⇢ Türkçe")
    tool_only = []
    for frame in frames[:2]:
        delta = frame["choices"][0]["delta"]
        tool_only.append({**frame, "choices": [{"index": 0, "delta": {"tool_calls": delta.pop("tool_calls")},
                                               "finish_reason": None}]})
    frames[3]["usage"]["completion_tokens_details"] = {"reasoning_tokens": 1}
    frames[3]["usage"]["prompt_tokens_details"]["cache_write_tokens"] = 2
    if case == "unary-false-length":
        frames[2]["choices"][0]["finish_reason"] = "length"
    if case in GOOD:
        body = b"".join(b"data: " + fixture.compact(item) + b"\r\n\r\n" for item in [*frames[:2], *tool_only, *frames[2:]])
        return mime, body + (b"data: [DONE]\r\n\r\n" if case == "unary-missing" else b""), False
    prefix = b"data: " + fixture.compact(frames[0]) + b"\n\n"
    if case == "unary-cut":
        return mime, prefix + b'data: {"incomplete":', True
    if case == "unary-invalid":
        return mime, prefix + b"data: {this-is-invalid}\n\n", False
    return mime, prefix + b'data: {"error":{"message":"fixture stream failure"}}\n\n', False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("repo", "go", "rust", "bun", "catalog", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--go-reference", type=Path, help="reuse the verified positive rows from the same Go and Bun binaries")
    parser.add_argument("--framed", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.repo.resolve() / "build/lite"))
    import benchmark as bench

    fixture.CASES = CASES
    calls = []

    class Vendor(bench.Vendor):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            case = request["messages"][0]["content"]
            account = self.headers.get("Authorization", "").removeprefix("Bearer ")
            if case not in CASES or self.path != "/v1/chat/completions" or account not in (*bench.FAKE_KEYS, bench.ALT_KEY):
                self.send_error(403, "unexpected fixture credentials or path")
                return
            idx, _, status = CASES[case]
            if (idx == 1) != (account == bench.ALT_KEY):
                self.send_error(403, "unexpected fixture provider")
                return
            calls.append({"case": case, "model": request["model"], "account": account,
                          "stream": request.get("stream"), "stream_options": request.get("stream_options"),
                          "accept": self.headers.get("Accept")})
            mime, body, cut = response(case)
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body) + (65536 if cut else 0)))
            self.send_header("Connection", "close")
            self.send_header("Request-Id", "unary-fixture")
            self.send_header("X-Request-Id", "unary-fixture-x")
            self.end_headers()
            self.close_connection = True
            self.wfile.write(body)
            self.wfile.flush()
            if cut:
                time.sleep(.120)

    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    server = bench.ThreadingHTTPServer(("127.0.0.1", 0), Vendor)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    results = {"complete": False, "binaries": {"go": bench.digest_file(args.go), "rust": bench.digest_file(args.rust)},
               "bun": bench.digest_file(args.bun), "mode": "framed" if args.framed else "socket", "variants": {}}
    try:
        binaries = [("go", args.go), ("rust", args.rust)]
        if args.go_reference:
            reference = json.loads(args.go_reference.read_text(encoding="utf-8"))
            if reference["binaries"]["go"] != results["binaries"]["go"] or reference["bun"] != results["bun"]:
                raise RuntimeError("the reference used different Go or Bun bytes")
            results["variants"]["go"] = {name: reference["variants"]["go"][name] for name in GOOD}
            results["reference_sha256"] = bench.digest_file(args.go_reference)
            binaries = [("rust", args.rust)]
        for tag, binary in binaries:
            rows = {}
            results["variants"][tag] = rows
            with fixture.gateway(args, bench, binary, tag, origin, args.out) as (address, models):
                for case in (GOOD if tag == "go" else CASES):
                    start = len(calls)
                    report = args.out / f"{tag}-uploads.txt"
                    previous = len(report.read_text().splitlines()) if report.is_file() else 0
                    value = fixture.client_request(address, models, case)
                    events = report.read_text().splitlines()[previous:] if report.is_file() else []
                    rows[case] = {**value, "calls": calls[start:], "uploads": events}
        verify(results)
        results["complete"] = True
    finally:
        server.shutdown()
        server.server_close()
        (args.out / "result.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({tag: {case: row["status"] for case, row in rows.items()}
                      for tag, rows in results["variants"].items()}))


def verify(results):
    go, rust = (results["variants"][tag] for tag in ("go", "rust"))
    for case in CASES:
        row = rust[case]
        calls = row["calls"]
        if len(calls) != 1 or calls[0]["stream"] is not True or calls[0]["stream_options"] != {"include_usage": True}:
            raise RuntimeError(f"Rust did not make exactly one streamed usage request: {case} {calls}")
        if case in GOOD:
            for field in ("status", "headers", "calls"):
                if row[field] != go[case][field]:
                    raise RuntimeError(f"{field} differs on {case}")
            bodies = [dict(x[case]["body"]) for x in (go, rust)]
            times = [body.pop("created") for body in bodies]
            if bodies[0] != bodies[1] or not all(isinstance(t, int) and t > 0 for t in times):
                raise RuntimeError(f"only the generated creation time may differ: {case}, {bodies}")
            choice = bodies[1]["choices"][0]
            message = choice["message"]
            reasons = {"unary-missing": "tool_calls", "unary-false-length": "length"}
            tool = message["tool_calls"][0]
            if (message["content"] != fixture.SAMPLE + " ⇢ Türkçe" or message["reasoning_content"] != "先思考 — تحليل" or
                    tool["id"] != "call_fixture" or json.loads(tool["function"]["arguments"]) != {"city": "杭州", "note": "قهوة"}
                    or choice["finish_reason"] != reasons[case] or bodies[1]["usage"]["total_tokens"] != 15):
                raise RuntimeError(f"the exact completed text, tool, or usage did not survive: {case}")
            if results["mode"] == "socket" and row["uploads"] != ["opened", "complete"]:
                raise RuntimeError(f"unexpected socket transport status on {case}: {row['uploads']}")
        else:
            if row["status"] != 502 or set(row["body"]) != {"error"} or row["body"]["error"].get("type") != "api_error":
                raise RuntimeError(f"failed stream leaked a partial answer: {case}")
            words = {"unary-cut": "closed unexpectedly", "unary-error": "fixture stream failure",
                     "unary-invalid": "invalid upstream SSE JSON", "unary-ignored-mode": "did not stream"}
            if words[case] not in row["body"]["error"].get("message", ""):
                raise RuntimeError(f"the received error does not match {case}: {row['body']}")


if __name__ == "__main__":
    main()
