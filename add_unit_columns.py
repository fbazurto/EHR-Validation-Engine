# One-time script that adds unit conversion columns to the validation_events table.
# Run it once. Running it a second time will fail because the columns already exist.

import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()

engine = create_engine(
    f"mysql+pymysql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}/{os.getenv('DB_NAME')}"
)

with engine.connect() as conn:
# value now holds the normalized value; submitted_value holds what was typed.
    conn.execute(text("ALTER TABLE validation_events ADD COLUMN submitted_value FLOAT"))

    # The unit the clinician typed, such as "C" or "lbs"
    conn.execute(text("ALTER TABLE validation_events ADD COLUMN submitted_unit VARCHAR(20)"))

    # The standard unit the value was converted to, such as "F" or "kg"
    conn.execute(text("ALTER TABLE validation_events ADD COLUMN normalized_unit VARCHAR(20)"))

    conn.commit()
    print("Unit columns added to validation_events")
