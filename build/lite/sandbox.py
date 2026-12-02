"""Isolated homes shared by Lite's cross-binary verification tools."""
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]


def environment(home, *, catalog_off=True):
    home.mkdir(parents=True, exist_ok=True)
    # Do not pass credentials, agent location overrides or app discovery
    # variables from the invoking shell into the real binaries under test.
    keep = {"PATH", "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT",
            "TMP", "TEMP", "TMPDIR", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR"}
    e = {k: v for k, v in os.environ.items() if k in keep}
    source = (ROOT / "internal/agentenv/agentenv.go").read_text(encoding="utf-8")
    declaration = source.split("var Vars = []string{", 1)[1].split("\n}", 1)[0]
    declaration = re.sub(r"//[^\n]*", "", declaration)
    for variable in re.findall(r'"([A-Z][A-Z0-9_]*)"', declaration):
        e[variable] = ""
    e.update(HOME=str(home), USERPROFILE=str(home),
             XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"),
             XDG_DATA_HOME=str(home / "share"), XDG_STATE_HOME=str(home / "state"),
             XDG_RUNTIME_DIR=str(home / "run"),
             APPDATA=str(home / "appdata"), LOCALAPPDATA=str(home / "localappdata"),
             MAGPIE_NO_STATS="1", DO_NOT_TRACK="1")
    # Binary migration/performance fixtures stay offline. The upstream
    # test suite supplies its own local catalog servers, so its runner
    # must not disable the behavior those tests are exercising.
    if catalog_off:
        e["MAGPIE_PLUGIN_CATALOG"] = "off"
    (home / "run").mkdir(mode=0o700)
    return e
