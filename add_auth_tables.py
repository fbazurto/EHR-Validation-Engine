# One-time script that adds everything the login system needs:
#   users             -> every account (patients, clinicians, admins)
#   patients          -> patient records with an automatically assigned MRN
#   sessions          -> who is logged in right now
#   activation_codes  -> one-time codes that link a patient account to a patient record
#   patient_merges    -> a permanent record of every duplicate-patient merge
#   patient_edits     -> a permanent record of every change to a patient's name, DOB, or sex
# and new columns on validation_events for "who entered this" and corrections.
#
# Safe to run more than once: tables use CREATE TABLE IF NOT EXISTS, and each new
# column is only added if it is not already there.
# To run: venv\Scripts\python.exe add_auth_tables.py

from sqlalchemy import text

from validation_service import engine


TABLES = [
    # patients
    # mrn: random 8-digit number assigned by the system (never typed by a person)
    # merged_into: set when an admin merges this record into another one.
    #              A merged record is kept (never deleted) but hidden from searches.
    """
    CREATE TABLE IF NOT EXISTS patients (
        id INT AUTO_INCREMENT PRIMARY KEY,
        mrn VARCHAR(12) NOT NULL UNIQUE,
        first_name VARCHAR(60) NOT NULL,
        last_name VARCHAR(60) NOT NULL,
        dob DATE NOT NULL,
        sex VARCHAR(1) NOT NULL,
        created_by_user_id INT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        merged_into INT NULL,
        INDEX idx_patients_last (last_name),
        INDEX idx_patients_dob (dob)
    )
    """,
    # users
    # role:   physician (also covers NPs and PAs), rn, lvn, cna, patient, admin
    # status: active, pending (waiting for admin approval), deactivated
    # password_hash: a bcrypt hash. The password itself is never stored.
    # must_change_password: set when an admin creates the account with a temporary password
    # patient_id: for patient accounts, the patient record this account may see
    # failed_logins / locked_until: lock the account for 15 minutes after 5 wrong passwords
    """
    CREATE TABLE IF NOT EXISTS users (
        id INT AUTO_INCREMENT PRIMARY KEY,
        first_name VARCHAR(60) NOT NULL,
        last_name VARCHAR(60) NOT NULL,
        email VARCHAR(254) NOT NULL UNIQUE,
        password_hash VARCHAR(100) NOT NULL,
        role VARCHAR(20) NOT NULL,
        job_title VARCHAR(80) NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'active',
        must_change_password BOOLEAN NOT NULL DEFAULT FALSE,
        patient_id INT NULL UNIQUE,
        failed_logins INT NOT NULL DEFAULT 0,
        locked_until DATETIME NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        approved_by_user_id INT NULL,
        approved_at DATETIME NULL,
        FOREIGN KEY (patient_id) REFERENCES patients(id)
    )
    """,
    # sessions
    # token_hash: SHA-256 of the random token in the browser cookie. Only the hash is
    # stored, so someone who reads this table still cannot log in as anyone.
    # last_seen: updated on every request; sessions idle for 30 minutes expire.
    """
    CREATE TABLE IF NOT EXISTS sessions (
        token_hash CHAR(64) PRIMARY KEY,
        user_id INT NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        last_seen DATETIME DEFAULT CURRENT_TIMESTAMP,
        INDEX idx_sessions_user (user_id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """,
    # activation codes
    # code_hash: SHA-256 of the code given to the patient. Codes work once and
    # expire after 30 days. used_at / used_by_user_id record who redeemed it.
    """
    CREATE TABLE IF NOT EXISTS activation_codes (
        id INT AUTO_INCREMENT PRIMARY KEY,
        code_hash CHAR(64) NOT NULL UNIQUE,
        patient_id INT NOT NULL,
        created_by_user_id INT NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        expires_at DATETIME NOT NULL,
        used_at DATETIME NULL,
        used_by_user_id INT NULL,
        FOREIGN KEY (patient_id) REFERENCES patients(id)
    )
    """,
    # patient merges
    """
    CREATE TABLE IF NOT EXISTS patient_merges (
        id INT AUTO_INCREMENT PRIMARY KEY,
        kept_patient_id INT NOT NULL,
        merged_patient_id INT NOT NULL,
        kept_mrn VARCHAR(12) NOT NULL,
        merged_mrn VARCHAR(12) NOT NULL,
        readings_moved INT NOT NULL,
        reason TEXT NOT NULL,
        merged_by_user_id INT NOT NULL,
        merged_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # patient edits
    # changes: JSON text, {"last_name": {"from": "Alba", "to": "Gloria"}, ...}
    #          (only the fields that changed). The MRN is never edited.
    """
    CREATE TABLE IF NOT EXISTS patient_edits (
        id INT AUTO_INCREMENT PRIMARY KEY,
        patient_id INT NOT NULL,
        changes TEXT NOT NULL,
        reason TEXT NOT NULL,
        edited_by_user_id INT NOT NULL,
        edited_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        INDEX idx_patient_edits_patient (patient_id),
        FOREIGN KEY (patient_id) REFERENCES patients(id)
    )
    """,
]

# New columns on validation_events: (name, definition)
EVENT_COLUMNS = [
    # Who filed this reading. Readings filed before logins existed stay NULL ("unknown").
    ("entered_by_user_id", "INT NULL"),
    # "filed" = the current value. "corrected" = replaced by a later correction (kept, never deleted).
    ("status", "VARCHAR(20) NOT NULL DEFAULT 'filed'"),
    # For a correction: the id of the reading it replaces
    ("corrects_event_id", "INT NULL"),
    # For a correction: the reason chosen from the list, plus the free-text note
    ("correction_reason", "VARCHAR(40) NULL"),
    ("correction_note", "TEXT NULL"),
    # For a correction: who signed it (re-entered their password) and when (server clock)
    ("signed_by_user_id", "INT NULL"),
    ("signed_at", "DATETIME NULL"),
    # For a correction: when the ORIGINAL measurement was taken, so trend charts plot the
    # corrected value at the right time. NULL means "the same as timestamp".
    ("measured_at", "DATETIME NULL"),
]

# Indexes that keep patient history and per-person entry logs fast
EVENT_INDEXES = [
    ("idx_events_patient", "patient_id"),
    ("idx_events_entered_by", "entered_by_user_id"),
]


def column_exists(conn, table, column):
    return conn.execute(text("""
        SELECT COUNT(*) FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c
    """), {"t": table, "c": column}).scalar() > 0


def index_exists(conn, table, index):
    return conn.execute(text("""
        SELECT COUNT(*) FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND INDEX_NAME = :i
    """), {"t": table, "i": index}).scalar() > 0


def run():
    with engine.connect() as conn:
        for sql in TABLES:
            conn.execute(text(sql))
        print("Tables ready: patients, users, sessions, activation_codes, patient_merges, patient_edits")

        for name, definition in EVENT_COLUMNS:
            if column_exists(conn, "validation_events", name):
                print(f"  validation_events.{name} already exists")
            else:
                conn.execute(text(f"ALTER TABLE validation_events ADD COLUMN {name} {definition}"))
                print(f"  added validation_events.{name}")

        for index_name, column in EVENT_INDEXES:
            if not index_exists(conn, "validation_events", index_name):
                conn.execute(text(f"CREATE INDEX {index_name} ON validation_events ({column})"))
                print(f"  added index {index_name}")

        conn.commit()
        print("Done. Next: venv\\Scripts\\python.exe create_admin.py")


if __name__ == "__main__":
    run()
