"""Process attribution and counter summaries shared by the Windows probe and tests."""

from dataclasses import dataclass
import ntpath
import statistics


EDGE = "msedgewebview2.exe"
REQUIRED = {"gateway", "bun", "webview-browser", "webview-renderer"}
COUNTERS = ("private_working_set_bytes", "private_commit_bytes", "working_set_bytes")


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    born: int
    session: int
    image: str
    argv: tuple = ()

    @property
    def key(self):
        return self.pid, self.born

    @property
    def edge(self):
        return ntpath.basename(self.image).casefold() == EDGE


def windows_path(raw):
    if raw[:8].casefold() == "\\\\?\\unc\\":
        raw = "\\\\" + raw[8:]
    elif raw.startswith("\\\\?\\"):
        raw = raw[4:]
    if not raw or not ntpath.splitdrive(raw)[0] or not ntpath.isabs(raw):
        return None
    return ntpath.normcase(ntpath.normpath(raw))


def flag(argv, name):
    values = []
    for i in range(1, len(argv)):
        arg = argv[i]
        if arg.startswith(name + "="):
            values.append(arg[len(name) + 1:])
        elif arg == name:
            values.append(argv[i + 1] if i + 1 < len(argv) else "")
    if len(values) > 1:
        return None
    return values[0] if values else None


def owned_edge_profile(process, folder):
    if not process.edge:
        return False
    profile = windows_path(flag(process.argv, "--user-data-dir") or "")
    if profile:
        # WebView2 can append its fixed EBWebView subfolder to the host's
        # API-level user data folder. No other prefix is accepted as a match.
        return profile in (folder, ntpath.join(folder, "ebwebview"))
    # Detached crash handlers can identify a database under the same folder.
    if flag(process.argv, "--type") == "crashpad-handler":
        database = windows_path(flag(process.argv, "--database") or "")
        if database:
            try:
                return ntpath.commonpath((database, folder)) == folder and database != folder
            except ValueError:
                pass
    return False


def select(records, root, job_members, profile, known=()):
    """Return owned process IDs and their strongest observable affiliation."""
    profile = windows_path(profile)
    if profile is None:
        raise ValueError("expected absolute WebView2 fixture profile")
    available = {p.pid: p for p in records
                 if p.session == root.session and p.born >= root.born}
    if available.get(root.pid) != root or root.pid not in job_members:
        raise RuntimeError("the fixture root changed identity or left its job")
    owned = {pid: "job" for pid in job_members if pid in available}
    born_keys = set(known)
    for p in available.values():
        if owned_edge_profile(p, profile):
            owned.setdefault(p.pid, "webview-profile")
        elif p.key in born_keys:
            owned.setdefault(p.pid, "previous-identity")
    pending = set(available) - owned.keys()
    while pending:
        matched = {pid for pid in pending
                   if available[pid].parent in owned
                   and available[pid].born >= available[available[pid].parent].born}
        if not matched:
            break
        owned.update(dict.fromkeys(matched, "owned-parent"))
        pending -= matched
    return owned


def role(process, root, bun, profile):
    if process.key == root.key:
        return "gateway"
    if windows_path(process.image) == windows_path(bun):
        return "bun"
    if process.edge:
        kind = flag(process.argv, "--type")
        if kind:
            return "webview-" + kind
        if owned_edge_profile(process, windows_path(profile)):
            return "webview-browser"
        return "webview-unclassified"
    return "other"


def coverage(rows):
    if len({(p["pid"], p["born"]) for p in rows}) != len(rows):
        raise ValueError("duplicate process within one sample")
    for p in rows:
        if not 0 <= p["private_working_set_bytes"] <= p["working_set_bytes"]:
            raise ValueError(f"inconsistent working-set counters for PID {p['pid']}")
        if p["private_commit_bytes"] < 0:
            raise ValueError(f"invalid private commit for PID {p['pid']}")
    return REQUIRED - {p["role"] for p in rows if p["private_working_set_bytes"] > 0}


def summarize(samples, stage):
    rows = [x for x in samples if x["stage"] == stage]
    if len(rows) < 5:
        raise RuntimeError(f"{stage} needs at least five samples, found {len(rows)}")
    for i, row in enumerate(rows):
        if missing := coverage(row["processes"]):
            raise RuntimeError(f"{stage} sample {i + 1} missed {', '.join(sorted(missing))}")
    result = {"samples": len(rows), "max_processes": max(len(r["processes"]) for r in rows),
              "max_sample_ms": max(r["elapsed_ms"] for r in rows),
              "max_gap_ms": max(b["at_ms"] - a["at_ms"] for a, b in zip(rows, rows[1:]))}
    intervals = {}
    for r in rows:
        for p in r["processes"]:
            key = p["pid"], p["born"]
            first, _ = intervals.get(key, (p["cpu_s"], p["cpu_s"]))
            intervals[key] = first, p["cpu_s"]
    result["sampled_cpu_s"] = sum(last - first for first, last in intervals.values())
    roles = {p["role"] for r in rows for p in r["processes"]}
    for c in COUNTERS:
        values = [sum(p[c] for p in r["processes"]) for r in rows]
        result["peak_" + c] = max(values)
        result["median_" + c] = statistics.median(values)
    result["by_role"] = {
        name: {"peak_" + c: max(sum(p[c] for p in r["processes"] if p["role"] == name) for r in rows)
               for c in COUNTERS}
        for name in sorted(roles)}
    return result
