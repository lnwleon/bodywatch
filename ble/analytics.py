"""Deterministic personal analytics: baselines, shift detection, findings.

There is no model here and no randomness: every number is a function of the
stored readings and of the constants below, so the same history always yields
the same finding. Text that turns a finding into a sentence lives in
`health.py` (and later the narrator), never here.

Two published methods are adapted - formulas only, code rewritten:

* median + MAD baseline over the preceding days, never including the day being
  scored. From bodybaseline (`bodybaseline/baseline.py`, MIT,
  Copyright (c) 2026 Pedro Arruda).
* one-sided CuSum on standardised residuals for sustained shifts. From
  WearableDetection (`R/detection_fn.R`, MIT, Copyright (c) 2020 Meng Wang).

Findings are shaped for the narrator:
`{metric, direction, magnitude, window, days_in_a_row, confidence, evidence[]}`.
Extra keys carry the inputs the UI needs (value, unit, gate counters) but they
stay numeric or dated, never raw samples.
"""

import statistics
from datetime import datetime

WINDOW_DAYS = 28          # longest baseline look-back, in nights or days
MIN_BASELINE = 7          # nights before a resting baseline may be quoted
MIN_RESTING_SAMPLES = 12  # one hour of 5-minute slots per night
MIN_SLEEP_NIGHTS = 7      # usable inferred sleep windows for regularity
MIN_STEP_DAYS = 3         # completed days before a weekly median is fair
MAD_TO_SD = 1.4826        # MAD -> sd for normal noise
SPREAD_FLOOR = 1.5        # bpm; a very quiet week can have MAD near 0
DEFAULT_SPREAD = 2.0      # bpm; used when MAD is zero or unavailable
RESTING_WATCH_Z = 2.0     # outside the usual range
RESTING_ALERT_Z = 3.0     # well outside it
ILLNESS_Z = 2.5           # Mishra 2020 two-tier resting-HR threshold
CUSUM_K = 0.5             # reference value, in robust sd
CUSUM_H = 4.0             # decision interval, in robust sd
DIRECTIONS = ("up", "down", "steady", "unknown")


def median(values):
    return statistics.median(values) if values else None


def mad(values):
    """Median absolute deviation. None below three values."""
    if len(values) < 3:
        return None
    centre = statistics.median(values)
    return statistics.median([abs(value - centre) for value in values])


def robust_baseline(values, window=WINDOW_DAYS):
    """Median, MAD and robust spread of the most recent `window` values."""
    recent = list(values)[-window:]
    if len(recent) < 3:
        return None
    centre = statistics.median(recent)
    deviation = mad(recent)
    spread = max(SPREAD_FLOOR, (MAD_TO_SD * deviation) if deviation else DEFAULT_SPREAD)
    return {"n": len(recent), "median": centre, "mad": deviation, "spread": spread}


def z_score(value, baseline):
    """How many robust spreads `value` sits from the baseline centre."""
    if baseline is None or not baseline["spread"]:
        return None
    return (value - baseline["median"]) / baseline["spread"]


def _trailing_streak(series, threshold, direction):
    """Consecutive most-recent entries beyond `threshold` in one direction."""
    if direction not in ("up", "down"):
        return 0
    count = 0
    for z in reversed(series):
        if z is None:
            break
        if (direction == "up" and z >= threshold) or (
            direction == "down" and z <= -threshold
        ):
            count += 1
        else:
            break
    return count


def _finding(metric, status, **fields):
    """Every finding carries the narrator contract, even when data is thin."""
    finding = {
        "metric": metric,
        "status": status,
        "direction": fields.pop("direction", "unknown"),
        "magnitude": fields.pop("magnitude", None),
        "window": fields.pop("window", ""),
        "days_in_a_row": int(fields.pop("days_in_a_row", 0)),
        "confidence": float(fields.pop("confidence", 0.0)),
        "evidence": list(fields.pop("evidence", [])),
        "value": fields.pop("value", None),
        "unit": fields.pop("unit", None),
        "have": fields.pop("have", None),
        "need": fields.pop("need", None),
        "need_unit": fields.pop("need_unit", "days"),
    }
    finding.update(fields)
    if finding["direction"] not in DIRECTIONS:
        raise ValueError(f"unknown direction {finding['direction']!r}")
    return finding


