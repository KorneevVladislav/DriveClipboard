#!/usr/bin/env python3
"""
clipboard_drive_gui.py

Simple Tkinter GUI for the Google Drive clipboard sync utility.
Run with: python3 clipboard_drive_gui.py
"""

import contextlib
import io
import os
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from drive_auth import get_drive_service, TOKEN_FILE
from clipboard_drive_sync import (
    FOLDER_NAME,
    action_paste,
    action_save,
    download_bytes,
    get_or_create_folder,
    list_recent_files,
    write_clipboard,
)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Google Clipboard Sync")
        self.resizable(False, False)
        self._service = None
        self._folder_id = None
        self._build_ui()
        self._connect()

    # ------------------------------------------------------------------ UI --

    def _build_ui(self):
        tk.Label(
            self, text="Google Clipboard Sync",
            font=("Helvetica", 16, "bold"), pady=12,
        ).pack(fill="x", padx=20)

        btn_frame = tk.Frame(self)
        btn_frame.pack(fill="x", padx=20, pady=(0, 4))

        self._btn_save = tk.Button(
            btn_frame, text="Save Clipboard  →  Drive",
            command=self._on_save, width=28, height=2,
        )
        self._btn_save.pack(fill="x", pady=3)

        self._btn_paste = tk.Button(
            btn_frame, text="Paste Latest  ←  Drive",
            command=self._on_paste, width=28, height=2,
        )
        self._btn_paste.pack(fill="x", pady=3)

        self._btn_browse = tk.Button(
            btn_frame, text="Browse Recent Saves",
            command=self._on_browse, width=28, height=2,
        )
        self._btn_browse.pack(fill="x", pady=3)

        ttk.Separator(btn_frame).pack(fill="x", pady=8)

        self._btn_logout = tk.Button(
            btn_frame, text="Log Out",
            command=self._on_logout, width=28,
        )
        self._btn_logout.pack(fill="x", pady=3)

        out_frame = tk.LabelFrame(self, text="Output", padx=8, pady=8)
        out_frame.pack(fill="both", expand=True, padx=20, pady=(8, 16))

        self._output = tk.Text(
            out_frame, height=8, width=52, state="disabled",
            wrap="word", relief="flat", bg="#f5f5f5",
            font=("Courier", 11),
        )
        sb = ttk.Scrollbar(out_frame, command=self._output.yview)
        self._output.configure(yscrollcommand=sb.set)
        self._output.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    # ---------------------------------------------------------------- helpers

    def _log(self, text):
        text = text.strip()
        if not text:
            return
        self._output.configure(state="normal")
        self._output.insert("end", text + "\n")
        self._output.see("end")
        self._output.configure(state="disabled")

    def _set_enabled(self, enabled):
        state = "normal" if enabled else "disabled"
        for btn in (self._btn_save, self._btn_paste, self._btn_browse, self._btn_logout):
            btn.configure(state=state)

    def _run(self, fn):
        """Run fn in a background thread, capturing its print output."""
        if self._service is None:
            self._log("Not connected. Please restart the app.")
            return
        self._set_enabled(False)

        def worker():
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    fn()
            except Exception as exc:
                buf.write(f"Error: {exc}\n")
            msg = buf.getvalue()
            self.after(0, lambda: (self._log(msg), self._set_enabled(True)))

        threading.Thread(target=worker, daemon=True).start()

    # --------------------------------------------------------------- connect

    def _connect(self):
        self._log("Connecting to Google Drive...")
        self._set_enabled(False)

        def worker():
            try:
                svc = get_drive_service()
                fid = get_or_create_folder(svc)
                self._service = svc
                self._folder_id = fid
                msg = f"Ready. Using Drive folder '{FOLDER_NAME}'."
            except Exception as exc:
                msg = f"Connection failed: {exc}"
            self.after(0, lambda: (self._log(msg), self._set_enabled(True)))

        threading.Thread(target=worker, daemon=True).start()

    # --------------------------------------------------------- button handlers

    def _on_save(self):
        self._run(lambda: action_save(self._service, self._folder_id))

    def _on_paste(self):
        self._run(lambda: action_paste(self._service, self._folder_id))

    def _on_browse(self):
        if self._service is None:
            self._log("Not connected. Please restart the app.")
            return
        BrowseDialog(self, self._service, self._folder_id)

    def _on_logout(self):
        if not messagebox.askyesno("Log Out", "Delete the saved token and log out?"):
            return
        if not os.path.exists(TOKEN_FILE):
            self._log("No saved credentials found — already logged out.")
            return
        os.remove(TOKEN_FILE)
        self._log("Logged out. Restart the app to sign in again.")
        self._service = None
        self._folder_id = None
        self._set_enabled(False)


# ============================================================= BrowseDialog ==

class BrowseDialog(tk.Toplevel):
    def __init__(self, parent, service, folder_id):
        super().__init__(parent)
        self.title("Browse Recent Saves")
        self.resizable(False, False)
        self.grab_set()
        self._service = service
        self._folder_id = folder_id
        self._files = []
        self._build_ui()
        self._load()

    def _build_ui(self):
        tk.Label(self, text="Recent saves (newest first):", pady=8).pack(padx=15)

        frame = tk.Frame(self)
        frame.pack(fill="both", expand=True, padx=15)

        self._lb = tk.Listbox(
            frame, width=58, height=10,
            selectmode="single", font=("Courier", 11),
            activestyle="none",
        )
        sb = ttk.Scrollbar(frame, command=self._lb.yview)
        self._lb.configure(yscrollcommand=sb.set)
        self._lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        btn_frame = tk.Frame(self, pady=10)
        btn_frame.pack()

        self._btn_load = tk.Button(
            btn_frame, text="Load Selected",
            command=self._on_load, width=14, state="disabled",
        )
        self._btn_load.pack(side="left", padx=5)
        tk.Button(btn_frame, text="Cancel", command=self.destroy, width=10).pack(side="left", padx=5)

        self._status = tk.Label(self, text="Fetching items...", fg="gray")
        self._status.pack(pady=(0, 8))

    def _load(self):
        def fetch():
            files = list_recent_files(self._service, self._folder_id)
            rows = []
            for f in files:
                if f["mimeType"].startswith("image/"):
                    row = f"[image] {f['name']}"
                else:
                    raw = download_bytes(self._service, f["id"])
                    snippet = raw.decode("utf-8", errors="replace").replace("\n", " ")[:55]
                    suffix = "..." if len(raw) > 55 else ""
                    row = f"[text ] {snippet}{suffix}"
                rows.append(row)
            self._files = files
            self.after(0, lambda: self._populate(rows))

        threading.Thread(target=fetch, daemon=True).start()

    def _populate(self, rows):
        self._lb.delete(0, "end")
        for row in rows:
            self._lb.insert("end", row)
        if rows:
            self._lb.selection_set(0)
            self._btn_load.configure(state="normal")
            self._status.configure(text=f"{len(rows)} item(s) found.")
        else:
            self._status.configure(text="The folder is empty.")

    def _on_load(self):
        sel = self._lb.curselection()
        if not sel:
            return
        f = self._files[sel[0]]
        self._btn_load.configure(state="disabled")
        self._status.configure(text="Loading...")

        def do_load():
            data = download_bytes(self._service, f["id"])
            kind = "image" if f["mimeType"].startswith("image/") else "text"
            write_clipboard(kind, data)
            self.after(0, lambda: self._status.configure(
                text=f"Loaded '{f['name']}' into the clipboard."))
            self.after(1500, self.destroy)

        threading.Thread(target=do_load, daemon=True).start()


if __name__ == "__main__":
    App().mainloop()
