# add_unit_columns.py
# One-time script that adds unit conversion columns to the validation_events table.
# Run it once. Running it a second time will fail because the columns already exist.

import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

# Read the database credentials from the .env file
load_dotenv()

# Build the connection to the MySQL database
engine = create_engine(
    f"mysql+pymysql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}/{os.getenv('DB_NAME')}"
)

with engine.connect() as conn:
    # ALTER TABLE changes a table that already exists without deleting its rows.
    # The existing "value" column will now hold the NORMALIZED value
    # (the one the rules actually checked).
    # submitted_value holds exactly what the clinician typed in.
    conn.execute(text("ALTER TABLE validation_events ADD COLUMN submitted_value FLOAT"))

    # The unit the clinician typed, such as "C" or "lbs"
    conn.execute(text("ALTER TABLE validation_events ADD COLUMN submitted_unit VARCHAR(20)"))

    # The standard unit the value was converted to, such as "F" or "kg"
    conn.execute(text("ALTER TABLE validation_events ADD COLUMN normalized_unit VARCHAR(20)"))

    # commit() saves the changes permanently to the database
    conn.commit()
    print("Unit columns added to validation_events")
