import getpass
import sys

import db


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: python backend/create_user.py <username>")
    username = sys.argv[1].strip()
    if not username:
        sys.exit("Username cannot be empty")
    password = getpass.getpass("Password: ")
    if len(password) < 8:
        sys.exit("Password must be at least 8 characters")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match")
    try:
        db.create_user(username, password)
    except ValueError as exc:
        sys.exit(str(exc))
    print(f"Created user {username!r}. Start the hub and log in at http://127.0.0.1:8000")


if __name__ == "__main__":
    main()