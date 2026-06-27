#!/usr/bin/env python3
"""
clipboard_drive_sync.py

A small macOS terminal utility that syncs the clipboard through a dedicated
Google Drive folder, so you can copy on one Mac and paste on another that is
signed in to the same Google account.

Supports plain text and images (the two most common clipboard types).

Authentication lives in the companion module drive_auth.py. You authorize
ONCE, then copy the generated token.json to your other Macs -- no per-device
login.

--------------------------------------------------------------------------
SETUP
--------------------------------------------------------------------------
Do this once, on one Mac:
  1. Go to https://console.cloud.google.com/ and create a project.
  2. In "APIs & Services" -> "Library", enable the "Google Drive API".
  3. In "APIs & Services" -> "Credentials", create an OAuth client ID of
     type "Desktop app".
  4. Download its JSON and save it next to these scripts as
     "credentials.json".
  5. Install dependencies:
         pip install -r requirements.txt
  6. Generate the shared token (opens a browser once):
         python3 drive_auth.py

On every Mac (including the first):
  7. Place credentials.json AND token.json next to these scripts.
  8. Run:
         python3 clipboard_drive_sync.py
     No browser prompt -- it uses the copied token and refreshes it silently.
"""

import io
import os
import datetime

# --- Google Drive ---------------------------------------------------------
from googleapiclient.http import MediaIoBaseUpload, MediaIoBaseDownload

# Authentication (browser flow + silent token reuse) lives here.
from drive_auth import get_drive_service, TOKEN_FILE

# --- macOS clipboard (PyObjC / AppKit) ------------------------------------
from AppKit import (
    NSPasteboard,
    NSPasteboardTypeString,
    NSPasteboardTypePNG,
    NSPasteboardTypeTIFF,
    NSBitmapImageRep,
    NSData,
)

# Integer value of the (deprecated-named but still valid) NSPNGFileType /
# NSBitmapImageFileTypePNG constant. Used to re-encode TIFF clipboard data
# as PNG.
NS_PNG_FILE_TYPE = 4

FOLDER_NAME = "ClipboardSync"


# ------------------------- Drive helpers ---------------------------------

def get_or_create_folder(service, name=FOLDER_NAME):
    """Find the sync folder by name, creating it if it doesn't exist."""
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
    folder = service.files().create(body=meta, fields="id").execute()
    return folder["id"]


def upload_bytes(service, folder_id, data, filename, mimetype):
    meta = {"name": filename, "parents": [folder_id]}
    media = MediaIoBaseUpload(io.BytesIO(data), mimetype=mimetype, resumable=False)
    service.files().create(body=meta, media_body=media, fields="id").execute()


def latest_file(service, folder_id):
    """Return the most recently modified file in the folder, or None."""
    resp = service.files().list(
        q=f"'{folder_id}' in parents and trashed = false",
        orderBy="modifiedTime desc",
        pageSize=1,
        fields="files(id, name, mimeType)",
    ).execute()
    files = resp.get("files", [])
    return files[0] if files else None


def list_recent_files(service, folder_id, n=10):
    """Return up to n most recently modified files in the folder."""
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


# ------------------------- Clipboard (macOS) -----------------------------

def read_clipboard():
    """Read the clipboard.

    Returns (kind, data, mimetype) where kind is 'text' or 'image', or
    (None, None, None) if there is nothing we can handle.
    """
    pb = NSPasteboard.generalPasteboard()

    # Prefer image data when it's present.
    png = pb.dataForType_(NSPasteboardTypePNG)
    if png is not None:
        return "image", bytes(png), "image/png"

    tiff = pb.dataForType_(NSPasteboardTypeTIFF)
    if tiff is not None:
        rep = NSBitmapImageRep.imageRepWithData_(tiff)
        png_data = rep.representationUsingType_properties_(NS_PNG_FILE_TYPE, None)
        return "image", bytes(png_data), "image/png"

    text = pb.stringForType_(NSPasteboardTypeString)
    if text is not None:
        return "text", text.encode("utf-8"), "text/plain"

    return None, None, None


def write_clipboard(kind, data):
    """Place text or image bytes onto the clipboard."""
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    if kind == "image":
        nsdata = NSData.dataWithBytes_length_(data, len(data))
        pb.setData_forType_(nsdata, NSPasteboardTypePNG)
    else:  # text
        pb.setString_forType_(data.decode("utf-8"), NSPasteboardTypeString)


# ------------------------- Actions ---------------------------------------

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


def action_browse(service, folder_id):
    files = list_recent_files(service, folder_id)
    if not files:
        print("  The folder is empty.")
        return

    print("  Recent saves (newest first):\n")
    for i, f in enumerate(files, 1):
        is_image = f["mimeType"].startswith("image/")
        tag = "image" if is_image else "text "
        if is_image:
            preview = f["name"]
        else:
            raw = download_bytes(service, f["id"])
            snippet = raw.decode("utf-8", errors="replace").replace("\n", " ")[:60]
            preview = snippet + ("..." if len(raw) > 60 else "")
        print(f"  {i:2}. [{tag}] {preview}")

    print()
    try:
        sel = input("  Enter number to load (or blank to cancel): ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return

    if not sel:
        return

    if not sel.isdigit() or not (1 <= int(sel) <= len(files)):
        print("  Invalid selection.")
        return

    f = files[int(sel) - 1]
    data = download_bytes(service, f["id"])
    kind = "image" if f["mimeType"].startswith("image/") else "text"
    write_clipboard(kind, data)
    print(f"  Loaded '{f['name']}' into the clipboard.")


def action_logout():
    if not os.path.exists(TOKEN_FILE):
        print("  No saved credentials found -- already logged out.")
        return False
    os.remove(TOKEN_FILE)
    print("  Logged out. token.json deleted.")
    print("  Run the app again and complete the browser login to reconnect.")
    return True


# ------------------------- Main loop -------------------------------------

def main():
    print("Authenticating with Google Drive...")
    service = get_drive_service()
    folder_id = get_or_create_folder(service)
    print(f"Ready. Using Drive folder '{FOLDER_NAME}'.\n")

    menu = (
        "Choose an option:\n"
        "  [s] Save clipboard  ->  Drive\n"
        "  [p] Paste latest    <-  Drive\n"
        "  [b] Browse recent saves\n"
        "  [l] Log out\n"
        "  [q] Quit\n"
        "> "
    )
    while True:
        try:
            choice = input(menu).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            break

        if choice == "s":
            action_save(service, folder_id)
        elif choice == "p":
            action_paste(service, folder_id)
        elif choice == "b":
            action_browse(service, folder_id)
        elif choice == "l":
            if action_logout():
                break
        elif choice == "q":
            print("Bye.")
            break
        else:
            print("  Unrecognized option.")
        print()


if __name__ == "__main__":
    main()
