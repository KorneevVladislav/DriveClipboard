#!/usr/bin/env python3
"""
clipboard_drive_gui_windows.py

Windows GUI for the Google Drive clipboard sync utility.

Setup (run once):
    pip install -r requirements_windows.txt
    python drive_auth.py          # opens browser, writes token.json

Run:
    python clipboard_drive_gui_windows.py
"""

import contextlib
import datetime
import io
import os
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import win32clipboard
import win32con
from PIL import Image, ImageGrab
from googleapiclient.http import MediaIoBaseUpload, MediaIoBaseDownload

from drive_auth import get_drive_service, TOKEN_FILE

# Enable HiDPI before the Tk window is created
try:
    from ctypes import windll
    windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

FOLDER_NAME = "ClipboardSync"


# ─── Clipboard (Windows) ──────────────────────────────────────────────────────

def read_clipboard():
    """Read the clipboard. Returns (kind, data, mimetype) or (None, None, None)."""
    # PIL handles all image formats the clipboard might contain
    img = ImageGrab.grabclipboard()
    if isinstance(img, Image.Image):
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return "image", buf.getvalue(), "image/png"

    win32clipboard.OpenClipboard()
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            text = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            return "text", text.encode("utf-8"), "text/plain"
    finally:
        win32clipboard.CloseClipboard()

    return None, None, None


def write_clipboard(kind, data):
    """Place text or image bytes onto the Windows clipboard."""
    win32clipboard.OpenClipboard()
    win32clipboard.EmptyClipboard()
    try:
        if kind == "image":
            img = Image.open(io.BytesIO(data))
            buf = io.BytesIO()
            img.save(buf, format="BMP")
            # CF_DIB is a BMP file minus the 14-byte file header
            win32clipboard.SetClipboardData(win32con.CF_DIB, buf.getvalue()[14:])
        else:
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, data.decode("utf-8"))
    finally:
        win32clipboard.CloseClipboard()


# ─── Drive helpers ────────────────────────────────────────────────────────────

def get_or_create_folder(service, name=FOLDER_NAME):
    resp = service.files().list(
        q=(f"name = '{name}' and "
           "mimeType = 'application/vnd.google-apps.folder' and trashed = false"),
        spaces="drive",
        fields="files(id, name)",
    ).execute()
    folders = resp.get("files", [])
    if folders:
        return folders[0]["id"]
    meta = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
    return service.files().create(body=meta, fields="id").execute()["id"]


def upload_bytes(service, folder_id, data, filename, mimetype):
    meta = {"name": filename, "parents": [folder_id]}
    media = MediaIoBaseUpload(io.BytesIO(data), mimetype=mimetype, resumable=False)
    service.files().create(body=meta, media_body=media, fields="id").execute()


def latest_file(service, folder_id):
    resp = service.files().list(
        q=f"'{folder_id}' in parents and trashed = false",
        orderBy="modifiedTime desc",
        pageSize=1,
        fields="files(id, name, mimeType)",
    ).execute()
    files = resp.get("files", [])
    return files[0] if files else None


def list_recent_files(service, folder_id, n=10):
    resp = service.files().list(
        q=f"'{folder_id}' in parents and trashed = false",
        orderBy="modifiedTime desc",
        pageSize=n,
        fields="files(id, name, mimeType)",
    ).execute()
    return resp.get("files", [])


def download_bytes(service, file_id):
    request = service.files().get_media(fileId=file_id)
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return buf.getvalue()


def action_save(service, folder_id):
    kind, data, mimetype = read_clipboard()
    if kind is None:
        print("  Clipboard is empty or an unsupported type (text/image only).")
        return
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    ext = "png" if kind == "image" else "txt"
    filename = f"clip-{stamp}.{ext}"
    upload_bytes(service, folder_id, data, filename, mimetype)
    print(f"  Saved {kind} to Drive as '{filename}'.")


def action_paste(service, folder_id):
    f = latest_file(service, folder_id)
    if f is None:
        print("  The folder is empty.")
        return
    data = download_bytes(service, f["id"])
    kind = "image" if f["mimeType"].startswith("image/") else "text"
    write_clipboard(kind, data)
    print(f"  Loaded '{f['name']}' into the clipboard.")


# ─── Main window ──────────────────────────────────────────────────────────────

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Google Clipboard Sync")
        self.resizable(False, False)
        self._service = None
        self._folder_id = None
        self._build_ui()
        self._connect()

    def _build_ui(self):
        tk.Label(
            self, text="Google Clipboard Sync",
            font=("Segoe UI", 16, "bold"), pady=12,
        ).pack(fill="x", padx=20)

        btn_frame = tk.Frame(self)
        btn_frame.pack(fill="x", padx=20, pady=(0, 4))

        self._btn_save = tk.Button(
            btn_frame, text="Save Clipboard  →  Drive",
            command=self._on_save, width=28, height=2,
            font=("Segoe UI", 10),
        )
        self._btn_save.pack(fill="x", pady=3)

        self._btn_paste = tk.Button(
            btn_frame, text="Paste Latest  ←  Drive",
            command=self._on_paste, width=28, height=2,
            font=("Segoe UI", 10),
        )
        self._btn_paste.pack(fill="x", pady=3)

        self._btn_browse = tk.Button(
            btn_frame, text="Browse Recent Saves",
            command=self._on_browse, width=28, height=2,
            font=("Segoe UI", 10),
        )
        self._btn_browse.pack(fill="x", pady=3)

        ttk.Separator(btn_frame).pack(fill="x", pady=8)

        self._btn_logout = tk.Button(
            btn_frame, text="Log Out",
            command=self._on_logout, width=28,
            font=("Segoe UI", 10),
        )
        self._btn_logout.pack(fill="x", pady=3)

        out_frame = tk.LabelFrame(self, text="Output", padx=8, pady=8,
                                  font=("Segoe UI", 9))
        out_frame.pack(fill="both", expand=True, padx=20, pady=(8, 16))

        self._output = tk.Text(
            out_frame, height=8, width=52, state="disabled",
            wrap="word", relief="flat", bg="#f5f5f5",
            font=("Consolas", 10),
        )
        sb = ttk.Scrollbar(out_frame, command=self._output.yview)
        self._output.configure(yscrollcommand=sb.set)
        self._output.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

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


# ─── Browse dialog ────────────────────────────────────────────────────────────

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
        tk.Label(self, text="Recent saves (newest first):",
                 font=("Segoe UI", 10), pady=8).pack(padx=15)

        frame = tk.Frame(self)
        frame.pack(fill="both", expand=True, padx=15)

        self._lb = tk.Listbox(
            frame, width=58, height=10,
            selectmode="single", font=("Consolas", 10),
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
            font=("Segoe UI", 10),
        )
        self._btn_load.pack(side="left", padx=5)
        tk.Button(
            btn_frame, text="Cancel", command=self.destroy, width=10,
            font=("Segoe UI", 10),
        ).pack(side="left", padx=5)

        self._status = tk.Label(self, text="Fetching items...", fg="gray",
                                font=("Segoe UI", 9))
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