# ---------------------------------------------------------------- resting HR
def resting_nights(hr_by_day):
    """One night-time median per date: 00:00-06:59, at least 12 slots.

    `hr_by_day` maps an ISO date to [(datetime, bpm), ...]. Dates with too few
    samples are omitted, never scored as zero - a gap is not bradycardia.
    """
    nights = {}
    for date, rows in hr_by_day.items():
        night = [bpm for moment, bpm in rows if moment.hour < 7]
        if len(night) >= MIN_RESTING_SAMPLES:
            nights[date] = {"value": statistics.median(night), "samples": len(night)}
    return nights


def _resting_rows(nights):
    return [
        (date, info["value"], info["samples"])
        for date, info in sorted(nights.items())
    ]


def resting_z_series(nights):
    """Nightly z against the preceding nights (28-night cap), aligned to dates.

    The first `MIN_BASELINE` nights are None: a baseline is not quoted from
    fewer than seven nights, and the night being scored is never included.
    """
    rows = _resting_rows(nights)
    values = [value for _, value, _ in rows]
    series = []
    for index, value in enumerate(values):
        baseline = robust_baseline(values[:index]) if index >= MIN_BASELINE else None
        series.append(z_score(value, baseline))
    return series


def resting_z_values(nights):
    """Only the scored nights, oldest first, for the illness detector."""
    return [z for z in resting_z_series(nights) if z is not None]


def resting_hr(nights):
    """Finding for the latest night against the person's own preceding nights."""
    rows = _resting_rows(nights)
    if not rows:
        return _finding(
            "resting_hr", "insufficient", unit="bpm", window="0 nights",
            confidence=0.0, have=0, need=MIN_BASELINE, need_unit="nights",
            evidence=["No night-time heart-rate samples yet."],
        )

    date, value, samples = rows[-1]
    prior = [v for _, v, _ in rows[:-1]]

    if len(prior) < MIN_BASELINE:
        return _finding(
            "resting_hr", "building", direction="unknown", unit="bpm",
            value=round(value), window=f"{len(prior)} nights",
            confidence=0.4, have=len(prior), need=MIN_BASELINE, need_unit="nights",
            night=date, samples=samples, baseline_median=None, z=None,
            evidence=[
                f"Night of {date}: {round(value)} bpm, median of {samples} five-minute samples.",
                f"{len(prior)} of {MIN_BASELINE} preceding nights collected; "
                f"a baseline needs {MIN_BASELINE}.",
                "A gap is never scored as a reading.",
            ],
        )

    baseline = robust_baseline(prior)
    z = z_score(value, baseline)
    delta = value - baseline["median"]

    if z >= RESTING_ALERT_Z:
        status = "alert"
    elif z >= RESTING_WATCH_Z:
        status = "watch"
    elif z <= -RESTING_ALERT_Z:
        status = "watch"
    else:
        status = "ok"

    direction = "up" if z >= 1.0 else ("down" if z <= -1.0 else "steady")
    streak = _trailing_streak(resting_z_series(nights), RESTING_WATCH_Z, direction)

    return _finding(
        "resting_hr", status, direction=direction,
        magnitude=round(delta, 1), unit="bpm", value=round(value),
        window=f"{baseline['n']} nights", days_in_a_row=streak,
        confidence=0.8, have=baseline["n"], need=None, need_unit="nights",
        night=date, samples=samples,
        baseline_median=round(baseline["median"], 1),
        baseline_spread=round(baseline["spread"], 1),
        z=round(z, 2),
        evidence=[
            f"Night of {date}: {round(value)} bpm, median of {samples} five-minute samples.",
            f"Baseline: median {baseline['median']:.1f} bpm, spread "
            f"{baseline['spread']:.1f} bpm over {baseline['n']} preceding nights "
            f"(28-night cap, the scored night excluded).",
            f"Deviation {delta:+.1f} bpm, z {z:+.2f}; "
            f"{streak} night(s) in a row beyond z {RESTING_WATCH_Z:+.0f}.",
            "Method: median + MAD baseline (bodybaseline, MIT).",
        ],
    )


# ---------------------------------------------------------------- CuSum
def _one_sided(values, k=CUSUM_K, h=CUSUM_H):
    """Tabular upper CuSum: S = max(0, S + z - k); an alarm needs S > h."""
    stat = peak = 0.0
    peak_at = None
    peak_start = None
    run_start = 0
    for index, z in enumerate(values):
        if stat <= 0.0:
            run_start = index
        stat = max(0.0, stat + z - k)
        if stat > peak:
            peak = stat
            peak_at = index
            peak_start = run_start
    return {
        "stat": round(stat, 2),
        "peak": round(peak, 2),
        "peak_at": peak_at,
        "start": peak_start,
        "alarm": peak > h,
    }


