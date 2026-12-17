
import csv
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from stations.models import FuelStation


REQUIRED_COLUMNS = {
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
}

BATCH_SIZE = 500


def clean_text(value):
    """Normalize whitespace."""
    return " ".join(str(value or "").strip().split())


def physical_identity(opis_id, address, city, state, rack_id):
    """
    Identify a physical station independently of its display name.

    Identical station names at different locations remain separate.
    """
    return (
        opis_id,
        clean_text(address).casefold(),
        clean_text(city).casefold(),
        clean_text(state).upper(),
        rack_id,
    )


def parse_positive_integer(value, field_name):
    value = clean_text(value)

    if not value:
        raise ValueError(f"{field_name} is missing")

    try:
        result = int(value)
    except (ValueError, TypeError):
        raise ValueError(f"Invalid {field_name}: {value}")

    if result < 0:
        raise ValueError(f"{field_name} cannot be negative")

    return result


def parse_price(value):
    try:
        price = Decimal(clean_text(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"Invalid fuel price: {value}")

    if not price.is_finite() or price <= 0:
        raise ValueError(f"Invalid positive fuel price: {value}")

    # Matches the model's DecimalField(max_digits=8, decimal_places=5).
    if price >= Decimal("1000"):
        raise ValueError(f"Fuel price exceeds model capacity: {value}")

    return price.quantize(Decimal("0.00001"))


def coordinate_distance_degrees(first, second):
    """Simple consistency check for duplicate database coordinates."""
    return max(
        abs(first.latitude - second.latitude),
        abs(first.longitude - second.longitude),
    )


class Command(BaseCommand):
    help = (
        "Import cleaned fuel station CSV records into the "
        "FuelStation database without duplicating physical stations."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            default="fuel-prices-cleaned.csv",
            help="CSV file path, relative to project root or absolute.",
        )

        parser.add_argument(
            "--batch-size",
            type=int,
            default=BATCH_SIZE,
        )

        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate and report without changing the database.",
        )

    def handle(self, *args, **options):

        file_path = Path(options["file"])

        if not file_path.is_absolute():
            file_path = Path(settings.BASE_DIR) / file_path

        batch_size = options["batch_size"]

        if batch_size < 1:
            raise CommandError("Batch size must be greater than zero.")

        if not file_path.exists():
            raise CommandError(
                f"CSV file does not exist: {file_path}"
            )

        # -------------------------------------------------
        # STEP 1: READ AND VALIDATE CSV
        # -------------------------------------------------

        stations_by_identity = {}

        input_count = 0
        invalid_count = 0

        with file_path.open(
            "r",
            newline="",
            encoding="utf-8-sig",
        ) as csv_file:

            reader = csv.DictReader(csv_file)

            missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])

            if missing:
                raise CommandError(
                    f"Missing CSV columns: {sorted(missing)}"
                )

            for line_number, row in enumerate(reader, start=2):

                input_count += 1

                try:
                    opis_id = parse_positive_integer(
                        row["OPIS Truckstop ID"],
                        "OPIS ID",
                    )

                    name = clean_text(row["Truckstop Name"])
                    address = clean_text(row["Address"])
                    city = clean_text(row["City"])
                    state = clean_text(row["State"]).upper()

                    rack_value = clean_text(row["Rack ID"])

                    rack_id = (
                        parse_positive_integer(rack_value, "Rack ID")
                        if rack_value
                        else None
                    )

                    price = parse_price(row["Retail Price"])

                    if not name or not address or not city:
                        raise ValueError(
                            "Station name, address and city are required"
                        )

                    if len(name) > 255:
                        raise ValueError("Station name exceeds 255 characters")

                    if len(address) > 500:
                        raise ValueError("Address exceeds 500 characters")

                    if len(city) > 100:
                        raise ValueError("City exceeds 100 characters")

                    if len(state) != 2:
                        raise ValueError(
                            f"Invalid state/province code: {state}"
                        )

                    identity = physical_identity(
                        opis_id,
                        address,
                        city,
                        state,
                        rack_id,
                    )

                    record = {
                        "opis_id": opis_id,
                        "name": name,
                        "address": address,
                        "city": city,
                        "state": state,
                        "rack_id": rack_id,
                        "price_per_gallon": price,
                    }

                    # Defensive duplicate handling:
                    # retain the lowest supplied price.
                    existing = stations_by_identity.get(identity)

                    if (
                        existing is None
                        or price < existing["price_per_gallon"]
                    ):
                        stations_by_identity[identity] = record

                except (ValueError, TypeError) as error:
                    invalid_count += 1

                    self.stderr.write(
                        f"CSV line {line_number} skipped: {error}"
                    )

        records = list(stations_by_identity.values())

        if not records:
            raise CommandError(
                "No valid station records were found. "
                "Database was not changed."
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Validated {len(records)} physical stations "
                f"from {input_count} CSV records."
            )
        )

        # -------------------------------------------------
        # STEP 2: DRY RUN
        # -------------------------------------------------

        if options["dry_run"]:
            self.stdout.write(
                self.style.WARNING(
                    "DRY RUN: No database changes were made."
                )
            )

            self.stdout.write(
                f"Invalid CSV rows: {invalid_count}"
            )

            return

        # -------------------------------------------------
        # STEP 3: DATABASE UPSERT
        # -------------------------------------------------

        created_count = 0
        updated_count = 0
        merged_count = 0

        now = timezone.now()

        with transaction.atomic():

            # Lock existing records where supported.
            existing_records = list(
                FuelStation.objects.select_for_update().all()
            )

            existing_by_identity = defaultdict(list)

            for station in existing_records:

                identity = physical_identity(
                    station.opis_id,
                    station.address,
                    station.city,
                    station.state,
                    station.rack_id,
                )

                existing_by_identity[identity].append(station)

            to_create = []
            to_update = []
            to_delete = []

            for record in records:

                identity = physical_identity(
                    record["opis_id"],
                    record["address"],
                    record["city"],
                    record["state"],
                    record["rack_id"],
                )

                matches = existing_by_identity.get(identity, [])

                if not matches:

                    to_create.append(
                        FuelStation(
                            **record,
                            updated_at=now,
                        )
                    )

                    created_count += 1
                    continue

                # Preserve an existing verified coordinate pair.
                # Never replace it with null values from the CSV.
                coordinate_matches = [
                    station
                    for station in matches
                    if (
                        station.latitude is not None
                        and station.longitude is not None
                    )
                ]

                if len(coordinate_matches) > 1:

                    reference = coordinate_matches[0]

                    for other in coordinate_matches[1:]:

                        difference = coordinate_distance_degrees(
                            reference,
                            other,
                        )

                        if difference > 0.0005:
                            raise CommandError(
                                "Conflicting coordinates found for "
                                f"physical station {identity}. "
                                "Database transaction cancelled."
                            )

                # Prefer a record that already has coordinates.
                canonical = (
                    coordinate_matches[0]
                    if coordinate_matches
                    else matches[0]
                )

                canonical.name = record["name"]
                canonical.address = record["address"]
                canonical.city = record["city"]
                canonical.state = record["state"]
                canonical.rack_id = record["rack_id"]
                canonical.price_per_gallon = record[
                    "price_per_gallon"
                ]
                canonical.updated_at = now

                to_update.append(canonical)

                # Remove redundant DB records only after coordinate
                # consistency has been checked.
                for duplicate in matches:

                    if duplicate.pk != canonical.pk:
                        to_delete.append(duplicate)

                updated_count += 1
                merged_count += max(0, len(matches) - 1)

            # Delete redundant physical duplicates.
            if to_delete:
                FuelStation.objects.filter(
                    pk__in=[station.pk for station in to_delete]
                ).delete()

            # Efficient batch writes.
            if to_create:
                FuelStation.objects.bulk_create(
                    to_create,
                    batch_size=batch_size,
                )

            if to_update:
                FuelStation.objects.bulk_update(
                    to_update,
                    fields=[
                        "name",
                        "address",
                        "city",
                        "state",
                        "rack_id",
                        "price_per_gallon",
                        "updated_at",
                    ],
                    batch_size=batch_size,
                )

        # -------------------------------------------------
        # STEP 4: IMPORT REPORT
        # -------------------------------------------------

        total_count = FuelStation.objects.count()

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                "========== STATION IMPORT COMPLETE =========="
            )
        )

        self.stdout.write(f"CSV records read: {input_count}")
        self.stdout.write(f"Invalid CSV records: {invalid_count}")
        self.stdout.write(f"Unique physical stations: {len(records)}")
        self.stdout.write(f"New stations created: {created_count}")
        self.stdout.write(f"Existing stations updated: {updated_count}")
        self.stdout.write(f"Redundant database records merged: {merged_count}")
        self.stdout.write(f"Total database stations: {total_count}")

        self.stdout.write(
            self.style.SUCCESS(
                "Existing station coordinates were preserved."
            )
        )
