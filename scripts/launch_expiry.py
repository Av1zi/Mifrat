"""Offline launch check for public full vendor snapshot expiry dates."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from scraper.night import NIGHT_OFFSET, STALE_LOOKBACK_DAYS, scrape_night


def expiry_utc(snapshot_night: date) -> datetime:
    """UTC instant when a full snapshot leaves the inclusive lookback."""
    first_outside = snapshot_night + timedelta(days=STALE_LOOKBACK_DAYS + 1)
    return datetime.combine(first_outside, time.min, tzinfo=timezone.utc) - NIGHT_OFFSET


def snapshot_status(snapshot_night: date | None, now: datetime) -> str:
    """Classify a full snapshot night at a given instant."""
    if snapshot_night is None:
        return "missing"
    current_night = scrape_night(now)
    if snapshot_night > current_night:
        raise ValueError("snapshot night is in the future")
    if now >= expiry_utc(snapshot_night):
        return "expired"
    if snapshot_night == current_night:
        return "current"
    return "stale"


def _line(vendor: str, snapshot_night: date | None, now: datetime) -> str:
    status = snapshot_status(snapshot_night, now)
    if snapshot_night is None:
        return (
            f"Vendor {vendor} is missing, full snapshot date unknown, "
            "expiry unknown. Missing snapshot can be paused."
        )
    expires = expiry_utc(snapshot_night).strftime("%Y-%m-%d %H:%M UTC")
    return (
        f"Vendor {vendor} is {status}, "
        f"full snapshot date {snapshot_night.isoformat()}, expiry {expires}."
    )


def main() -> None:
    from scraper.normalize_and_match import VENDOR_SPIDER_NAMES, find_latest_snapshot

    as_of = datetime.now(timezone.utc)
    for name in VENDOR_SPIDER_NAMES:
        found = find_latest_snapshot(name, as_of)
        snapshot_night = date.fromisoformat(found[1]) if found else None
        print(_line(name, snapshot_night, as_of))


if __name__ == "__main__":
    main()
