"""Set, change or remove the shared InvoiceIQ password.

    python tools/set_password.py            # prompts (twice) for the new password
    python tools/set_password.py --remove   # turn password protection off again

Stored as a salted hash in backend/auth.json. No restart needed. Setting a new password signs everyone out.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import auth  # noqa: E402
from app.core.config import settings  # noqa: E402

MIN_LEN = 8


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--remove", action="store_true", help="remove the password (the app becomes open again)")
    args = ap.parse_args()
    path = settings.auth_file
    if args.remove:
        print("Password removed - the app is OPEN." if auth.remove_password(path) else "No password was set.")
        return 0
    pw = getpass.getpass("New password: ")
    if len(pw) < MIN_LEN:
        print(f"Too short: use at least {MIN_LEN} characters (a few words is easy to remember and hard to guess).")
        return 1
    if getpass.getpass("Repeat it: ") != pw:
        print("The two entries differ - nothing changed.")
        return 1
    auth.set_password(path, pw)
    print(f"Password set ({path}). Everyone who was signed in must sign in again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
