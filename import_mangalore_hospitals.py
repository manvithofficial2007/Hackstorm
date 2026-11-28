import argparse
import json
import math
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_TIMEOUT_SECONDS = 90
MAX_ATTEMPTS = 4
CACHE_TTL_SECONDS = 7 * 24 * 60 * 60
CACHE_PATH = BASE_DIR / ".hospital_import_cache" / "mangalore-overpass.json"
DISTRICT = "Dakshina Kannada"
CITY = "Mangaluru"
STATE = "Karnataka"
MANGALURU_LATITUDE = 12.8698247
MANGALURU_LONGITUDE = 74.8430125
MANGALURU_SEARCH_RADIUS_METERS = 15000
MANGALURU_HOSPITAL_QUERY = f"""
[out:json][timeout:60];
(
  nwr["amenity"="hospital"](around:{MANGALURU_SEARCH_RADIUS_METERS},{MANGALURU_LATITUDE},{MANGALURU_LONGITUDE});
  nwr["healthcare"="hospital"](around:{MANGALURU_SEARCH_RADIUS_METERS},{MANGALURU_LATITUDE},{MANGALURU_LONGITUDE});
);
out center tags;
"""

FILLABLE_FIELDS = (
    "hospital_name",
    "state",
    "city",
    "locality",
    "street",
    "address",
    "phone",
    "pincode",
    "website",
    "latitude",
    "longitude",
)
CACHE_RECORD_FIELDS = {
    "hospital_name",
    "district",
    "state",
    "city",
    "locality",
    "street",
    "address",
    "phone",
    "pincode",
    "website",
    "latitude",
    "longitude",
    "osm_id",
    "osm_type",
    "source",
    "verified",
    "is_active",
    "review_status",
}


class HospitalImportError(Exception):
    pass


def normalized_text(value):
    return " ".join(str(value or "").casefold().split())


def _retry_delay(attempt, retry_after=None):
    if retry_after:
        try:
            return min(max(float(retry_after), 0), 30)
        except (TypeError, ValueError):
            pass
    return min(2**attempt, 8)


def query_overpass(query=MANGALURU_HOSPITAL_QUERY, opener=None, sleeper=time.sleep):
    opener = opener or urllib.request.urlopen
    request = urllib.request.Request(
        OVERPASS_URL,
        data=urllib.parse.urlencode({"data": query}).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "User-Agent": "BloodBridgeHospitalDirectory/1.0 (OSM import script)",
        },
        method="POST",
    )
    for attempt in range(MAX_ATTEMPTS):
        try:
            with opener(request, timeout=OVERPASS_TIMEOUT_SECONDS) as response:
                body = response.read()
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, dict) or not isinstance(
                payload.get("elements"), list
            ):
                raise HospitalImportError("Overpass returned an invalid JSON structure.")
            return payload["elements"]
        except urllib.error.HTTPError as error:
            retryable = error.code == 429 or 500 <= error.code < 600
            if not retryable or attempt == MAX_ATTEMPTS - 1:
                raise HospitalImportError(
                    f"Overpass returned HTTP {error.code} after {attempt + 1} attempt(s)."
                ) from error
            headers = error.headers or {}
            sleeper(_retry_delay(attempt, headers.get("Retry-After")))
        except (
            urllib.error.URLError,
            OSError,
            TimeoutError,
            socket.timeout,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ) as error:
            if attempt == MAX_ATTEMPTS - 1:
                raise HospitalImportError(
                    f"Overpass request failed after {attempt + 1} attempt(s): {error}"
                ) from error
            sleeper(_retry_delay(attempt))
        except HospitalImportError:
            raise
    raise HospitalImportError("Overpass request did not complete.")


def _address_from_tags(tags):
    house_number = _tag_value(tags, "addr:housenumber")
    street = _tag_value(tags, "addr:street")
    street_line = " ".join(part for part in (house_number, street) if part)
    parts = [
        street_line,
        _tag_value(tags, "addr:suburb") or _tag_value(tags, "addr:neighbourhood"),
        _tag_value(tags, "addr:city") or _tag_value(tags, "addr:place"),
        _tag_value(tags, "addr:postcode"),
        _tag_value(tags, "addr:state"),
    ]
    unique_parts = []
    seen = set()
    for part in parts:
        cleaned = " ".join(str(part or "").split())
        key = normalized_text(cleaned)
        if cleaned and key not in seen:
            unique_parts.append(cleaned)
            seen.add(key)
    return ", ".join(unique_parts) or None


