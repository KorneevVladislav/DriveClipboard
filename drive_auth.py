#!/usr/bin/env python3
"""
drive_auth.py

Centralized Google Drive authentication for clipboard_drive_sync.py.

The idea: authorize ONCE on one Mac, then copy the resulting token.json to
every other Mac. After that, no device ever has to do the browser login or
manually obtain anything -- they all load the shared token and refresh it
silently in the background.

(Why not a service account / API key? A Google service account has no Drive
storage of its own and a plain API key can't touch private files, so neither
can stand in for a personal account. A copied OAuth token is the supported
way to give your own devices headless access to your own Drive.)

Two ways to use this file:

  * One-time setup -- run it directly on a single machine:
        python3 drive_auth.py
    This opens the browser, you approve access, and it writes token.json.
    Then copy token.json (and credentials.json) to your other Macs.

  * As a library, imported by clipboard_drive_sync.py:
        from drive_auth import get_drive_service
        service = get_drive_service()
    Loads token.json, refreshes it silently if expired, returns a ready
    Drive service. It only falls back to the browser flow if there is no
    token yet.

SECURITY NOTE: token.json grants access to your Drive (limited to files this
app creates). Treat it like a password -- keep it private and never commit it
to a public repo.
"""

import os
import sys

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# "drive.file" only grants access to files this app creates, keeping it away
# from the rest of your Drive. Must match the scope used in the main program.
SCOPES = ["https://www.googleapis.com/auth/drive.file"]

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS_FILE = os.path.join(SCRIPT_DIR, "credentials.json")
TOKEN_FILE = os.path.join(SCRIPT_DIR, "token.json")


def _load_token():
    if os.path.exists(TOKEN_FILE):
        return Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    return None


def _save_token(creds):
    with open(TOKEN_FILE, "w") as f:
        f.write(creds.to_json())


def _run_browser_flow():
    """Interactive consent. Needs credentials.json. Writes token.json."""
    if not os.path.exists(CREDENTIALS_FILE):
        sys.exit(
            f"Missing {CREDENTIALS_FILE}\n"
            "Download an OAuth 'Desktop app' client secret from the Google "
            "Cloud Console and save it next to this script before running setup."
        )
    flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
    creds = flow.run_local_server(port=0)
    _save_token(creds)
    return creds


def get_drive_service(allow_browser=True):
    """Return an authorized Drive service.

    Order of preference:
      1. Use the cached token.json, refreshing it silently if it has expired.
      2. If there is no token and allow_browser is True, run the one-time
         browser consent flow to create one.

    On every device after the first, only step 1 runs -- no browser, no
    manual steps -- as long as token.json has been copied over.
    """
    creds = _load_token()

    if creds and creds.valid:
        return build("drive", "v3", credentials=creds)

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _save_token(creds)
        return build("drive", "v3", credentials=creds)

    if allow_browser:
        creds = _run_browser_flow()
        return build("drive", "v3", credentials=creds)

    sys.exit(
        f"No valid token found at {TOKEN_FILE}.\n"
        "Run 'python3 drive_auth.py' on one machine to create it, then copy "
        "token.json next to this script."
    )


def main():
    """One-time setup: run the browser flow and write token.json."""
    print("Starting Google authorization...\n")

    existing = _load_token()
    if existing and (existing.valid or (existing.expired and existing.refresh_token)):
        print(f"A usable token already exists at:\n  {TOKEN_FILE}")
        ans = input("Regenerate it anyway? [y/N] ").strip().lower()
        if ans != "y":
            print("Keeping the existing token. Nothing to do.")
            return

    _run_browser_flow()
    print(f"\nDone -- wrote {TOKEN_FILE}")
    print("\nNext: copy token.json (and credentials.json) onto your other Macs,")
    print("place them beside clipboard_drive_sync.py, and those devices will")
    print("connect with no further login.")


if __name__ == "__main__":
    main()
