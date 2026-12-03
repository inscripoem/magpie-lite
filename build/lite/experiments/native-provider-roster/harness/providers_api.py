"""Native Tk Providers grid for a disposable Magpie fixture."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import sys
import tkinter as tk
from tkinter import ttk
from urllib.parse import quote, urlencode

CONTRACT = Path(__file__).resolve().parents[1] / "lite-native-provider-contract"
sys.path.insert(0, str(CONTRACT))
sys.path.insert(0, str(Path(os.environ["MAGPIE_LITE_REPO"]) / "build/lite"))
from provider_contract import PROVIDER_IDS, WebAPI, providers, row_state


def editor_url(origin, provider_id):
    return origin + "/?" + urlencode({"view": "providers", "edit": provider_id})


class ProvidersWindow:
    def __init__(self, root, connection, trace):
        self.root = root
        self.trace = trace
        self.key = connection["key"]
        address = connection["address"]
        if not re.fullmatch(r"127\.0\.0\.1:[0-9]{1,5}", address) or not re.fullmatch(r"[0-9a-f]{32}", self.key):
            raise ValueError("expected a disposable loopback web fixture")
        self.api = WebAPI(address)
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.rows = {}
        self.users = []
        self.current = None
        self.pending = None
        self.reported_ready = False

        root.title("Magpie Lite — Providers API probe")
        root.geometry("1000x630+16+16")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Treeview", rowheight=25)
        style.configure("Title.TLabel", font=("TkDefaultFont", 20, "bold"))

        pane = ttk.Frame(root, padding=20)
        pane.grid(sticky="nsew")
        pane.rowconfigure(1, weight=1)
        pane.columnconfigure(1, weight=1)
        ttk.Label(pane, text="Providers", style="Title.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 16))
        self.reload = ttk.Button(pane, text="Reload", command=lambda: self.begin(self.read_providers, "reload"))
        self.reload.grid(row=0, column=1, sticky="e", pady=(0, 16))

        records = ttk.Frame(pane)
        records.grid(row=1, column=0, sticky="nsew", padx=(0, 22))
        records.rowconfigure(0, weight=1)
        self.grid = ttk.Treeview(records, columns=("provider", "accounts", "models"),
                                 show="headings", selectmode="browse")
        for name, width in (("provider", 175), ("accounts", 65), ("models", 65)):
            self.grid.heading(name, text=name.title())
            self.grid.column(name, width=width, stretch=False, anchor="w" if name == "provider" else "center")
        self.grid.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(records, orient="vertical", command=self.grid.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.grid.configure(yscrollcommand=scroll.set)
        self.grid.bind("<<TreeviewSelect>>", self.select_provider)

        detail = ttk.Frame(pane, padding=(7, 4))
        detail.grid(row=1, column=1, sticky="nsew")
        detail.columnconfigure(1, weight=1)
        self.provider_name = ttk.Label(detail, style="Title.TLabel")
        self.provider_name.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 16))
        ttk.Label(detail, text="Active account").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=5)
        self.active_label = ttk.Label(detail)
        self.active_label.grid(row=1, column=1, sticky="w")
        ttk.Label(detail, text="Models").grid(row=2, column=0, sticky="nw", pady=5)
        self.model_label = ttk.Label(detail, wraplength=450)
        self.model_label.grid(row=2, column=1, sticky="w")
        ttk.Label(detail, text="Switch to").grid(row=3, column=0, sticky="w", pady=7)
        self.accounts = ttk.Combobox(detail, state="disabled", postcommand=self.accounts_posted)
        self.accounts.grid(row=3, column=1, sticky="ew", pady=7)
        self.accounts.bind("<<ComboboxSelected>>", self.select_account)
        self.switch = ttk.Button(detail, text="Switch account", command=self.switch_account, state="disabled")
        self.switch.grid(row=4, column=1, sticky="e", pady=(0, 18))

        ttk.Label(detail, text="Original editor URI").grid(row=5, column=0, columnspan=2, sticky="w")
        self.uri = tk.StringVar(root)
        ttk.Entry(detail, textvariable=self.uri, state="readonly").grid(
            row=6, column=0, columnspan=2, sticky="ew", pady=6
        )
        ttk.Button(detail, text="Copy URI", command=self.copy_uri).grid(row=7, column=1, sticky="e")
        self.status = ttk.Label(detail, wraplength=470)
        self.status.grid(row=8, column=0, columnspan=2, sticky="w", pady=(18, 0))
        self.begin(self.login, "load")

    def record(self, event, **details):
        with self.trace.open("a", encoding="utf-8") as output:
            output.write(json.dumps({"event": event, **details}) + "\n")

    def read_providers(self):
        return self.api.call("/api/providers?wait=1")

    def login(self):
        self.api.read("/?k=" + quote(self.key, safe=""))
        return self.read_providers()

    def begin(self, operation, label):
        if self.pending is not None:
            return
        self.reload.configure(state="disabled")
        self.switch.configure(state="disabled")
        self.status.configure(text="Reading provider state…" if label != "switch" else "Switching account…")
        self.pending = self.worker.submit(operation)
        self.root.after(40, self.complete, label)

    def complete(self, label):
        if not self.pending.done():
            self.root.after(40, self.complete, label)
            return
        try:
            result = self.pending.result()
        except Exception as exc:
            error = str(exc).replace(self.key, "[fixture key]")
            self.record("api_error", error=error)
            self.status.configure(text=error)
        else:
            if label == "switch":
                result, verified = result
            self.show_rows(result)
            self.status.configure(text="Account switched and read back" if label == "switch" else f"{len(self.rows)} providers")
            if label == "switch":
                self.record("switched", **verified, active_label=self.active_label.cget("text"))
            if not self.reported_ready:
                self.reported_ready = True
                self.root.after(80, self.ready)
        finally:
            self.pending = None
            self.reload.configure(state="normal")
            self.update_actions()

    def show_rows(self, data):
        self.rows = providers(data)
        self.grid.delete(*self.grid.get_children())
        for provider_id, row in self.rows.items():
            account = row.get("account") or {}
            self.grid.insert("", "end", iid=provider_id,
                             values=(row["name"], len(account.get("logins") or ()), len(row.get("models") or ())))
        self.current = self.current if self.current in self.rows else "fakeco"
        if self.current not in self.rows:
            self.current = next(iter(self.rows), None)
        if self.current:
            self.grid.selection_set(self.current)
            self.grid.see(self.current)
            self.select_provider()

    def select_provider(self, _event=None):
        selected = self.grid.selection()
        if not selected:
            return
        self.current = selected[0]
        row = self.rows[self.current]
        account = row.get("account") or {}
        self.provider_name.configure(text=row["name"])
        self.active = account.get("user")
        self.active_label.configure(text=self.active or "None")
        models = [entry["id"] for entry in row.get("models") or () if entry.get("on")]
        self.model_label.configure(text=", ".join(models) or "None enabled")
        self.users = [item["user"] for item in account.get("logins") or ()
                      if item.get("on") and not item.get("lapsed")]
        self.accounts.configure(values=self.users, state="readonly" if self.users else "disabled")
        self.accounts.set(self.active or "")
        self.uri.set(editor_url(self.api.origin, self.current))
        self.update_actions()

    def select_account(self, _event):
        self.record("account_selected", user=self.accounts.get())
        self.update_actions()

    def accounts_posted(self):
        self.root.after(50, self.accounts_mapped)

    def accounts_mapped(self):
        popup = self.accounts.tk.call("ttk::combobox::PopdownWindow", self.accounts)
        if self.accounts.tk.getboolean(self.accounts.tk.call("winfo", "ismapped", popup)):
            self.record("account_choices_visible")

    def can_switch(self):
        return (self.pending is None and self.current in PROVIDER_IDS
                and self.accounts.get() in self.users and self.accounts.get() != self.active)

    def update_actions(self):
        self.switch.configure(state="normal" if self.can_switch() else "disabled")

    def switch_account(self):
        if not self.can_switch():
            return
        provider_id = self.current
        agent = self.rows[provider_id]["account"]["agent"]
        user = self.accounts.get()

        def change():
            self.api.call("/api/login/switch", {"agent": agent, "user": user})
            data = self.read_providers()
            row = row_state(providers(data)[provider_id])
            if row["account"] != user or not any(a["user"] == user and a["active"] for a in row["logins"]):
                raise RuntimeError("Magpie did not confirm the active account")
            return data, {"provider": provider_id, "agent": agent, "user": user}

        self.begin(change, "switch")

    def copy_uri(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.uri.get())

    def ready(self):
        def point(widget, arrow=False):
            x = widget.winfo_width() - 12 if arrow else widget.winfo_width() // 2
            return [widget.winfo_rootx() + x, widget.winfo_rooty() + widget.winfo_height() // 2]

        self.record("ready", xid=self.root.winfo_id(), visible=bool(self.root.winfo_viewable()),
                    rows=list(self.grid.get_children()), selected=self.current,
                    active=self.active_label.cget("text"), users=self.users,
                    fixture_row=list(self.grid.item("fakeco", "values")) if "fakeco" in self.rows else [],
                    accounts=point(self.accounts, arrow=True), switch=point(self.switch), uri=self.uri.get(),
                    bounds=[self.root.winfo_rootx(), self.root.winfo_rooty(),
                            self.root.winfo_width(), self.root.winfo_height()])

    def close(self):
        self.worker.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path, required=True)
    args = parser.parse_args()
    connection = json.load(sys.stdin)
    root = tk.Tk()
    ProvidersWindow(root, connection, args.trace)
    root.mainloop()


if __name__ == "__main__":
    main()