def _tag_value(tags, key):
    value = tags.get(key)
    if not isinstance(value, str):
        return None
    return " ".join(value.split()) or None


def parse_osm_hospital(element):
    if not isinstance(element, dict):
        return None
    tags = element.get("tags")
    tags = tags if isinstance(tags, dict) else {}
    if not (
        tags.get("amenity") == "hospital"
        or tags.get("healthcare") == "hospital"
    ):
        return None
    name = _tag_value(tags, "name") or _tag_value(tags, "official_name")
    if not name:
        return None
    element_type = str(element.get("type") or "").strip().lower()
    try:
        if isinstance(element.get("id"), bool):
            return None
        osm_id = int(element["id"])
    except (KeyError, TypeError, ValueError):
        return None
    if element_type not in {"node", "way", "relation"}:
        return None

    coordinates = element.get("center") or element
    parsed = {
        "hospital_name": name,
        "district": DISTRICT,
        "state": _tag_value(tags, "addr:state") or STATE,
        "city": CITY,
        "locality": (
            _tag_value(tags, "addr:suburb")
            or _tag_value(tags, "addr:neighbourhood")
            or _tag_value(tags, "addr:quarter")
        ),
        "street": _tag_value(tags, "addr:street"),
        "address": _address_from_tags(tags),
        "phone": _tag_value(tags, "phone") or _tag_value(tags, "contact:phone"),
        "pincode": _tag_value(tags, "addr:postcode"),
        "website": _tag_value(tags, "website") or _tag_value(tags, "contact:website"),
        "latitude": None,
        "longitude": None,
        "osm_id": osm_id,
        "osm_type": element_type,
        "source": "OpenStreetMap",
        "verified": False,
        "is_active": False,
        "review_status": "pending",
    }
    if isinstance(coordinates, dict):
        parsed["latitude"] = _coordinate(coordinates.get("lat"), 90)
        parsed["longitude"] = _coordinate(coordinates.get("lon"), 180)
    return parsed


def _coordinate(value, limit):
    try:
        coordinate = float(value)
    except (TypeError, ValueError):
        return None
    return coordinate if math.isfinite(coordinate) and -limit <= coordinate <= limit else None


def parse_osm_hospitals(elements):
    records = []
    seen_osm_elements = set()
    for element in elements:
        record = parse_osm_hospital(element)
        if record is None:
            continue
        key = (record["osm_type"], record["osm_id"])
        if key in seen_osm_elements:
            continue
        seen_osm_elements.add(key)
        records.append(record)
    return records


def load_cached_records(cache_path=CACHE_PATH):
    try:
        cached = json.loads(Path(cache_path).read_text(encoding="utf-8"))
        fetched_at = float(cached["fetched_at"])
        records = cached["records"]
        if (
            cached.get("version") == 2
            and isinstance(records, list)
            and all(
                isinstance(record, dict)
                and CACHE_RECORD_FIELDS.issubset(record)
                for record in records
            )
            and time.time() - fetched_at <= CACHE_TTL_SECONDS
        ):
            return records
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None
    return None


def save_cached_records(records, cache_path=CACHE_PATH, now=None):
    path = Path(cache_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 2, "fetched_at": now or time.time(), "records": records}
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError as error:
        raise HospitalImportError(f"Could not save the Overpass cache: {error}") from error


def get_import_records(refresh=False, cache_path=CACHE_PATH):
    if not refresh:
        cached = load_cached_records(cache_path)
        if cached is not None:
            return cached, True
    elements = query_overpass()
    records = parse_osm_hospitals(elements)
    save_cached_records(records, cache_path)
    return records, False


def same_hospital(existing, incoming):
    if normalized_text(existing.hospital_name) != normalized_text(
        incoming["hospital_name"]
    ):
        return False
    old_address = normalized_text(existing.address)
    new_address = normalized_text(incoming["address"])
    if old_address and new_address and old_address == new_address:
        return True
    old_locality = normalized_text(existing.locality)
    new_locality = normalized_text(incoming["locality"])
    if (
        old_locality
        and new_locality
        and old_locality == new_locality
        and normalized_text(existing.city) == normalized_text(incoming["city"])
    ):
        return True
    if old_address and new_address:
        return False
    if old_locality and new_locality:
        return False
    return not any((old_address, new_address, old_locality, new_locality))


def missing_import_fields(existing, incoming):
    missing = {}
    for field in FILLABLE_FIELDS:
        current = getattr(existing, field)
        value = incoming[field]
        if current in (None, "") and value not in (None, ""):
            missing[field] = value
    return missing


