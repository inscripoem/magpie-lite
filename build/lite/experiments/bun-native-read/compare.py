#!/usr/bin/env python3
"""Use the tracked benchmark with one native-default and one custom provider."""
import sys

from prepare import ROOT, TOOL_DIR

benchmark = ROOT / "build/lite/benchmark.py"
second = TOOL_DIR / "direct-provider.mjs"
source = benchmark.read_text(encoding="utf-8")
anchor = 'SECOND_PLUGIN = Path(__file__).with_name("benchmark_provider.mjs")'
if source.count(anchor) != 1:
    raise RuntimeError("benchmark fixture anchor changed")
source = source.replace(anchor, f"SECOND_PLUGIN = Path({str(second)!r})")
role_anchor = '            result["by_process_role"][role] = {"median_pss_bytes": statistics.median(values), "peak_pss_bytes": max(values)}'
if source.count(role_anchor) != 1:
    raise RuntimeError("benchmark role-metrics anchor changed")
source = source.replace(role_anchor, role_anchor + '''
            role_ids = {(p["pid"], p["born"]) for row in rows for p in row["processes"]
                        if ("gateway" if p["pid"] == self.pid else p["name"]) == role}
            result["by_process_role"][role]["sampled_cpu_s"] = sum(
                intervals[key][1] - intervals[key][0] for key in role_ids)
''')
sys.path.insert(0, str(benchmark.parent))
exec(compile(source, str(benchmark), "exec"), {"__name__": "__main__", "__file__": str(benchmark)})
