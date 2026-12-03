#!/usr/bin/env python3
"""Select and verify upstream behavior tests exercised by a trial merge."""
import argparse
import json
from pathlib import Path
import re
import sys


TESTS = {
    "internal/plugin": (
        "TestAskedOnlyListedWhenAsked",
        "TestFailedAuthSetIsLogged",
        "TestReloadKeepsPluginModels",
        "TestReloadDropsRemovedPlugin",
        "TestReloadTakesAnotherMagpiesList",
    ),
    "internal/provider": ("TestFetchNewLeavesAskedOnly", "TestAskedOnlyFetchedWhenAsked"),
    "internal/gateway": ("TestAskedOnlyPluginSearchesOnlyWhenNamed", "TestAgentAccountsDoNotHoldGatewayKey"),
    "internal/settings": ("TestCardHideKept",),
    "internal/settingsapi": ("TestCardHideKeptUnlessSent",),
}
PREFIX = "github.com/yetone/magpie/"


def selector():
    return "^(" + "|".join(re.escape(name) for names in TESTS.values() for name in names) + ")$"


def check(path):
    required = {(PREFIX + package, name) for package, names in TESTS.items() for name in names}
    packages = {PREFIX + package for package in TESTS}
    seen = set()
    passed_packages = set()
    errors = []
    with path.open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            try:
                event = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"invalid Go test JSON at line {line_number}") from error
            package, test, action = event.get("Package"), event.get("Test"), event.get("Action")
            if package in packages and test is None:
                if action == "pass":
                    passed_packages.add(package)
                elif action in ("fail", "skip"):
                    errors.append(f"{package}: {action}")
            top = test.split("/", 1)[0] if isinstance(test, str) else None
            if (package, top) not in required:
                continue
            if action in ("fail", "skip"):
                errors.append(f"{package} {test}: {action}")
            if action == "pass" and test == top:
                seen.add((package, test))
    missing = sorted(required - seen)
    errors.extend(f"{package} {name}: no top-level pass" for package, name in missing)
    errors.extend(f"{package}: no package pass" for package in sorted(packages - passed_packages))
    if errors:
        raise ValueError("\n".join(errors))
    return {"passed": True, "required_top_level_tests": len(required), "required_packages": len(packages),
            "tests": [{"package": package, "name": name} for package, name in sorted(seen)],
            "skipped_selected_tests": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("selector", "check"))
    parser.add_argument("log", nargs="?", type=Path)
    args = parser.parse_args()
    if args.action == "selector":
        if args.log is not None:
            parser.error("selector takes no log")
        print(selector())
        return
    if args.log is None:
        parser.error("check requires a Go test JSON log")
    try:
        print(json.dumps(check(args.log), indent=2))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
