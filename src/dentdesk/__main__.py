"""python -m dentdesk [demo|serve|add-user]"""

import argparse
import asyncio
import getpass
import os
import secrets
import shutil
import sqlite3
from pathlib import Path

import uvicorn

from . import auth, config, demo
from .app import create_app
from .db import connect
from .story import Story


def _add_user(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    db = connect()
    try:
        clinic = db.execute("SELECT id FROM clinics WHERE slug = ?", (args.clinic,)).fetchone()
        if clinic is None:
            parser.exit(1, "There is no clinic with this short name.\n")
        password = getpass.getpass("New password: ")
        if len(password) < auth.MIN_PASSWORD:
            parser.exit(1, f"Use at least {auth.MIN_PASSWORD} characters.\n")
        if password != getpass.getpass("Again: "):
            parser.exit(1, "The two passwords are not the same.\n")
        with db:
            db.execute(
                """INSERT INTO users (clinic_id, username, name, role, password_hash)
                   VALUES (?, ?, ?, ?, ?)""",
                (clinic["id"], args.username, args.name, args.role, auth.hash_password(password)),
            )
    except sqlite3.IntegrityError:
        parser.exit(1, "This user name is taken.\n")
    finally:
        db.close()
    print("Added.")


async def _claim(port: int) -> None:
    (await asyncio.start_server(lambda reader, writer: None, "127.0.0.1", port)).close()


def _demo(port: int, stay: bool) -> None:
    """A fresh made-up database in data/demo, the story, and then the desk to look at."""
    try:
        asyncio.run(_claim(port))  # before anything is written: is the port free?
    except OSError:
        raise SystemExit(f"Port {port} is in use. Choose another one with --port.") from None
    folder = Path("data") / "demo"
    shutil.rmtree(folder, ignore_errors=True)  # only ever holds the last demo
    for name in ("DENTDESK_HOSTS", "DENTDESK_MEDIA", "DENTDESK_TODAY"):
        os.environ.pop(name, None)
    os.environ.update(
        DENTDESK_DB=str(folder / "demo.db"),
        DENTDESK_FILES=str(folder / "files"),
        DENTDESK_BASE_URL=f"http://127.0.0.1:{port}",
        DENTDESK_SIMULATOR="1",
        WHATSAPP_APP_SECRET=secrets.token_hex(16),
    )
    db = connect()
    demo.fill(db)
    db.close()
    app = create_app()
    Story(app, os.environ["WHATSAPP_APP_SECRET"]).run()
    print("\nEverything above is made up. Nothing left this computer.")
    if not stay:
        return
    print(f"\nOpen     {config.base_url()}")
    print("Sign in  dentist.tirana or desk.tirana (other clinic: dentist.durres, desk.durres)")
    print(f"Password {demo.DEMO_PASSWORD}")
    print("Stop     Ctrl+C\n")
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, log_level="warning")


def main() -> None:
    parser = argparse.ArgumentParser(prog="dentdesk")
    commands = parser.add_subparsers(dest="command", required=True)
    show = commands.add_parser("demo", help="play the made-up story, then open the desk")
    show.add_argument("--port", type=int, default=config.DEFAULT_PORT)
    show.add_argument("--no-serve", action="store_true", help="stop after the story")
    serve = commands.add_parser("serve", help="start the desk on this computer")
    serve.add_argument("--port", type=int, default=config.DEFAULT_PORT)
    add = commands.add_parser("add-user", help="add a person; asks for the password")
    add.add_argument("clinic", help="short name of the clinic, for example demo-tirana")
    add.add_argument("username")
    add.add_argument("name")
    add.add_argument("role", choices=["dentist", "desk"])
    args = parser.parse_args()

    if args.command == "demo":
        _demo(args.port, stay=not args.no_serve)
    elif args.command == "add-user":
        _add_user(args, parser)
    else:
        # No access log: upload links and WhatsApp's verify token are part of addresses.
        uvicorn.run(
            "dentdesk.app:create_app",
            factory=True,
            host="127.0.0.1",
            port=args.port,
            access_log=False,
        )


if __name__ == "__main__":
    main()
