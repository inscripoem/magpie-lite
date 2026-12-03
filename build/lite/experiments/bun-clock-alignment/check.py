#!/usr/bin/env python3
"""Run small real-Bun positive/protocol-negative cases and labelled synthetic rejections."""
import argparse
import json
from pathlib import Path
import shutil
from intervals import map_interval
from run import capture, save, digest
from verify import verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    if out.exists():
        parser.error("use a new private evidence directory")
    out.mkdir(parents=True, mode=0o700)
    positive = out / "positive"
    good = capture(positive, args.bun)
    assert good["complete"], good["failure"]
    certificate = verify(positive)
    save(positive / "certificate.json", certificate)
    first = certificate["exchanges"][0]
    mapping_identity = {"subject":certificate["subject"], "source_sha256":certificate["source_sha256"]}
    mapped = map_interval(certificate, first["js_ns"], first["js_ns"], **mapping_identity)
    assert good["exchanges"][0]["before_ns"] <= mapped[0] <= mapped[1] <= good["exchanges"][0]["after_ns"]
    try:
        map_interval(certificate, certificate["js_range_ns"][0] - 1, certificate["js_range_ns"][0], **mapping_identity)
    except ValueError:
        pass
    else:
        raise AssertionError("an event outside the calibrated span was accepted")
    for changed in ({**mapping_identity, "subject":{**certificate["subject"], "pid":certificate["subject"]["pid"] + 1}},
                    {**mapping_identity, "source_sha256":"0" * 64}):
        try:
            map_interval(certificate, first["js_ns"], first["js_ns"], **changed)
        except ValueError:
            pass
        else:
            raise AssertionError("a different event subject/source was accepted")
    real_negatives = []
    for fault in ("sequence", "session"):
        folder = out / ("real-rejected-" + fault)
        result = capture(folder, args.bun, fault=fault)
        assert not result["complete"] and result["exit_code"] == 2
        peer_file = folder / "peer-output" / f"clock-peer-{result['bun_before']['pid']}.json"
        peer = json.loads(peer_file.read_bytes())
        assert peer["valid"] is False and peer["complete"] is False and peer["records"] == []
        try:
            verify(folder)
        except ValueError as error:
            save(folder / "rejection.json", {"expected":True, "actual_real_protocol_rejection":True, "reason":str(error)})
        else:
            raise AssertionError("an actual rejected protocol was accepted")
        real_negatives.append({"fault":fault, "directory":folder.name, "peer_reason":peer["invalidReason"]})
    synthetic = []
    for fault in ("nonce", "ack_pid", "birth", "source", "disjoint", "wide", "missing", "incomplete"):
        folder = out / ("synthetic-rejected-" + fault)
        shutil.copytree(positive, folder, ignore=shutil.ignore_patterns("certificate.json"))
        cap_path = folder / "capture.json"
        cap = json.loads(cap_path.read_bytes())
        peer_path = folder / "peer-output" / f"clock-peer-{cap['bun_before']['pid']}.json"
        peer = json.loads(peer_path.read_bytes())
        if fault == "nonce":
            old = peer["records"][0]["nonce"]
            peer["records"][0]["nonce"] = ("f" if old != "f" * 32 else "e") * 32
        elif fault == "ack_pid":
            cap["exchanges"][0]["ack"]["pid"] += 1
        elif fault == "birth":
            cap["bun_after"]["start_ticks"] += 1
        elif fault == "source":
            peer["sourceSha256"] = "0" * 64
        elif fault == "disjoint":
            record = peer["records"][-1]
            ticks = ((record["hrtimeHigh32"] << 32) | record["hrtimeLow32"]) + 1_000_000_000
            record["hrtimeHigh32"], record["hrtimeLow32"] = ticks >> 32, ticks & 0xffffffff
            record["performanceBeforeMs"] += 1000
            record["performanceAfterMs"] += 1000
        elif fault == "wide":
            offset = certificate["offset_lower_ns"]
            for index, (exchange, record) in enumerate(zip(cap["exchanges"], peer["records"])):
                ticks = 1_000_000 + index * 30_000_000
                record["hrtimeHigh32"], record["hrtimeLow32"] = ticks >> 32, ticks & 0xffffffff
                record["performanceBeforeMs"], record["performanceAfterMs"] = ticks / 1e6 - .001, ticks / 1e6 + .001
                exchange["before_ns"], exchange["after_ns"] = offset + ticks - 10_000_000, offset + ticks + 10_000_000
        elif fault == "incomplete":
            peer["records"].pop()
        if fault == "missing":
            peer_path.unlink()
        else:
            peer_path.write_text(json.dumps(peer, indent=2) + "\n")
        cap_path.write_text(json.dumps(cap, indent=2) + "\n")
        label = {"synthetic_mutation":True, "not_an_actual_clock_observation":True, "fault":fault,
                 "original_peer_sha256":digest(next((positive / "peer-output").glob("clock-peer-*.json")))}
        try:
            verify(folder)
        except (ValueError, FileNotFoundError) as error:
            label["rejected"] = True
            label["reason"] = str(error)
            if fault == "disjoint":
                assert "no common offset" in str(error)
            if fault == "wide":
                assert "clock uncertainty exceeds" in str(error)
        else:
            raise AssertionError("synthetic evidence fault was accepted: " + fault)
        save(folder / "synthetic-case.json", label)
        synthetic.append({"fault":fault, "reason":label["reason"]})
    summary = {"complete":True, "scope":"small standalone real Linux Bun/Python clock mechanism checks only",
               "positive_certificate":"positive/certificate.json", "uncertainty_width_ns":certificate["uncertainty_width_ns"],
               "real_protocol_negatives":real_negatives, "synthetic_rejections":synthetic,
               "outside_span_rejected":True, "different_event_subject_rejected":True, "all_six_captures_used":True,
               "formal_workload_ran":False, "mach_sampler_ran":False, "macos_precision_measured":False}
    save(out / "checks.json", summary)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
