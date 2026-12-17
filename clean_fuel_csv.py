
import csv
from collections import defaultdict
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

INPUT_FILE = BASE_DIR / "fuel-prices-for-be-assessment.csv"
OUTPUT_FILE = BASE_DIR / "fuel-prices-cleaned.csv"
DUPLICATES_FILE = BASE_DIR / "fuel-duplicates-review.csv"
INVALID_FILE = BASE_DIR / "fuel-invalid-review.csv"
CONFLICTS_FILE = BASE_DIR / "fuel-conflicts-review.csv"

# United States: 50 states + Washington DC
US_STATES = set("""
AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD
MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC
SD TN TX UT VT VA WA WV WI WY DC
""".split())

# Canada: 10 provinces + 3 territories
CANADA_PROVINCES = set("""
AB BC MB NB NL NS NT NU ON PE QC SK YT
""".split())

VALID_REGIONS = US_STATES | CANADA_PROVINCES

IDENTITY_FIELDS = [
    "OPIS Truckstop ID",
    "Address",
    "City",
    "State",
    "Rack ID",
]

OUTPUT_COLUMNS = [
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
]


def normalize(value):
    """Normalize whitespace and remove surrounding spaces."""
    return " ".join(str(value or "").strip().split())


def write_csv(path, rows, extra_columns=None):
    """Write records to a CSV file."""
    columns = OUTPUT_COLUMNS + (extra_columns or [])

    with path.open(
        "w",
        newline="",
        encoding="utf-8"
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=columns,
            extrasaction="ignore",
        )

        writer.writeheader()
        writer.writerows(rows)


def main():

    if not INPUT_FILE.exists():
        raise FileNotFoundError(
            f"Original CSV not found: {INPUT_FILE}"
        )

    groups = defaultdict(list)
    invalid_rows = []
    conflicts = []

    original_count = 0
    excluded_regions = 0
    us_records = 0
    canada_records = 0

    required_columns = OUTPUT_COLUMNS

    # -------------------------------------------------
    # STEP 1: READ AND VALIDATE ORIGINAL CSV
    # -------------------------------------------------

    with INPUT_FILE.open(
        "r",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        reader = csv.DictReader(file)

        missing_columns = [
            column
            for column in required_columns
            if column not in (reader.fieldnames or [])
        ]

        if missing_columns:
            raise ValueError(
                f"Missing CSV columns: {missing_columns}"
            )

        for row in reader:

            original_count += 1

            row = {
                key: normalize(value)
                for key, value in row.items()
            }

            state = row["State"].upper()

            # -------------------------------------------------
            # STEP 2: INCLUDE USA AND CANADA
            # -------------------------------------------------

            if state not in VALID_REGIONS:
                excluded_regions += 1
                continue

            if state in US_STATES:
                us_records += 1
                country = "USA"
            else:
                canada_records += 1
                country = "Canada"

            # -------------------------------------------------
            # STEP 3: VALIDATE REQUIRED DATA
            # -------------------------------------------------

            try:

                for column in required_columns:
                    if not row.get(column):
                        raise ValueError(
                            f"Missing field: {column}"
                        )

                price = float(row["Retail Price"])

                if not 0 < price < float("inf"):
                    raise ValueError(
                        "Price must be a positive finite number"
                    )

                row["Retail Price"] = f"{price:.6f}"
                row["Country"] = country

            except (ValueError, TypeError) as error:

                invalid_row = dict(row)
                invalid_row["Review Reason"] = str(error)

                invalid_rows.append(invalid_row)
                continue

            # -------------------------------------------------
            # STEP 4: PHYSICAL STATION IDENTITY
            # -------------------------------------------------

            identity = tuple(
                row[field].casefold()
                for field in IDENTITY_FIELDS
            )

            groups[identity].append(row)

    # -------------------------------------------------
    # STEP 5: DETECT OPIS IDS WITH DIFFERENT LOCATIONS
    # -------------------------------------------------

    locations_by_id = defaultdict(set)

    for identity in groups:

        opis_id = identity[0]

        # Address, City, State, Rack ID
        physical_location = identity[1:]

        locations_by_id[opis_id].add(physical_location)

    conflicting_ids = {
        opis_id
        for opis_id, locations in locations_by_id.items()
        if len(locations) > 1
    }

    # -------------------------------------------------
    # STEP 6: SEPARATE LOCATION CONFLICTS
    # -------------------------------------------------

    for identity, records in groups.items():

        opis_id = identity[0]

        if opis_id in conflicting_ids:

            for row in records:

                conflict_row = dict(row)

                conflict_row["Review Reason"] = (
                    "Same OPIS ID is associated with "
                    "multiple physical locations"
                )

                conflicts.append(conflict_row)

    # -------------------------------------------------
    # STEP 7: CONSOLIDATE DUPLICATE PRICE RECORDS
    # -------------------------------------------------

    cleaned = []
    duplicate_review = []

    for identity, records in groups.items():

        opis_id = identity[0]

        # Never automatically merge conflicting locations.
        if opis_id in conflicting_ids:
            continue

        # Choose lowest supplied price.
        selected = min(
            records,
            key=lambda row: float(row["Retail Price"])
        )

        cleaned.append(selected)

        if len(records) > 1:

            for row in records:

                review_row = dict(row)

                if row is selected:
                    reason = "Selected lowest supplied price"
                    selected_flag = "Yes"
                else:
                    reason = (
                        "Repeated station record; "
                        "another record selected"
                    )
                    selected_flag = "No"

                review_row["Review Reason"] = reason
                review_row["Selected"] = selected_flag

                duplicate_review.append(review_row)

    # -------------------------------------------------
    # STEP 8: GENERATE OUTPUT FILES
    # -------------------------------------------------

    write_csv(
        OUTPUT_FILE,
        cleaned
    )

    write_csv(
        DUPLICATES_FILE,
        duplicate_review,
        ["Review Reason", "Selected"]
    )

    write_csv(
        INVALID_FILE,
        invalid_rows,
        ["Review Reason"]
    )

    write_csv(
        CONFLICTS_FILE,
        conflicts,
        ["Review Reason"]
    )

    # -------------------------------------------------
    # STEP 9: REPORT
    # -------------------------------------------------

    print("\n========== CSV CLEANING REPORT ==========")

    print(f"Original records: {original_count}")
    print(f"US records: {us_records}")
    print(f"Canadian records: {canada_records}")

    print(f"Unsupported region records: {excluded_regions}")

    print(f"Valid physical station groups: {len(groups)}")
    print(f"Clean station records: {len(cleaned)}")

    print(f"Duplicate review records: {len(duplicate_review)}")
    print(f"Invalid records: {len(invalid_rows)}")
    print(f"Location conflict records: {len(conflicts)}")

    print("\nGenerated files:")

    print(f"1. {OUTPUT_FILE.name}")
    print(f"2. {DUPLICATES_FILE.name}")
    print(f"3. {INVALID_FILE.name}")
    print(f"4. {CONFLICTS_FILE.name}")

    print("\nCSV cleaning completed successfully.")


if __name__ == "__main__":
    main()
