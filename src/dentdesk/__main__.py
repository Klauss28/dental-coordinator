"""python -m dentdesk [serve|add-user]"""

import argparse
import getpass
import sqlite3

import uvicorn

from . import auth, config
from .db import connect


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


def main() -> None:
    parser = argparse.ArgumentParser(prog="dentdesk")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="start the desk on this computer")
    serve.add_argument("--port", type=int, default=config.DEFAULT_PORT)
    add = commands.add_parser("add-user", help="add a person; asks for the password")
    add.add_argument("clinic", help="short name of the clinic, for example demo-tirana")
    add.add_argument("username")
    add.add_argument("name")
    add.add_argument("role", choices=["dentist", "desk"])
    args = parser.parse_args()

    if args.command == "add-user":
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
