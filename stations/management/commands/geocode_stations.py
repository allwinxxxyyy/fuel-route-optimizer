
import logging
import time

from django.core.management.base import BaseCommand
from django.db.models import Q

from stations.models import FuelStation
from routing.osm_service import (
    geocode_location,
    ORSServiceError,
)

logger = logging.getLogger(__name__)


# US states and territories
US_REGIONS = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE",
    "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS",
    "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS",
    "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY",
    "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV",
    "WI", "WY", "DC", "PR",
}

# Canadian provinces and territories
CA_REGIONS = {
    "AB", "BC", "MB", "NB", "NL", "NS", "NT",
    "NU", "ON", "PE", "QC", "SK", "YT",
}


def expected_country(state):
    """
    Return the expected country for a state/province code.
    """
    state = (state or "").strip().upper()

    if state in US_REGIONS:
        return "US"

    if state in CA_REGIONS:
        return "CA"

    return None


def normalize_country(value):
    """
    Normalize geocoder country names/codes.
    """
    if not value:
        return None

    value = str(value).strip().lower()

    if value in {"us", "usa", "united states", "united states of america"}:
        return "US"

    if value in {"ca", "canada"}:
        return "CA"

    return None


def station_address(station, country):
    """
    Construct a consistent geocoding query.
    """
    country_name = (
        "United States" if country == "US" else "Canada"
    )

    parts = [
        station.address,
        station.city,
        station.state,
        country_name,
    ]

    return ", ".join(
        str(part).strip()
        for part in parts
        if part and str(part).strip()
    )


class Command(BaseCommand):
    help = (
        "Geocode fuel stations with missing coordinates "
        "using the free Photon/OpenStreetMap geocoding service."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Maximum number of stations to process. 0 means all.",
        )

        parser.add_argument(
            "--delay",
            type=float,
            default=1.0,
            help="Delay in seconds between geocoding requests.",
        )

        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show how many records would be processed without geocoding.",
        )

        parser.add_argument(
            "--retry-failures",
            action="store_true",
            help="Retry stations with missing coordinates (default behavior).",
        )

    def handle(self, *args, **options):
        limit = options["limit"]
        delay = options["delay"]
        dry_run = options["dry_run"]

        if limit < 0:
            self.stderr.write(
                self.style.ERROR("--limit cannot be negative.")
            )
            return

        if delay < 0:
            self.stderr.write(
                self.style.ERROR("--delay cannot be negative.")
            )
            return

        queryset = FuelStation.objects.filter(
            Q(latitude__isnull=True)
            | Q(longitude__isnull=True)
        ).order_by("pk")

        total = queryset.count()

        if limit:
            queryset = queryset[:limit]

        self.stdout.write(
            self.style.SUCCESS(
                f"Stations requiring geocoding: {total}"
            )
        )

        if dry_run:
            count = min(total, limit) if limit else total

            self.stdout.write(
                self.style.WARNING(
                    f"DRY RUN: {count} station(s) would be processed."
                )
            )
            return

        processed = 0
        updated = 0
        failed = 0
        skipped = 0

        for station in queryset.iterator() if not limit else queryset:
            processed += 1

            country = expected_country(station.state)

            if not country:
                skipped += 1

                self.stdout.write(
                    self.style.WARNING(
                        f"[{processed}/{total}] "
                        f"Skipped OPIS {station.opis_id}: "
                        f"Unknown region '{station.state}'."
                    )
                )
                continue

            address = station_address(station, country)

            if not address:
                skipped += 1
                continue

            try:
                result = geocode_location(
                    address,
                    country=country,
                )

                if result is None:
                    skipped += 1
                    self.stdout.write(
                        self.style.WARNING(
                            f"[{processed}/{total}] "
                            f"Skipped OPIS {station.opis_id}: "
                            "Photon could not find this address."
                        )
                    )
                    if delay:
                        time.sleep(delay)
                    continue

                latitude = result.get("latitude")
                longitude = result.get("longitude")

                if latitude is None or longitude is None:
                    raise ValueError(
                        "Geocoder returned incomplete coordinates."
                    )

                latitude = float(latitude)
                longitude = float(longitude)

                if not (-90 <= latitude <= 90):
                    raise ValueError("Invalid latitude.")

                if not (-180 <= longitude <= 180):
                    raise ValueError("Invalid longitude.")

                # Reject results explicitly identified as the wrong country.
                returned_country = normalize_country(
                    result.get("country")
                )

                if returned_country != country:
                    raise ValueError(
                        "Country mismatch: "
                        f"expected {country}, "
                        f"received {result.get('country')!r}."
                    )

                station.latitude = latitude
                station.longitude = longitude

                station.save(
                    update_fields=[
                        "latitude",
                        "longitude",
                        "updated_at",
                    ]
                )

                updated += 1

                self.stdout.write(
                    self.style.SUCCESS(
                        f"[{processed}/{total}] "
                        f"Updated OPIS {station.opis_id}: "
                        f"{latitude:.6f}, {longitude:.6f}"
                    )
                )

            except (ORSServiceError, ValueError, TypeError) as exc:
                failed += 1

                logger.warning(
                    "Geocoding failed for station %s: %s",
                    station.pk,
                    exc,
                )

                self.stderr.write(
                    self.style.WARNING(
                        f"[{processed}/{total}] "
                        f"Failed OPIS {station.opis_id}: {exc}"
                    )
                )

            except Exception:
                failed += 1

                logger.exception(
                    "Unexpected geocoding error for station %s",
                    station.pk,
                )

                self.stderr.write(
                    self.style.ERROR(
                        f"[{processed}/{total}] "
                        f"Unexpected error for OPIS {station.opis_id}. "
                        "See application logs."
                    )
                )

            if delay:
                time.sleep(delay)

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Geocoding completed."))
        self.stdout.write(f"Processed: {processed}")
        self.stdout.write(self.style.SUCCESS(f"Updated: {updated}"))
        self.stdout.write(self.style.WARNING(f"Failed: {failed}"))
        self.stdout.write(f"Skipped: {skipped}")
