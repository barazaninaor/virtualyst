"""Commands: set-login EMAIL, snapshot, watch, and qqq FOLDER. Logs on GitHub are public, so no amounts are printed."""
from __future__ import annotations

import argparse
import sys
from getpass import getpass
from pathlib import Path

from sqlalchemy import delete, insert

from virtualyst.auth import hash_password
from virtualyst.config import settings
from virtualyst.db import database, meta, users


def read_password(prompt: str) -> str:
    """Shows a star for each character on Windows. Elsewhere nothing is shown."""
    if sys.platform != "win32" or not sys.stdin.isatty():
        return getpass(prompt)
    import msvcrt
    print(prompt, end="", flush=True)
    typed = ""
    while (key := msvcrt.getwch()) not in "\r\n":
        if key == "\x03":
            print()
            raise KeyboardInterrupt
        if key in "\x00\xe0":  # an arrow or function key comes as two characters
            msvcrt.getwch()
        elif key == "\b":
            if typed:
                typed = typed[:-1]
                print("\b \b", end="", flush=True)
        elif key.isprintable():
            typed += key
            print("*", end="", flush=True)
    print()
    return typed


def set_login(email: str) -> None:
    password = read_password("Password (at least 9 characters): ")
    if password != read_password("Repeat password: "):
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
    try:
        ready = bool(service().quotes.expirations(settings()["account"]["benchmark"]))
    except Exception:
        ready = False
    print("Yahoo sends option prices here" if ready else "Yahoo sends no option prices here, so options keep their old price")


def watch() -> None:
    from virtualyst.main import service
    from virtualyst.watch import Watch
    service().seed()
    print(Watch(service()).run())


def qqq(folder: str) -> None:
    from virtualyst.qqq import send
    print(send(database(), Path(folder)))


def main() -> None:
    parser = argparse.ArgumentParser(prog="virtualyst")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("set-login", help="set the one login, replacing any previous one").add_argument("email")
    commands.add_parser("snapshot", help="save the value of every portfolio today")
    commands.add_parser("watch", help="one round of the cloud watch: manage trades, open new ones, send alerts")
    commands.add_parser("qqq", help="send the QQQ Daily summary at 23:30 Israel time").add_argument("folder")
    args = parser.parse_args()
    meta.create_all(database())
    if args.command == "set-login":
        set_login(args.email)
    elif args.command == "qqq":
        qqq(args.folder)
    else:
        {"snapshot": snapshot, "watch": watch}[args.command]()


if __name__ == "__main__":
    main()
