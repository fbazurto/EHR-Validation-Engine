# One-time script that adds the duplicate detection columns to validation_events.
# Run it once. Running it a second time fails because the columns already exist.

import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()

engine = create_engine(
    f"mysql+pymysql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}/{os.getenv('DB_NAME')}"
)

with engine.connect() as conn:
# patient_id is needed to compare readings for the same patient.
    # The dashboard endpoints never return this column.
    conn.execute(text("ALTER TABLE validation_events ADD COLUMN patient_id VARCHAR(50)"))

    # The answer from DuplicateDetector, for example "probable_duplicate"
    conn.execute(text("ALTER TABLE validation_events ADD COLUMN duplicate_status VARCHAR(30)"))

    # The id of the earlier row that the new reading matched (empty when no match)
    conn.execute(text("ALTER TABLE validation_events ADD COLUMN matched_event_id INT"))

    conn.commit()
    print("Duplicate columns added to validation_events")