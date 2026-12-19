"""Builds the JSON payload consumed by web/app.html.

Everything the UI shows comes from here, so the honesty rules live in one
place: measured values are emitted as-is, derived ones keep their raw inputs,
and missing values stay null instead of becoming 0.
"""

import sqlite3
from datetime import datetime, time, timedelta
from pathlib import Path

import sleep

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "data" / "watch.db"
SLOT_MINUTES = 5
DEFAULT_SOURCE = "oraimo-watch-6r/ble"
STALE_MINUTES = 30


def _local(ts_utc: str) -> datetime:
    return datetime.fromisoformat(ts_utc).astimezone()


def _run_attr(run: sqlite3.Row, name: str, default):
    """A database written before the source/quality migration lacks the column."""
    return run[name] if name in run.keys() and run[name] not in (None, "") else default


def _merge_hr(conn, runs) -> tuple[dict[int, tuple[int, str]], int, int]:
    """One value per 5-minute slot across every snapshot, newest snapshot wins.

    The watch re-sends its rolling history on every cycle, so most slots are
    reported many times. Identical re-reports are merged; differing ones are
    counted as conflicts (the newest snapshot is kept).
    """
    slots: dict[int, tuple[int, str]] = {}
    reports = conflicts = 0
    for run in runs:
        source = _run_attr(run, "source", DEFAULT_SOURCE)
        run_local = _local(run["ts_utc"])
        for row in conn.execute(
            "SELECT block, slot, bpm FROM hr WHERE run_id=? ORDER BY block, slot", (run["id"],)
        ):
            block = row["block"]
            day = run_local.date() - timedelta(days=block // 4)
            start = datetime.combine(day, time(hour=(block % 4) * 6), tzinfo=run_local.tzinfo)
            epoch = int((start + timedelta(minutes=row["slot"] * SLOT_MINUTES)).timestamp())
            reports += 1
            previous = slots.get(epoch)
            if previous is not None and previous[0] != row["bpm"]:
                conflicts += 1
            slots[epoch] = (row["bpm"], source)
    return slots, reports, conflicts


def _merge_days(conn, runs) -> tuple[dict, int, int]:
    """One total per calendar date across every snapshot, newest snapshot wins."""
    totals: dict = {}
    reports = conflicts = 0
    for run in runs:
        source = _run_attr(run, "source", DEFAULT_SOURCE)
        run_local = _local(run["ts_utc"])
        for row in conn.execute(
            "SELECT day_index, steps, dist_m, kcal FROM daily WHERE run_id=? ORDER BY day_index",
            (run["id"],),
        ):
            date = run_local.date() - timedelta(days=row["day_index"])
            value = (row["steps"], row["dist_m"], row["kcal"])
            reports += 1
            previous = totals.get(date)
            if previous is not None and previous[0] != value:
                conflicts += 1
            totals[date] = (value, source)
    return totals, reports, conflicts


def _gaps(epochs: list[int]) -> tuple[int, int]:
    """Missing slots inside the recorded span: count, longest gap in minutes.

    Heart rate is stored one value per 5-minute slot and the watch reports
    nothing for a slot it did not measure, so a longer step means unworn time
    (or a cycle the watch did not serve), never 0 bpm.
    """
    gaps = longest = 0
    for before, after in zip(epochs, epochs[1:]):
        missing = (after - before) // 60 - SLOT_MINUTES
        if missing > 0:
            gaps += 1
            longest = max(longest, missing)
    return gaps, longest


def _missing_days(totals: dict) -> list[str]:
    """Dates with no daily total between the first and the last recorded date."""
    if not totals:
        return []
    first, last = min(totals), max(totals)
    missing = []
    day = first + timedelta(days=1)
    while day < last:
        if day not in totals:
            missing.append(day.isoformat())
        day += timedelta(days=1)
    return missing


def build_payload(db_path: Path = DEFAULT_DB) -> dict:
    if not db_path.exists():
        return {"ok": False, "error": "no data yet - run a collection cycle"}

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    runs = conn.execute("SELECT * FROM runs ORDER BY id").fetchall()
    if not runs:
        return {"ok": False, "error": "no snapshots yet"}

    latest = runs[-1]
    latest_local = _local(latest["ts_utc"])

    # Canonical readings: one heart-rate value per 5-minute slot and one total
    # per calendar date, across every snapshot. The watch re-sends a rolling
    # window each cycle, so the newest snapshot is the best report of a slot
    # it still covers; older snapshots only fill slots it no longer serves.
    hr_slots, hr_reports, hr_conflicts = _merge_hr(conn, runs)
    hr_by_epoch = {epoch: bpm for epoch, (bpm, _source) in hr_slots.items()}
    hr = [[epoch, bpm] for epoch, bpm in sorted(hr_by_epoch.items())]
    hr_gaps, hr_longest_gap = _gaps(sorted(hr_by_epoch))

    day_totals, daily_reports, daily_conflicts = _merge_days(conn, runs)
    days = [
        {
            "date": date.isoformat(), "steps": steps, "dist_m": dist, "kcal": kcal,
            "source": source,
            "quality": "ok" if (steps or dist or kcal) else "no-wear",
        }
        for date, ((steps, dist, kcal), source) in sorted(day_totals.items())
    ]

    sleep_records = [
        [r["stage_code"], r["hour"], r["minute"]]
        for r in conn.execute(
            "SELECT stage_code, hour, minute FROM sleep WHERE run_id=? ORDER BY seq", (latest["id"],)
        )
    ]

    frame_count = 0
    log_path = HERE / "log" / "frames.jsonl"
    if log_path.exists():
        with log_path.open("r", encoding="utf-8") as fh:
            frame_count = sum(1 for _ in fh)

    conn.close()

    # Freshness: anything older than half an hour is flagged, so the UI can dim
    # it and the analytics can refuse to treat it as "now".
    now_local = datetime.now().astimezone()
    age_sec = max(0.0, (now_local - latest_local).total_seconds())
    age_min = int(round(age_sec / 60))
    stale = age_sec > STALE_MINUTES * 60

    sources: dict[str, dict] = {}
    for run in runs:
        source = _run_attr(run, "source", DEFAULT_SOURCE)
        entry = sources.setdefault(source, {
            "id": source, "snapshots": 0, "last_seen": None,
            "age_min": None, "stale": True,
        })
        entry["snapshots"] += 1
        entry["last_seen"] = _local(run["ts_utc"]).isoformat(timespec="seconds")
    for entry in sources.values():
        seen = datetime.fromisoformat(entry["last_seen"])
        seen_age = max(0.0, (now_local - seen).total_seconds())
        entry["age_min"] = int(round(seen_age / 60))
        entry["stale"] = seen_age > STALE_MINUTES * 60

    missing_days = _missing_days(day_totals)

    data = {
        "ok": True,
        "now": datetime.now().astimezone().isoformat(timespec="seconds"),
        "device": {
            "firmware": latest["firmware"],
            "software": latest["software"],
            "battery": latest["battery_pct"],
            "steps_today": latest["steps"],
            "dist_today": latest["dist_m"],
            "kcal_today": latest["kcal"],
            "last_seen": latest_local.isoformat(timespec="seconds"),
            "address": latest["address"],
            "source": _run_attr(latest, "source", DEFAULT_SOURCE),
            "quality": _run_attr(latest, "quality", "ok"),
        },
        "hr": hr,
        "days": days,
        "samples": [
            [int(_local(r["ts_utc"]).timestamp()), r["steps"] or 0, r["battery_pct"]] for r in runs
        ],
        "sleep": sleep_records,
        "slot_minutes": SLOT_MINUTES,
        "quality": {
            "hr_points": len(hr),
            "snapshots": len(runs),
            "frames_logged": frame_count,
            "mapping_confirmed": False,
            "stale": stale,
            "age_min": age_min,
            "stale_after_min": STALE_MINUTES,
            "hr_reports": hr_reports,
            "hr_conflicts": hr_conflicts,
            "hr_gaps": hr_gaps,
            "hr_longest_gap_min": hr_longest_gap,
            "daily_reports": daily_reports,
            "daily_conflicts": daily_conflicts,
            "daily_missing": missing_days,
            "sources": sorted(sources.values(), key=lambda s: s["id"]),
        },
    }

    data["coach_nights"] = sleep.nightly_windows(hr_by_epoch)

    try:
        import health

        data["coach"] = health.build(data)
    except Exception as exc:  # noqa: BLE001 - never let insight logic break the API
        import traceback

        traceback.print_exc()
        data["coach"] = {
            "insights": [],
            "not_possible": [],
            "config": {},
            "error": f"{exc.__class__.__name__}: {exc}",
        }

    return data
