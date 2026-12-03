#!/usr/bin/env python3
"""Run the real binaries' backup/restore in both directions using synthetic data."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from sandbox import environment


def env(home):
    return environment(home)


def run(binary, e, *args, input_text="fixture-passphrase\n"):
    result = subprocess.run([str(binary), *map(str, args)], input=input_text,
                            text=True, encoding="utf-8", capture_output=True, env=e, timeout=120)
    if result.returncode:
        raise RuntimeError(f"{binary.name} {args}: {result.stdout}\n{result.stderr}")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def seed(e):
    d = Path(e["XDG_CONFIG_HOME"]) / "magpie"
    d.mkdir(parents=True)
    (d / "settings.json").write_text(json.dumps({"theme": "dark", "lang": "zh", "noStats": True,
        "pluginOptions": {"fixture-provider": {"testOption": True, "迁移テスト": True}}}, ensure_ascii=False), encoding="utf-8")
    (d / "providers.json").write_text(json.dumps({"providers": [{"id": "fixture", "name": "Fixture 北京 日本語 🐦",
        "chat": "http://127.0.0.1:1/v1", "key": "synthetic-primary",
        "models": ["fixture-model"], "headers": {"X-Fixture": "kept"},
        "keys": [{"key": "synthetic-second", "name": "second"}]}]}, ensure_ascii=False), encoding="utf-8")
    (d / "plugin-auth.json").write_text(json.dumps({"fixture-provider": {
        "type": "oauth", "access": "synthetic-access", "refresh": "synthetic-refresh", "expires": 4102444800000}}), encoding="utf-8")


def verify(e, *, lang="zh", name="Fixture 北京 日本語 🐦"):
    d = Path(e["XDG_CONFIG_HOME"]) / "magpie"
    providers = json.loads((d / "providers.json").read_text(encoding="utf-8"))["providers"]
    p = next(p for p in providers if p["id"] == "fixture")
    require(p["name"] == name, "Unicode provider name changed")
    require(p["key"] == "synthetic-primary", "primary credential changed")
    require(p["keys"][0]["key"] == "synthetic-second", "second credential changed")
    require(p["headers"]["X-Fixture"] == "kept", "provider headers changed")
    require(p["models"] == ["fixture-model"], "model selection changed")
    s = json.loads((d / "settings.json").read_text(encoding="utf-8"))
    require(s["theme"] == "dark" and s["lang"] == lang, "settings changed")
    require(s["pluginOptions"]["fixture-provider"]["testOption"] is True, "plugin options changed")
    require(s["pluginOptions"]["fixture-provider"]["迁移テスト"] is True, "Unicode plugin option changed")
    auth = json.loads((d / "plugin-auth.json").read_text(encoding="utf-8"))["fixture-provider"]
    require(auth["refresh"] == "synthetic-refresh" and auth["access"] == "synthetic-access", "plugin sign-in changed")


def direction(first, second, root):
    a, b, c = (env(root / name) for name in ("a", "b", "c"))
    seed(a)
    one, two = root / "one.magpie-backup", root / "two.magpie-backup"
    run(first, a, "backup", "--no-library", "--no-usage", "--sign-ins", one)
    run(second, b, "restore", "--no-agents", "--no-library", "--no-usage", one)
    verify(b)
    run(second, b, "backup", "--no-library", "--no-usage", "--sign-ins", two)
    run(first, c, "restore", "--no-agents", "--no-library", "--no-usage", two)
    verify(c)
    # Console code pages must not turn a completed migration into a failed
    # check. Keep Unicode in the data, with ASCII-safe progress messages.
    print(f"PASS: {first.name!a} -> {second.name!a} -> {first.name!a}: settings, provider keys/models/headers, plugin options and OAuth credentials (including Unicode)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("lite", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="magpie-lite-roundtrip-") as temp:
        root = Path(temp)
        direction(args.upstream.resolve(), args.lite.resolve(), root / "forward")
        direction(args.lite.resolve(), args.upstream.resolve(), root / "reverse")
