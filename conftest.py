# Shared pytest helpers for the login / patient / correction tests.
# These tests use the real MySQL database from .env (like test_validation.py does),
# so every user, patient, and reading they create is deleted again at the end.

import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import auth
from main import app
from validation_service import engine

PASSWORD = "pass1"   # 5 characters: the shortest allowed


class Tracker:
    """Remembers what a test created so it can all be removed afterwards."""

    def __init__(self):
        self.user_ids = []
        self.mrns = []
        self.emails = []

    def email(self, label="user"):
        address = f"pytest-{label}-{secrets.token_hex(4)}@example.com"
        self.emails.append(address)
        return address

    def user(self, role, status="active", password=PASSWORD, must_change=False):
        """Creates a user straight in the database and returns {"id", "email", "password", "role"}."""
        email = self.email(role)
        with engine.connect() as conn:
            user_id = auth.create_user(conn, "Test", role.capitalize(), email, password, role=role,
                                       status=status, must_change_password=must_change)
            conn.commit()
        self.user_ids.append(user_id)
        return {"id": user_id, "email": email, "password": password, "role": role}

    def client(self, user=None):
        """A browser of its own (its own cookies). Logged in as user when given."""
        c = TestClient(app)
        if user is not None:
            r = c.post("/auth/login", json={"email": user["email"], "password": user["password"]})
            assert r.status_code == 200, r.text
        return c

    def patient(self, client, first="Ana", last=None, dob="1981-03-14", sex="F"):
        """Creates a patient through the API (confirming past any match warning)."""
        last = last or "Testpatient" + secrets.choice("abcdefghij") * 3
        r = client.post("/patients", json={"first_name": first, "last_name": last,
                                           "dob": dob, "sex": sex, "confirm_new": True})
        assert r.status_code == 200, r.text
        self.mrns.append(r.json()["mrn"])
        return r.json()

    def cleanup(self):
        with engine.begin() as conn:
            # Accounts made through the sign-up endpoints are found by their test email
            for email in self.emails:
                row = conn.execute(text("SELECT id FROM users WHERE email = :e"), {"e": email}).scalar()
                if row and row not in self.user_ids:
                    self.user_ids.append(row)
            # Patients created by test users (including ones a test made without the helper)
            if self.user_ids:
                ids = {f"u{i}": uid for i, uid in enumerate(self.user_ids)}
                placeholders = ", ".join(f":{k}" for k in ids)
                for mrn in conn.execute(text(f"SELECT mrn FROM patients WHERE created_by_user_id IN ({placeholders})"), ids).scalars():
                    if mrn not in self.mrns:
                        self.mrns.append(mrn)
                conn.execute(text(f"DELETE FROM validation_events WHERE entered_by_user_id IN ({placeholders})"), ids)
                conn.execute(text(f"DELETE FROM activation_codes WHERE created_by_user_id IN ({placeholders})"), ids)
                conn.execute(text(f"DELETE FROM patient_merges WHERE merged_by_user_id IN ({placeholders})"), ids)
                conn.execute(text(f"DELETE FROM users WHERE id IN ({placeholders})"), ids)
            for mrn in self.mrns:
                conn.execute(text("DELETE FROM validation_events WHERE patient_id = :m"), {"m": mrn})
                pid = conn.execute(text("SELECT id FROM patients WHERE mrn = :m"), {"m": mrn}).scalar()
                if pid:
                    conn.execute(text("DELETE FROM activation_codes WHERE patient_id = :p"), {"p": pid})
                    conn.execute(text("DELETE FROM patient_edits WHERE patient_id = :p"), {"p": pid})
                    conn.execute(text("UPDATE patients SET merged_into = NULL WHERE merged_into = :p"), {"p": pid})
            for mrn in self.mrns:
                conn.execute(text("DELETE FROM patients WHERE mrn = :m"), {"m": mrn})


@pytest.fixture
def made():
    tracker = Tracker()
    yield tracker
    tracker.cleanup()
