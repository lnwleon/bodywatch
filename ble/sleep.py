"""Night sleep windows estimated from five-minute heart rate.

The idea is ported from HypnosPy's heart-rate boundary detector (MIT,
Copyright (c) 2020 Ignacio Perez-Pozuelo, Joao Palotti and Marius Posa;
ippozuelo/HypnosPy, `hypnospy/analysis/sleep_boundary_detector.py`):
one threshold per night taken from a quantile of the night's own heart rate,
a median smoothing of the asleep/awake series, a minimum block length, and
merging of blocks separated by a short gap. At this device's 5-minute
resolution the result is coarser than the published method, so it is always
labelled an estimate - never a measured sleep stage.

Movement is not used as a gate: the watch exposes daily step totals and the
snapshot step deltas are too sparse overnight (the app was not running all
night), so absence of steps cannot be read as stillness. Heart rate only.
"""

import statistics
from datetime import datetime, time, timedelta

SLOT_MINUTES = 5
SEARCH_START = 20          # 20:00 -> 12:00, like the published search window
SEARCH_END = 12
THRESHOLD_WINDOW = (21, 9)  # quantile is taken from 21:00 -> 09:00 only
THRESHOLD_QUANTILE = 0.4
SMOOTH_SLOTS = 3           # 15 minutes
MIN_MINUTES = 40
MERGE_GAP_MIN = 60
MIN_COVER = 0.35

GRID_SLOTS = (SEARCH_END + 24 - SEARCH_START) * 60 // SLOT_MINUTES


def _quantile(values: list[int], q: float) -> float:
    """Linear-interpolated quantile (matches numpy's default closely enough)."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("no values")
    pos = (len(ordered) - 1) * q
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def _median_smooth(bits: list[int]) -> list[int]:
    half = SMOOTH_SLOTS // 2
    out = []
    for i in range(len(bits)):
        window = bits[max(0, i - half): i + half + 1]
        out.append(int(statistics.median(window)))
    return out


def _runs(bits: list[int]) -> list[tuple[int, int]]:
    """Inclusive [start, end] index runs of 1s."""
    found = []
    start = None
    for i, bit in enumerate(bits):
        if bit and start is None:
            start = i
        elif not bit and start is not None:
            found.append((start, i - 1))
            start = None
    if start is not None:
        found.append((start, len(bits) - 1))
    return found


def _merge(runs: list[tuple[int, int]], max_gap_slots: int) -> list[tuple[int, int]]:
    merged = []
    for start, end in runs:
        if merged and start - merged[-1][1] - 1 <= max_gap_slots:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def nightly_windows(hr: dict[int, int]) -> list[dict]:
    """One entry per night that has enough samples, newest first.

    Entry: {date, cover, sleep: {start, end, mins} | None, thr, method,
    estimated}. `date` is the evening the 20:00-12:00 search window opens.
    """
    if not hr:
        return []

    anchors = set()
    for epoch in hr:
        moment = datetime.fromtimestamp(epoch)
        if moment.hour < SEARCH_END:
            moment -= timedelta(days=1)
        anchors.add(moment.date())

    nights = []
    for anchor in sorted(anchors):
        start = datetime.combine(anchor, time(SEARCH_START, 0)).astimezone()
        stamps = [int((start + timedelta(minutes=i * SLOT_MINUTES)).timestamp())
                  for i in range(GRID_SLOTS)]
        values = [hr.get(stamp) for stamp in stamps]
        present = sum(1 for value in values if value is not None)
        cover = present / GRID_SLOTS

        window = None
        threshold = None
        if cover >= MIN_COVER:
            hour_from = (THRESHOLD_WINDOW[0] - SEARCH_START) * 60 // SLOT_MINUTES
            hour_to = (THRESHOLD_WINDOW[1] + 24 - SEARCH_START) * 60 // SLOT_MINUTES
            sample = [value for value in values[hour_from:hour_to] if value is not None]
            if len(sample) >= 24:
                threshold = _quantile(sample, THRESHOLD_QUANTILE)
                bits = [1 if (value is not None and value <= threshold) else 0
                        for value in values]
                runs = _runs(_median_smooth(bits))
                runs = [(a, b) for a, b in _merge(runs, MERGE_GAP_MIN // SLOT_MINUTES)
                        if (b - a + 1) * SLOT_MINUTES >= MIN_MINUTES]
                if runs:
                    first, last = max(runs, key=lambda run: run[1] - run[0])
                    window = {
                        "start": int((start + timedelta(minutes=first * SLOT_MINUTES)).timestamp()),
                        "end": int((start + timedelta(minutes=(last + 1) * SLOT_MINUTES)).timestamp()),
                        "mins": (last - first + 1) * SLOT_MINUTES,
                    }

        nights.append({
            "date": anchor.isoformat(),
            "cover": round(cover, 3),
            "sleep": window,
            "thr": round(threshold, 1) if threshold is not None else None,
            "method": "hr-quantile",
            "estimated": True,
        })

    nights.reverse()
    return nights
