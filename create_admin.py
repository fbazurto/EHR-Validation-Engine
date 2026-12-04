# Creates the first administrator account. After that, admins create staff accounts
# (or approve access requests) from the admin page, and can promote another admin there.
#
# To run: venv\Scripts\python.exe create_admin.py
# The password is typed without being shown on screen.

import getpass
import sys

from fastapi import HTTPException
from sqlalchemy import text

import auth
from validation_service import engine


def main():
    with engine.connect() as conn:
        admins = conn.execute(text("SELECT COUNT(*) FROM users WHERE role = 'admin'")).scalar()
        if admins and "--another" not in sys.argv:
            print(f"There are already {admins} admin account(s). Add more from the admin page,")
            print("or run this again with --another if you are locked out of all of them.")
            return

        print("Create an administrator account")
        first = input("First name: ")
        last = input("Last name: ")
        email = input("Email: ")
        password = getpass.getpass(f"Password (at least {auth.PASSWORD_MIN} characters): ")
        if password != getpass.getpass("Type the password again: "):
            print("The passwords do not match. Nothing was created.")
            return
        try:
            auth.create_user(conn, first, last, email, password, role="admin", job_title="Administrator")
        except HTTPException as err:
            print(f"Not created: {err.detail}")
            return
        conn.commit()
        print(f"Admin account created for {email.strip().lower()}. Log in at http://127.0.0.1:8000/login")


if __name__ == "__main__":
    main()
