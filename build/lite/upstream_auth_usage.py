#!/usr/bin/env python3
"""Select and strictly verify the frozen offline auth/usage candidate cases."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys


UPSTREAM = "aacffe670990772e0373f37ab3cb0e19df685fc8"
LITE_BASE = "f4fe9511b3a4408d0632f73e6ab58edcfc9ea9a0"
TREE = "dcf7117cb0030184fff35c359f2bb70d77789f74"
PREFIX = "github.com/yetone/magpie/"
TESTS = {
    "internal/plugin": ("TestLastLoadedIsTheListsOwn",),
    "internal/cli": (
        "TestOneShotCommandsStartNoPluginHost", "TestPluginListAsksNoSignIn",
        "TestPluginLoginToAnAccount", "TestPluginLoginTakesTheLapseOff",
        "TestPluginLoginReadsUsageAfresh",
    ),
    "internal/provider": (
        "TestCodexSignKeepsTheClientsName",
        "TestClaudeSignInRequiredDoesNotBlameTemporaryFailures",
        "TestClaudeCodeSignInLostByKind", "TestAgyRefreshTellsItIsAsked",
    ),
    "internal/gateway": (
        "TestCodexAppTurnSaysTheAppOnEveryAccount",
        "TestClaudeAuthFailureFallsBackWithoutRetryingTheLogin",
        "TestClaudeAllRefusedSaysSignInAgain",
        "TestClaudeCodeNotLoggedInIsNotAskedAgain",
        "TestClaudeCodeTemporaryAuthErrorIsAskedAgain",
        "TestSignInWordsFromAnotherVendorRest",
        "TestPluginToldUsageBooksEachCallOnce",
        "TestPluginToldUsageWithoutMarksBooksAsTold", "TestEstimatedCacheComesOff",
    ),
}
CHILD_COUNTS = {
    (PREFIX + "internal/gateway", "TestClaudeCodeNotLoggedInIsNotAskedAgain"): 3,
    (PREFIX + "internal/gateway", "TestSignInWordsFromAnotherVendorRest"): 2,
    (PREFIX + "internal/gateway", "TestPluginToldUsageBooksEachCallOnce"): 4,
}
SOURCE_FILES = (
    "go.mod", "internal/plugin/bun.go", "internal/plugin/lastloaded_test.go",
    "internal/cli/plugin_host_exit_cli_test.go", "internal/cli/plugin_login_cli_test.go",
    "internal/provider/codex_request_test.go", "internal/provider/claude_auth_test.go",
    "internal/provider/agy_asked_test.go", "internal/gateway/codex_desktop_client_test.go",
    "internal/gateway/claude_auth_test.go", "internal/gateway/plugin_told_usage_test.go",
    "internal/cli/main_test.go", "internal/cli/agent_args_cli_test.go",
    "internal/gateway/main_test.go", "internal/gateway/claude_made_first_test.go",
    "internal/gateway/gateway_test.go", "internal/provider/account_test.go",
    "internal/provider/kiro_main_test.go", "internal/testenv/bun.go",
    "internal/testenv/program.go", "internal/testenv/testenv.go",
    "internal/plugin/testdata/fake/index.js",
)


def required_tests():
    return {(PREFIX + package, name) for package, names in TESTS.items() for name in names}


def selector():
    return "^(" + "|".join(re.escape(name) for names in TESTS.values() for name in names) + ")$"


def manifest():
    return {"upstream": UPSTREAM, "lite_base": LITE_BASE, "tree": TREE,
            "runner": "ubuntu-latest", "go_version": "1.26.8", "bun_version": "1.4.2",
            "required_top_level_tests": len(required_tests()), "required_packages": len(TESTS),
            "expected_child_pass_events": sum(CHILD_COUNTS.values()),
            "required_tests": TESTS, "source_files": SOURCE_FILES}


def check(path):
    required = required_tests()
    packages = {PREFIX + package for package in TESTS}
    starts, package_passes, runs, passes = (Counter() for _ in range(4))
    errors = []
    events = 0
    with path.open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            try:
                event = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"invalid Go test JSON at line {line_number}") from error
            if not isinstance(event, dict) or not isinstance(event.get("Action"), str) or not event["Action"]:
                raise ValueError(f"invalid Go test event at line {line_number}")
            events += 1
            action, package, test = event["Action"], event.get("Package"), event.get("Test")
            if package is not None and (not isinstance(package, str) or not package):
                raise ValueError(f"invalid package name at line {line_number}")
            if action == "build-fail":
                errors.append(f"build-fail: {event.get('ImportPath', package)}")
            if test is not None and (not isinstance(test, str) or not test):
                raise ValueError(f"invalid test name at line {line_number}")
            if test is None:
                if action in ("fail", "skip"):
                    errors.append(f"{package}: {action}")
                if action in ("start", "pass"):
                    if package not in packages:
                        errors.append(f"unexpected package: {package}")
                        continue
                    if action == "start":
                        starts[package] += 1
                        if starts[package] != 1 or package_passes[package]:
                            errors.append(f"{package}: duplicate or late package start")
                    else:
                        package_passes[package] += 1
                        if starts[package] != 1 or package_passes[package] != 1:
                            errors.append(f"{package}: package pass without one start, or duplicate pass")
                continue
            top = test.split("/", 1)[0]
            if (package, top) not in required:
                if action in ("run", "pass", "fail", "skip"):
                    errors.append(f"unexpected test: {package} {test} {action}")
                continue
            key = (package, test)
            if action in ("fail", "skip"):
                errors.append(f"{package} {test}: {action}")
            if action == "run":
                runs[key] += 1
                if starts[package] != 1 or runs[key] != 1 or passes[key] or package_passes[package]:
                    errors.append(f"{package} {test}: duplicate or late run")
            if action == "pass":
                passes[key] += 1
                if starts[package] != 1 or runs[key] != 1 or passes[key] != 1 or package_passes[package]:
                    errors.append(f"{package} {test}: pass without one prior run, duplicate or late pass")
    if not events:
        errors.append("empty Go test log")
    for package in sorted(packages):
        if starts[package] != 1 or package_passes[package] != 1:
            errors.append(f"{package}: missing package start/pass")
    for package, test in sorted(required | set(runs) | set(passes)):
        if runs[package, test] != 1 or passes[package, test] != 1:
            errors.append(f"{package} {test}: missing or duplicate run/pass")
    children = Counter()
    for (package, test), count in passes.items():
        if "/" in test:
            children[package, test.split("/", 1)[0]] += count
    for key in sorted(required):
        if children[key] != CHILD_COUNTS.get(key, 0):
            errors.append(f"{key[0]} {key[1]}: child pass count {children[key]}, expected {CHILD_COUNTS.get(key, 0)}")
    if errors:
        raise ValueError("\n".join(errors))
    return {"passed": True, "required_top_level_tests": len(required),
            "required_packages": len(packages), "test_pass_events": sum(passes.values()),
            "child_pass_events": sum(children.values()), "skipped_selected_tests": 0,
            "packages": sorted(packages),
            "tests": [{"package": package, "name": test, "run": runs[package, test],
                       "pass": passes[package, test]} for package, test in sorted(passes)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("selector", "manifest", "source-files", "check"))
    parser.add_argument("log", nargs="?", type=Path)
    args = parser.parse_args()
    if args.action != "check" and args.log is not None:
        parser.error(f"{args.action} takes no log")
    if args.action == "selector":
        print(selector())
    elif args.action == "manifest":
        print(json.dumps(manifest(), indent=2))
    elif args.action == "source-files":
        print("\n".join(SOURCE_FILES))
    else:
        if args.log is None:
            parser.error("check requires a Go JSON log")
        try:
            print(json.dumps(check(args.log), indent=2))
        except (OSError, ValueError) as error:
            print(error, file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