def cusum(values, k=CUSUM_K, h=CUSUM_H):
    """One-sided CuSums for rises and falls in a z-series, oldest first.

    The textbook reference value `k = 0.5` is used rather than a personal
    empirical quantile: this device does not yet have the months of history
    that quantile would need on its own.
    """
    return {
        "up": _one_sided(values, k, h),
        "down": _one_sided([-z for z in values], k, h),
        "k": k,
        "h": h,
    }


def illness(z_series):
    """Two-tier resting-HR anomaly watch (Mishra 2020) plus a CuSum drift check."""
    have = len(z_series)
    if have < 14:
        return _finding(
            "illness", "building", direction="unknown", unit="z",
            window=f"{have} days", confidence=0.0,
            have=have, need=14, need_unit="days",
            evidence=[
                f"{have} of 14 scored days collected; a drift check needs 14.",
                "Two-tier resting-HR alerting (Mishra 2020, Nat Biomed Eng).",
            ],
        )

    recent = z_series[-2:]
    drift_all = cusum(z_series)
    drift = drift_all["up"]
    two_day = all(z >= ILLNESS_Z for z in recent)
    streak = _trailing_streak(list(z_series), ILLNESS_Z, "up")
    drift_days = _trailing_streak(list(z_series), CUSUM_K, "up")

    if two_day:
        status = "alert"
        direction = "up"
        days_in_a_row = streak
        confidence = 0.5
        evidence = [
            f"z {recent[0]:+.1f} and {recent[-1]:+.1f} on the last two scored days "
            f"(threshold {ILLNESS_Z:+.1f}).",
            f"{streak} consecutive day(s) at or above the threshold.",
            "Expect roughly 0.66 false alarms per month in healthy people "
            "(Mishra 2020).",
        ]
    elif drift["alarm"]:
        status = "watch"
        direction = "up"
        days_in_a_row = drift_days
        confidence = 0.5
        evidence = [
            f"CuSum {drift['stat']:+.2f} exceeds the decision interval "
            f"{CUSUM_H:+.1f} (k = {CUSUM_K}).",
            f"{drift_days} consecutive day(s) at z >= {CUSUM_K:+.1f}.",
            f"Peak {drift['peak']:+.2f}; no two-day threshold crossing.",
        ]
    else:
        status = "ok"
        direction = "steady"
        days_in_a_row = 0
        confidence = 0.6
        evidence = [
            f"Last two scored days at z {recent[0]:+.1f} and {recent[-1]:+.1f}; "
            f"threshold {ILLNESS_Z:+.1f}.",
            f"CuSum {drift['stat']:+.2f} is below the decision interval {CUSUM_H:+.1f}.",
            "No sustained rise detected; absence of a signal is weak evidence, "
            "not reassurance.",
        ]

    return _finding(
        "illness", status, direction=direction,
        magnitude=round(recent[-1], 1), value=round(recent[-1], 1), unit="z",
        window=f"{have} days", days_in_a_row=days_in_a_row,
        confidence=confidence, have=have, need=None, need_unit="days",
        cusum=drift_all, peak=drift["peak"],
        evidence=evidence,
    )


# ---------------------------------------------------------------- sleep
def _clock_minutes(moment, evening):
    """Minutes on a 24 h clock, shifted so evening hours sort before morning."""
    value = moment.hour * 60 + moment.minute
    if evening and value < 12 * 60:
        value += 24 * 60
    return value


