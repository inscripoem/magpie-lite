"""Pure interval checks. An offset certificate is valid only for its observed subject/span."""
import math


def require(condition, message):
    if not condition:
        raise ValueError(message)


def integer(value):
    return type(value) is int and value >= 0


def solve(exchanges, peer, *, maximum_width_ns=2_500_000):
    require(peer["valid"] is True and peer["complete"] is True and peer["invalidReason"] is None,
            "peer output is incomplete or rejected")
    require(peer["limit"] == 32 and peer["preallocatedBytes"] == 2304, "peer recording bounds differ")
    require(len(exchanges) == len(peer["records"]) == peer["expected"] == 6, "six complete pre/post captures required")
    lower, upper = None, None
    nonces, rows = set(), []
    previous_js = previous_python_after = None
    for index, (exchange, record) in enumerate(zip(exchanges, peer["records"])):
        require(exchange["phase"] == ("pre" if index < 3 else "post"), "pre/post sequence differs")
        request, ack = exchange["request"], exchange["ack"]
        nonce = request["nonce"]
        require(request == {"op":"ping", "session":peer["session"], "seq":index, "nonce":nonce}
                and type(nonce) is str and len(nonce) == 32 and all(c in "0123456789abcdef" for c in nonce)
                and nonce not in nonces, "nonce/request attribution differs")
        nonces.add(nonce)
        require(ack == {"type":"ack", "session":peer["session"], "seq":index, "nonce":nonce, "pid":peer["pid"]},
                "ACK identity or nonce differs")
        require(record["seq"] == index and record["nonce"] == nonce, "private capture and ACK disagree")
        hi, lo = record["hrtimeHigh32"], record["hrtimeLow32"]
        require(integer(hi) and integer(lo) and hi <= 0xffffffff and lo <= 0xffffffff, "invalid split JS timestamp")
        js = (hi << 32) | lo
        before, after = record["performanceBeforeMs"], record["performanceAfterMs"]
        require(all(type(n) in (int, float) and math.isfinite(n) and n >= 0 for n in (before, after)) and before <= after,
                "performance clock bracket differs")
        epsilon = max(2, math.ceil(max(math.ulp(before), math.ulp(after)) * 1_000_000))
        require(before * 1_000_000 - epsilon <= js <= after * 1_000_000 + epsilon,
                "performance/hrtime do not share the expected same-VM origin")
        require(previous_js is None or js >= previous_js, "JS clock regressed")
        previous_js = js
        sent, received = exchange["before_ns"], exchange["after_ns"]
        require(integer(sent) and integer(received) and sent <= received, "Python send/ACK bracket differs")
        require(previous_python_after is None or previous_python_after <= sent, "Python exchange order differs")
        previous_python_after = received
        lo_offset, hi_offset = sent - js, received - js
        lower = lo_offset if lower is None else max(lower, lo_offset)
        upper = hi_offset if upper is None else min(upper, hi_offset)
        rows.append({"seq":index, "phase":exchange["phase"], "nonce":nonce, "js_ns":js,
                     "offset_lower_ns":lo_offset, "offset_upper_ns":hi_offset, "round_trip_ns":received-sent,
                     "performance_read_span_ns":(after-before)*1_000_000, "performance_rounding_allowance_ns":epsilon})
    require(lower <= upper, "pre/post intervals have no common offset; do not fit or discard captures")
    require(integer(maximum_width_ns) and upper-lower <= maximum_width_ns, "clock uncertainty exceeds the declared maximum")
    return {"verified":True, "relation":"Python monotonic_ns = Bun same-VM origin ns + offset",
            "offset_lower_ns":lower, "offset_upper_ns":upper, "uncertainty_width_ns":upper-lower,
            "maximum_width_ns":maximum_width_ns, "js_range_ns":[rows[0]["js_ns"], rows[-1]["js_ns"]],
            "all_captures_used":True, "exchanges":rows,
            "limitations":["Only this actual PID/birth/source/VM and bracketed span; never transfer to another Bun process",
                           "Constant-unit offset agreement is not a continuous drift/suspend proof",
                           "No Mach sampler was run; no macOS precision or 30-concurrency claim"]}


def map_interval(certificate, js_lower_ns, js_upper_ns, *, subject, source_sha256):
    require(subject == certificate["subject"] and source_sha256 == certificate["source_sha256"],
            "event PID/birth/source is outside this certificate")
    start, end = certificate["js_range_ns"]
    require(certificate["verified"] is True and integer(js_lower_ns) and integer(js_upper_ns)
            and start <= js_lower_ns <= js_upper_ns <= end, "event is outside the calibrated JS span")
    return [js_lower_ns + certificate["offset_lower_ns"], js_upper_ns + certificate["offset_upper_ns"]]
