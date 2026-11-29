"""
Import hospitals from the lifelink CSV file into the Blood Bridge database.

Usage:
    python import_csv_hospitals.py --csv path/to/lifelink_hospitals.csv [--import] [--refresh]

Flags:
    --import    Write changes to the database (default is dry-run / preview only).
    --refresh   Overwrite existing CSV-sourced records even if they already exist.
"""

import argparse
import csv
import sys
from pathlib import Path

# CSV column → canonical city name in the hospitals table.
CSV_CITY_MAP = {
    "Mangalore": "Mangaluru",
    "Bengaluru": "Bengaluru",
    "Mysore": "Mysuru",
    "Udupi": "Udupi",
}

# Canonical city → district name used in the hospitals table.
CITY_DISTRICT_MAP = {
    "Mangaluru": "Dakshina Kannada",
    "Bengaluru": "Bengaluru Urban",
    "Mysuru": "Mysuru",
    "Udupi": "Udupi",
}

STATE = "Karnataka"
SOURCE = "csv_lifelink"


def _float_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _strip(value):
    return str(value or "").strip() or None


def _phone_clean(value):
    """Return the phone number, or None if it looks like a placeholder."""
    raw = _strip(value)
    if raw is None:
        return None
    # Placeholder numbers used in the CSV for unknown phones (e.g. 0000000001)
    digits_only = "".join(c for c in raw if c.isdigit())
    if digits_only and len(set(digits_only)) <= 2 and digits_only.startswith("0"):
        return None
    return raw


def load_csv_records(csv_path):
    """Parse the CSV and return a list of hospital record dicts."""
    records = []
    with open(csv_path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            csv_city = _strip(row.get("city"))
            canonical_city = CSV_CITY_MAP.get(csv_city)
            if canonical_city is None:
                # Unknown city – skip silently (can be extended later).
                continue
            district = CITY_DISTRICT_MAP.get(canonical_city, canonical_city)
            records.append({
                "hospital_name": _strip(row.get("hospital_name")),
                "district": district,
                "state": STATE,
                "city": canonical_city,
                "locality": _strip(row.get("locality")),
                "street": None,
                "address": None,
                "phone": _phone_clean(row.get("phone_number")),
                "pincode": _strip(row.get("pincode")),
                "website": None,
                "latitude": _float_or_none(row.get("latitude")),
                "longitude": _float_or_none(row.get("longitude")),
                "osm_id": None,
                "osm_type": None,
                "source": SOURCE,
                "verified": True,
                "is_active": True,
                "review_status": "verified",
            })
    return records


def _normalized(value):
    return " ".join(str(value or "").casefold().split())


def import_csv_records(records, commit, refresh):
    try:
        import app as blood_bridge
    except RuntimeError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 1

    with blood_bridge.app.app_context():
        from sqlalchemy import inspect as sa_inspect
        from sqlalchemy.exc import SQLAlchemyError

        try:
            existing_tables = set(sa_inspect(blood_bridge.db.engine).get_table_names())
        except SQLAlchemyError as error:
            print(f"Could not connect to the database: {error}", file=sys.stderr)
            return 1

        if "hospitals" not in existing_tables:
            print(
                "The hospitals table is missing. Apply the schema migration first.",
                file=sys.stderr,
            )
            return 1

        try:
            cities = list({r["city"] for r in records})
            existing_records = blood_bridge.Hospital.query.filter(
                blood_bridge.Hospital.city.in_(cities)
            ).all()

            # Index existing CSV-sourced records by (city, normalized name).
            existing_by_key = {
                (record.city, _normalized(record.hospital_name)): record
                for record in existing_records
                if record.source == SOURCE
            }

            summary = {
                "total_in_csv": len(records),
                "inserted": 0,
                "updated": 0,
                "skipped": 0,
                "dry_run": not commit,
            }

            import time
            synced_at = blood_bridge.utc_now_naive()
            pending_additions = []

            for incoming in records:
                key = (incoming["city"], _normalized(incoming["hospital_name"]))
                existing = existing_by_key.get(key)

                if existing is not None:
                    if refresh:
                        # Update every mutable field.
                        for field in (
                            "locality", "phone", "pincode", "latitude",
                            "longitude", "verified", "is_active", "review_status",
                        ):
                            setattr(existing, field, incoming[field])
                        existing.last_synced_at = synced_at
                        summary["updated"] += 1
                    else:
                        summary["skipped"] += 1
                    continue

                summary["inserted"] += 1
                new_record = blood_bridge.Hospital(
                    hospital_name=incoming["hospital_name"],
                    district=incoming["district"],
                    state=incoming["state"],
                    city=incoming["city"],
                    locality=incoming["locality"],
                    street=incoming["street"],
                    address=incoming["address"],
                    phone=incoming["phone"],
                    pincode=incoming["pincode"],
                    website=incoming["website"],
                    latitude=incoming["latitude"],
                    longitude=incoming["longitude"],
                    osm_id=None,
                    osm_type=None,
                    source=SOURCE,
                    verified=True,
                    is_active=True,
                    review_status="verified",
                    last_synced_at=synced_at,
                )
                if commit:
                    pending_additions.append(new_record)

            if commit:
                blood_bridge.db.session.add_all(pending_additions)
                blood_bridge.db.session.commit()

        except SQLAlchemyError as error:
            blood_bridge.db.session.rollback()
            print(f"Database error: {error}", file=sys.stderr)
            return 1

    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Import hospitals from the LifeLink CSV into Blood Bridge."
    )
    parser.add_argument("--csv", required=True, help="Path to the CSV file.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        dest="commit",
        action="store_false",
        help="Preview changes without writing to the database (default).",
    )
    mode.add_argument(
        "--import",
        dest="commit",
        action="store_true",
        help="Write new hospital records to the database.",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Update existing CSV-sourced records even if they are already present.",
    )
    parser.set_defaults(commit=False)
    args = parser.parse_args(argv)

    csv_path = Path(args.csv)
    if not csv_path.is_file():
        print(f"CSV file not found: {csv_path}", file=sys.stderr)
        return 1

    records = load_csv_records(csv_path)
    print(f"Parsed {len(records)} hospital records from CSV.")

    result = import_csv_records(records, commit=args.commit, refresh=args.refresh)
    if isinstance(result, int):
        return result

    import json
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