def sleep_regularity(nights, min_nights=MIN_SLEEP_NIGHTS):
    """How much the inferred sleep window shifts night to night.

    `nights` are the entries from `sleep.nightly_windows()`: newest first,
    each with `sleep: {start, end, mins}` or None. This is a proxy, not the
    published Sleep Regularity Index - that needs minute-level data.
    """
    usable = [night for night in nights if night.get("sleep")]
    if len(usable) < min_nights:
        return _finding(
            "sleep_regular", "building", direction="unknown", unit="min",
            window=f"{len(usable)} nights", confidence=0.0,
            have=len(usable), need=min_nights, need_unit="nights",
            evidence=[
                f"{len(usable)} of {min_nights} usable inferred sleep windows.",
                "Windows are inferred from heart rate, never presented as measured sleep.",
            ],
        )

    onsets = [
        _clock_minutes(datetime.fromtimestamp(n["sleep"]["start"]), True)
        for n in usable
    ]
    wakes = [
        _clock_minutes(datetime.fromtimestamp(n["sleep"]["end"]), False)
        for n in usable
    ]
    onset_med, wake_med = median(onsets), median(wakes)
    onset_dev = median([abs(value - onset_med) for value in onsets])
    wake_dev = median([abs(value - wake_med) for value in wakes])
    worst = max(onset_dev, wake_dev)

    if worst <= 30:
        status = "ok"
    else:
        status = "watch"

    return _finding(
        "sleep_regular", status, direction="steady",
        magnitude=round(worst), unit="min",
        window=f"{len(usable)} nights", days_in_a_row=0,
        confidence=0.55, value=round(worst), have=len(usable), need=None,
        need_unit="nights",
        onset_dev=round(onset_dev), wake_dev=round(wake_dev),
        onset_median=_hhmm(onset_med), wake_median=_hhmm(wake_med),
        evidence=[
            f"Median sleep onset {_hhmm(onset_med)}, median wake {_hhmm(wake_med)} "
            f"over {len(usable)} inferred nights.",
            f"Typical shift: onset ±{round(onset_dev)} min, wake ±{round(wake_dev)} min "
            f"(median absolute deviation).",
            "Sleep windows come from heart rate alone at 5-minute resolution; "
            "movement was not available overnight.",
        ],
    )


def _hhmm(minutes):
    minutes = int(round(minutes)) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# ---------------------------------------------------------------- steps
def steps(day_totals, low, high, basis, steps_today=None):
    """Median of completed days against the age-dependent plateau."""
    recent = list(day_totals)[-7:]
    if len(recent) < MIN_STEP_DAYS:
        return _finding(
            "steps", "building", direction="unknown", unit="steps",
            value=recent[-1] if recent else None,
            window=f"{len(recent)} days", confidence=0.3,
            have=len(recent), need=MIN_STEP_DAYS, need_unit="days",
            median=None, low=low, high=high, basis=basis,
            evidence=[
                f"{len(recent)} of {MIN_STEP_DAYS} completed days with a non-zero total.",
                "Today's partial count is never averaged in.",
            ],
        )

    average = round(statistics.median(recent))
    below = average < low
    status = "ok" if average >= low else "watch"
    direction = "down" if below else "steady"
    streak = 0
    for total in reversed(recent):
        if total < low:
            streak += 1
        else:
            break

    return _finding(
        "steps", status, direction=direction,
        magnitude=average - low, unit="steps/day",
        value=average, window=f"{len(recent)} days", days_in_a_row=streak,
        confidence=0.75, have=len(recent), need=None, need_unit="days",
        median=average, low=low, high=high, basis=basis, steps_today=steps_today,
        evidence=[
            f"Median of {len(recent)} completed days: {average:,} steps.",
            f"Reference plateau: {low:,}-{high:,} steps ({basis}).",
            f"{streak} consecutive completed day(s) below {low:,}.",
            "Wrist devices can differ from research hip counters by roughly 20%.",
        ],
    )


# ---------------------------------------------------------------- circadian
def circadian(day_rows, night_rows):
    """Day-night heart-rate amplitude: exploratory, not a clinical index."""
    per_day = {}
    for date, rows in day_rows.items():
        day = [bpm for moment, bpm in rows if 9 <= moment.hour < 21]
        if len(day) >= 24:
            per_day[date] = statistics.median(day)

    amplitudes = []
    for date, daytime in per_day.items():
        night = [bpm for moment, bpm in night_rows.get(date, []) if moment.hour < 7]
        if len(night) >= MIN_RESTING_SAMPLES:
            amplitudes.append(daytime - statistics.median(night))

    if len(amplitudes) < 2:
        return _finding(
            "circadian", "building", direction="unknown", unit="bpm",
            window=f"{len(amplitudes)} days", confidence=0.0,
            have=len(amplitudes), need=2, need_unit="days",
            evidence=[
                f"{len(amplitudes)} of 2 days with both daytime and night-time coverage.",
                "Exploratory only; no validated circadian index is claimed.",
            ],
        )

    value = round(statistics.median(amplitudes))
    return _finding(
        "circadian", "info", direction="steady",
        magnitude=value, unit="bpm", value=value,
        window=f"{len(amplitudes)} days", days_in_a_row=0,
        confidence=0.4, have=len(amplitudes), need=None, need_unit="days",
        evidence=[
            f"Median day-night difference {value} bpm over {len(amplitudes)} days.",
            "Derived from 5-minute optical samples, not a validated circadian index.",
        ],
    )
