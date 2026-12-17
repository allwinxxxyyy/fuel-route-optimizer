
import csv
from collections import defaultdict
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
INPUT_FILE = BASE_DIR / "fuel-prices-for-be-assessment.csv"
OUTPUT_FILE = BASE_DIR / "opis-duplicate-audit.csv"

groups = defaultdict(list)

with INPUT_FILE.open("r", newline="", encoding="utf-8-sig") as file:
    reader = csv.DictReader(file)

    for row in reader:
        opis_id = row["OPIS Truckstop ID"].strip()
        groups[opis_id].append(row)

repeated = {
    opis_id: rows
    for opis_id, rows in groups.items()
    if len(rows) > 1
}

conflicts = []

for opis_id, rows in repeated.items():
    locations = {
        (
            row["Address"].strip().lower(),
            row["City"].strip().lower(),
            row["State"].strip().upper(),
        )
        for row in rows
    }

    prices = {
        row["Retail Price"].strip()
        for row in rows
    }

    names = {
        row["Truckstop Name"].strip().lower()
        for row in rows
    }

    conflicts.append({
        "OPIS ID": opis_id,
        "Record count": len(rows),
        "Different locations": len(locations),
        "Different prices": len(prices),
        "Different names": len(names),
        "Locations": " | ".join(
            f"{address}, {city}, {state}"
            for address, city, state in sorted(locations)
        ),
        "Names": " | ".join(sorted(names)),
        "Prices": " | ".join(sorted(prices)),
    })

with OUTPUT_FILE.open("w", newline="", encoding="utf-8") as file:
    fields = list(conflicts[0].keys()) if conflicts else [
        "OPIS ID", "Record count"
    ]
    writer = csv.DictWriter(file, fieldnames=fields)
    writer.writeheader()
    writer.writerows(conflicts)

different_locations = sum(
    item["Different locations"] > 1 for item in conflicts
)
different_prices = sum(
    item["Different prices"] > 1 for item in conflicts
)

print("\n========== OPIS DUPLICATE AUDIT ==========")
print("Repeated OPIS IDs:", len(repeated))
print("IDs with different locations:", different_locations)
print("IDs with different prices:", different_prices)
print("Audit file:", OUTPUT_FILE.name)

print("\nFirst 15 repeated IDs:")
for item in conflicts[:15]:
    print(
        item["OPIS ID"],
        "| Records:", item["Record count"],
        "| Locations:", item["Different locations"],
        "| Prices:", item["Different prices"],
    )
