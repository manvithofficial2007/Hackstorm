import logging
import threading
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from import_mangalore_hospitals import (
    CITY,
    HospitalImportError,
    get_import_records,
    import_records,
)


SYNC_LEASE_SECONDS = 15 * 60
logger = logging.getLogger(__name__)


def serialize_sync_state(state):
    if state is None:
        return {
            "city": CITY,
            "status": "never",
            "last_attempt_at": None,
            "last_synced_at": None,
            "last_error": None,
            "total_discovered": 0,
            "new_hospitals": 0,
            "updated_records": 0,
            "duplicates_skipped": 0,
        }
    return {
        "city": state.city,
        "status": state.status,
        "last_attempt_at": state.last_attempt_at.isoformat()
        if state.last_attempt_at
        else None,
        "last_synced_at": state.last_synced_at.isoformat()
        if state.last_synced_at
        else None,
        "last_error": state.last_error,
        "total_discovered": state.total_discovered,
        "new_hospitals": state.new_hospitals,
        "updated_records": state.updated_records,
        "duplicates_skipped": state.duplicates_skipped,
    }


def get_sync_state():
    import app as blood_bridge

    return blood_bridge.HospitalSyncState.query.filter_by(city=CITY).first()


def _claim_sync(force):
    import app as blood_bridge

    now = blood_bridge.utc_now_naive()
    stale_before = now - timedelta(seconds=SYNC_LEASE_SECONDS)
    retry_before = now - timedelta(
        seconds=blood_bridge.HOSPITAL_SYNC_RETRY_SECONDS
    )
    interval_before = now - timedelta(
        seconds=blood_bridge.HOSPITAL_SYNC_INTERVAL_SECONDS
    )

    with blood_bridge.db.engine.begin() as connection:
        state = connection.execute(
            text(
                "SELECT status, last_attempt_at, last_synced_at "
                "FROM hospital_sync_state WHERE city = :city FOR UPDATE"
            ),
            {"city": CITY},
        ).mappings().first()
        if state is None:
            connection.execute(
                text(
                    "INSERT INTO hospital_sync_state "
                    "(city, status, total_discovered, new_hospitals, updated_records, "
                    "duplicates_skipped) VALUES (:city, 'never', 0, 0, 0, 0)"
                ),
                {"city": CITY},
            )
            status = "never"
            last_attempt_at = None
            last_synced_at = None
        else:
            status = state["status"]
            last_attempt_at = state["last_attempt_at"]
            last_synced_at = state["last_synced_at"]

        if (
            status == "syncing"
            and last_attempt_at is not None
            and last_attempt_at > stale_before
        ):
            return False
        if not force:
            if last_synced_at is not None and last_synced_at > interval_before:
                return False
            if last_attempt_at is not None and last_attempt_at > retry_before:
                return False

        connection.execute(
            text(
                "UPDATE hospital_sync_state SET status = 'syncing', "
                "last_attempt_at = :now, last_error = NULL WHERE city = :city"
            ),
            {"city": CITY, "now": now},
        )
    return True


def _save_sync_result(status, *, summary=None, error=None):
    import app as blood_bridge

    now = blood_bridge.utc_now_naive()
    state = blood_bridge.HospitalSyncState.query.filter_by(city=CITY).first()
    if state is None:
        state = blood_bridge.HospitalSyncState(city=CITY)
        blood_bridge.db.session.add(state)
    state.status = status
    state.last_error = str(error)[:2000] if error else None
    if summary is not None:
        state.last_synced_at = now
        state.total_discovered = summary["fetched"]
        state.new_hospitals = summary["inserted"]
        state.updated_records = summary["updated_incomplete_osm_records"]
        state.duplicates_skipped = summary["duplicates_skipped"]
    try:
        blood_bridge.db.session.commit()
    except SQLAlchemyError:
        blood_bridge.db.session.rollback()
        logger.exception("Could not save Mangaluru hospital synchronization status")
        raise


def _run_sync(force_refresh):
    import app as blood_bridge

    with blood_bridge.app.app_context():
        try:
            records, used_cache = get_import_records(refresh=force_refresh)
            summary = import_records(records, commit=True)
            summary["cache_used"] = used_cache
            _save_sync_result("succeeded", summary=summary)
        except HospitalImportError as error:
            blood_bridge.db.session.rollback()
            try:
                _save_sync_result("failed", error=error)
            except SQLAlchemyError:
                pass
            blood_bridge.app.logger.error("Hospital synchronization failed: %s", error)
        except SQLAlchemyError as error:
            blood_bridge.db.session.rollback()
            try:
                _save_sync_result("failed", error="Database synchronization failed.")
            except SQLAlchemyError:
                pass
            blood_bridge.app.logger.exception(
                "Database error during hospital synchronization: %s", error
            )
        except Exception as error:
            blood_bridge.db.session.rollback()
            try:
                _save_sync_result("failed", error="Unexpected synchronization error.")
            except SQLAlchemyError:
                pass
            blood_bridge.app.logger.exception(
                "Unexpected hospital synchronization error: %s", error
            )


def trigger_hospital_sync(*, force=False):
    import app as blood_bridge

    with blood_bridge.app.app_context():
        try:
            claimed = _claim_sync(force)
        except SQLAlchemyError:
            blood_bridge.db.session.rollback()
            blood_bridge.app.logger.exception(
                "Could not claim the hospital synchronization task"
            )
            raise

    if not claimed:
        return False

    worker = threading.Thread(
        target=_run_sync,
        args=(force,),
        name="hospital-directory-sync",
        daemon=True,
    )
    try:
        worker.start()
    except RuntimeError as error:
        with blood_bridge.app.app_context():
            _save_sync_result("failed", error="Could not start synchronization worker.")
        blood_bridge.app.logger.exception("Could not start hospital synchronization")
        raise HospitalImportError("Could not start the hospital synchronization task.") from error
    return True
