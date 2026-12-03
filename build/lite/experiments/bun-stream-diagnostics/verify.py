#!/usr/bin/env python3
"""Reject incomplete, overflowed or unattributed stream diagnostic output."""
import argparse
from hashlib import file_digest
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify(report, source, bun, expected_pid, expected_requests):
    pins = json.loads((HERE / "pins.json").read_bytes())
    image = next((row for row in pins["runtimes"] if row["sha256"] == digest(bun)), None)
    require(image is not None, "the actual Bun executable is not reviewed")
    require(report["format"] == 1 and report["valid"] is True and report["complete"] is True
            and report["invalidReason"] is None and report["invalidAtMs"] is None, "the diagnostic is incomplete or overflowed")
    require(report["atProcessExit"] is True and report["exitCode"] == 0 and report["pid"] == expected_pid,
            "the diagnostic did not come from the expected normally exiting Bun PID")
    require(report["platform"] == image["platform"] and report["architecture"] == image["architecture"]
            and report["bunVersion"] == pins["bun_version"] and report["bunRevision"] == pins["bun_revision"],
            "the reported runtime identity differs")
    manifest = json.loads((source / "source-hashes.json").read_bytes())
    require(report["sourceId"] == manifest["source_id"], "the diagnostic source ID differs")
    for mode in ("control", "diagnostic"):
        require(digest(source / (mode + "-host.js")) == manifest[mode + "_sha256"], "the prepared host changed")
    require(manifest["base_sha256"] in pins["host_sha256"], "the host base is unreviewed")
    require(report["limits"] == {"active": 64, "requests": 128, "buckets": 4096, "bucketMs": 25,
                                  "fields": 32, "histogramBins": 16, "bucketFields": 5}, "recording limits differ")
    require(report["preallocatedTypedArrayBytes"] == 204928, "the collector preallocation differs")
    require(0 < expected_requests <= 128 and len(report["requests"]) == expected_requests,
            "the diagnostic omitted or added requests")
    require(report["activeAtFlush"] == report["logicalHeldBytesAtFlush"] == report["waitersAtFlush"] == 0,
            "an active request, chunk or wait remained at flush")
    require(0 <= report["durationMs"] < 102400 and math.isfinite(report["originPerformanceMs"]), "time horizon differs")
    fields = report["fields"]
    require(len(fields) == len(set(fields)) == 32, "the field schema is malformed")
    require(fields[:3] == ["id", "activeSlot", "startMs"] and fields[-3:] == ["writeErrors", "headCensored", "waitCensored"],
            "the field schema changed")
    ids = set()
    for entry in report["requests"]:
        values, histogram = entry["values"], entry["histogram"]
        require(len(values) == 32 and all(type(value) in (int, float) and math.isfinite(value) for value in values),
                "a request contains an invalid scalar")
        row = dict(zip(fields, values))
        require(type(row["id"]) is int and 0 <= row["id"] <= 2**53 - 1 and row["id"] not in ids, "RPC attribution differs")
        ids.add(row["id"])
        require(row["activeSlot"] == -1 and row["logicalHeldBytes"] == row["chunkOpen"] == 0, "request still active")
        require(0 <= row["startMs"] <= row["responseMs"] <= row["headBeginMs"] <= row["headEndMs"]
                <= row["socketBeginMs"] <= row["firstChunkMs"] <= row["endMs"] <= report["durationMs"],
                "a normal streaming request has missing or misordered stages")
        require(row["failed"] == row["sourceCut"] == row["writeErrors"] == row["headCensored"] == row["waitCensored"] == 0
                and row["confirmed"] == row["socketEnded"] == 1, "a normal workload had an error or censored stage")
        require(row["writeCalls"] == row["writeResults"] > 0 and row["requestedWriteBytes"] >= row["acceptedWriteBytes"] > 0
                and row["waitBeginMs"] == -1 and row["waits"] == row["partialWrites"], "write/drain accounting differs")
        require(len(histogram) == 16 and all(type(n) is int and 0 <= n <= 0xffffffff for n in histogram)
                and sum(histogram) == row["chunks"] > 0 and histogram[0] == row["emptyChunks"], "chunk histogram differs")
        require(row["maxChunkBytes"] <= row["chunkBytes"] <= 2**53 - 1 and row["waitMaxMs"] <= row["waitTotalMs"],
                "byte or wait accounting differs")
    require(0 < len(report["buckets"]) <= 4096 and report["bucketFields"] == ["events", "peakLogicalHeldBytes",
            "endingLogicalHeldBytes", "peakWaiters", "endingWaiters"], "bucket schema differs")
    for bucket in report["buckets"]:
        require(len(bucket) == 5 and all(type(n) is int and 0 <= n <= 2**53 - 1 for n in bucket), "invalid time bucket")
        require(bucket[1] >= bucket[2] and bucket[3] >= bucket[4], "bucket peak is below ending value")
    require(max(bucket[1] for bucket in report["buckets"]) == report["peakLogicalHeldBytes"]
            and max(bucket[3] for bucket in report["buckets"]) == report["peakWaiters"]
            and 1 <= report["peakActiveRequests"] <= min(expected_requests, 64)
            and report["peakWaiters"] <= report["peakActiveRequests"], "aggregate peaks disagree with recorded buckets")
    clock = report["clock"]
    require(clock["anchorTypedArrayBytes"] == 96 and clock["crossProcessClockIdentityVerified"] is False,
            "the diagnostic makes an unsupported shared-clock claim")
    previous = None
    for anchor in (clock["begin"], clock["end"]):
        require(len(anchor) == 6 and all(type(n) in (int, float) and math.isfinite(n) for n in anchor), "invalid clock anchor")
        require(anchor[0] <= anchor[4] and all(type(n) is int and 0 <= n <= 0xffffffff for n in anchor[1:3]),
                "clock anchor bounds differ")
        ticks = (anchor[1] << 32) | anchor[2]
        require(previous is None or ticks >= previous, "hrtime anchor regressed")
        previous = ticks
    require(clock["begin"][0] <= report["originPerformanceMs"]
            and report["originPerformanceMs"] + report["durationMs"] <= clock["end"][4] + .000001,
            "the start/end anchors do not enclose the JS observation interval")
    return {"verified": True, "pid": expected_pid, "requests": expected_requests,
            "peak_logical_held_bytes": report["peakLogicalHeldBytes"], "source_id": manifest["source_id"],
            "cross_process_clock_verified": False, "instrumentation_overhead_measured": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--expected-requests", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(json.loads(args.report.read_bytes()), args.source, args.bun, args.pid, args.expected_requests)))