def import_records(records, commit):
    try:
        import app as blood_bridge
    except RuntimeError as error:
        raise HospitalImportError(
            "Configure the existing MYSQL_* database variables before importing."
        ) from error

    with blood_bridge.app.app_context():
        from sqlalchemy import inspect
        from sqlalchemy.exc import SQLAlchemyError

        try:
            existing_tables = set(inspect(blood_bridge.db.engine).get_table_names())
        except SQLAlchemyError as error:
            raise HospitalImportError(
                f"Could not connect to the configured MySQL database: {error}"
            ) from error
        if "hospitals" not in existing_tables:
            raise HospitalImportError(
                "The hospitals table is missing. Review and apply "
                "migrations/create_hospital_directory.sql first."
            )
        try:
            existing_records = blood_bridge.Hospital.query.filter(
                (blood_bridge.Hospital.city == CITY)
                | (blood_bridge.Hospital.district == DISTRICT)
            ).all()
            by_osm_key = {
                (record.osm_type, record.osm_id): record
                for record in existing_records
                if record.osm_type and record.osm_id is not None
            }
            summary = {
                "fetched": len(records),
                "inserted": 0,
                "updated_incomplete_osm_records": 0,
                "duplicates_skipped": 0,
                "verified_records_protected": 0,
                "dry_run": not commit,
                "preview": records[:20],
            }
            synced_at = blood_bridge.utc_now_naive()
            pending_additions = []

            for incoming in records:
                osm_key = (incoming["osm_type"], incoming["osm_id"])
                existing = by_osm_key.get(osm_key)
                if existing is not None:
                    if existing.source != "OpenStreetMap":
                        summary["verified_records_protected"] += 1
                        continue
                    missing = missing_import_fields(existing, incoming)
                    if missing:
                        summary["updated_incomplete_osm_records"] += 1
                        for field, value in missing.items():
                            setattr(existing, field, value)
                    else:
                        summary["duplicates_skipped"] += 1
                    if existing.review_status == "pending" and not existing.verified:
                        existing.verified = True
                        existing.is_active = True
                        existing.review_status = "verified"
                    existing.last_synced_at = synced_at
                    continue

                duplicate = next(
                    (
                        existing_record
                        for existing_record in existing_records
                        if same_hospital(existing_record, incoming)
                    ),
                    None,
                )
                if duplicate is not None:
                    if (
                        duplicate.source == "OpenStreetMap"
                        and not duplicate.verified
                        and duplicate.review_status != "verified"
                    ):
                        missing = missing_import_fields(duplicate, incoming)
                        if missing:
                            summary["updated_incomplete_osm_records"] += 1
                            for field, value in missing.items():
                                setattr(duplicate, field, value)
                        else:
                            summary["duplicates_skipped"] += 1
                        duplicate.last_synced_at = synced_at
                    else:
                        if duplicate.verified:
                            summary["verified_records_protected"] += 1
                        else:
                            summary["duplicates_skipped"] += 1
                    continue

                summary["inserted"] += 1
                new_record = blood_bridge.Hospital(
                    **{
                        **incoming,
                        "city": incoming.get("city") or CITY,
                        "state": incoming.get("state") or STATE,
                        "verified": True,
                        "is_active": True,
                        "review_status": "verified",
                        "last_synced_at": synced_at,
                    }
                )
                if commit:
                    pending_additions.append(new_record)
                existing_records.append(new_record)

            if commit:
                blood_bridge.db.session.add_all(pending_additions)
                blood_bridge.db.session.commit()
        except SQLAlchemyError as error:
            blood_bridge.db.session.rollback()
            raise HospitalImportError(
                f"Hospital import failed; the database transaction was rolled back: {error}"
            ) from error
        finally:
            if not commit:
                blood_bridge.db.session.rollback()
        return summary


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Preview or import Mangaluru hospital records from OpenStreetMap."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        dest="commit",
        action="store_false",
        help="Preview database changes without writing (default).",
    )
    mode.add_argument(
        "--import",
        dest="commit",
        action="store_true",
        help="Synchronize new Mangaluru OSM hospital records to MySQL.",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Bypass the seven-day Overpass response cache.",
    )
    parser.set_defaults(commit=False)
    args = parser.parse_args(argv)

    try:
        records, used_cache = get_import_records(refresh=args.refresh)
        summary = import_records(records, commit=args.commit)
    except HospitalImportError as error:
        print(f"Hospital import error: {error}", file=sys.stderr)
        return 1
    summary["overpass_cache_used"] = used_cache
    summary["source_attribution"] = (
        "© OpenStreetMap contributors; data available under the ODbL."
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
