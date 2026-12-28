"""Commands: set-login EMAIL, and snapshot. Logs on GitHub are public, so no amounts are printed."""
from __future__ import annotations

import argparse
import sys
from getpass import getpass

from sqlalchemy import delete, insert

from virtualyst.auth import hash_password
from virtualyst.db import database, meta, users


def set_login(email: str) -> None:
    password = getpass("Password (at least 9 characters): ")
    if password != getpass("Repeat password: "):
        sys.exit("The passwords do not match")
    try:
        hashed = hash_password(password)
    except ValueError as error:
        sys.exit(str(error))
    with database().begin() as db:
        db.execute(delete(users))
        db.execute(insert(users).values(username=email.strip().lower(), password_hash=hashed))
    print("Saved. This is now the only login")


def snapshot() -> None:
    from virtualyst.main import service
    service().seed()
    found = service().overview()
    if not found["prices"]:
        sys.exit("No prices, so nothing was saved")
    print(f"Checked {len(found['portfolios'])} portfolios")


def main() -> None:
    parser = argparse.ArgumentParser(prog="virtualyst")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("set-login", help="set the one login, replacing any previous one").add_argument("email")
    commands.add_parser("snapshot", help="save the value of every portfolio today")
    args = parser.parse_args()
    meta.create_all(database())
    set_login(args.email) if args.command == "set-login" else snapshot()


if __name__ == "__main__":
    main()
