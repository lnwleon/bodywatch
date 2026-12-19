"""Evidence-based insight engine: numbers from analytics, words from here.

Every metric is (a) computable from what this watch actually measures, (b)
compared against *your own* baseline where a population threshold would be
wrong, and (c) labelled with how much it can be trusted. The arithmetic lives
in `analytics.py`; this module only chooses wording and never adds a number
that the finding did not contain.

Deliberately absent: diagnosis, risk scores, and anything derived from a number
this device does not measure (SpO2, blood pressure, ECG, VO2max).
"""

import json
from datetime import datetime, timedelta
from pathlib import Path

import analytics
import narrator

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.json"
DEFAULT_CONFIG = {"age": None, "sex": None, "step_target": None}


# ---------------------------------------------------------------- helpers
def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            return {**DEFAULT_CONFIG, **json.loads(CONFIG_PATH.read_text(encoding="utf-8"))}
        except (json.JSONDecodeError, OSError):
            pass
    return dict(DEFAULT_CONFIG)


def _clamp_int(value, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number < low or number > high:
        return None
    return number


def update_config(changes: dict) -> dict:
    """Merge user settings into config.json. Invalid values are dropped."""
    current = load_config()
    if "age" in changes:
        current["age"] = _clamp_int(changes.get("age"), 10, 110)
    if "step_target" in changes:
        current["step_target"] = _clamp_int(changes.get("step_target"), 1000, 50000)
    if "sex" in changes:
        sex = changes.get("sex")
        current["sex"] = sex if sex in ("female", "male") else None
    CONFIG_PATH.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


def _by_day(hr: list[list[int]]) -> dict[str, list[tuple[datetime, int]]]:
    days: dict[str, list[tuple[datetime, int]]] = {}
    for epoch, bpm in hr:
        moment = datetime.fromtimestamp(epoch)
        days.setdefault(moment.date().isoformat(), []).append((moment, bpm))
    return days


def _insight(id, title, status, value, unit, detail, confidence, evidence,
             have=None, need=None, need_unit="days", action=None, note=None):
    return {
        "id": id, "title": title, "status": status,
        "value": value, "unit": unit, "detail": detail,
        "confidence": confidence, "evidence": evidence,
        "have": have, "need": need, "need_unit": need_unit,
        "action": action, "note": note,
    }


def _night_label(date_text: str) -> str:
    """'2026-12-12' -> '11-12 Dec' (the night that ends on that morning)."""
    moment = datetime.fromisoformat(date_text)
    start = moment - timedelta(days=1)
    return f"{start.day}-{moment.day} {moment.strftime('%b')}"


# ---------------------------------------------------------------- metrics
def resting_hr(finding):
    """Night-time median and its deviation from the person's own baseline."""
    citation = ("Night HR vs your own baseline (Kailuan 2014; Gutenberg 2019).")
    if finding["status"] == "insufficient":
        return _insight(
            "resting_hr", "Resting heart rate", "insufficient", None, "bpm",
            "No night-time heart-rate samples yet.", 0.0, citation,
            have=0, need=finding["need"], need_unit="nights", note="wear it overnight",
        )

    night = _night_label(finding["night"])
    note = f"night of {night} · {finding['samples']} samples"

    if finding["status"] == "building":
        return _insight(
            "resting_hr", "Resting heart rate", "building", finding["value"], "bpm",
            f"Night of {night}: {finding['value']} bpm. A personal baseline needs "
            f"about a week of nights; {finding['have']} usable "
            f"{'night' if finding['have'] == 1 else 'nights'} so far.",
            0.4, citation, have=finding["have"], need=finding["need"],
            need_unit="nights", note=note,
        )

    if finding["status"] == "alert":
        verdict = "well above your baseline"
    elif finding["status"] == "watch" and finding["direction"] == "down":
        verdict = "well below your baseline"
    elif finding["status"] == "watch":
        verdict = "above your baseline"
    else:
        verdict = "in line with your baseline"

    return _insight(
        "resting_hr", "Resting heart rate", finding["status"],
        finding["value"], "bpm",
        f"Night of {night}: {finding['value']} bpm, {finding['magnitude']:+.1f} vs "
        f"your baseline ({round(finding['baseline_median'])} bpm, "
        f"z = {finding['z']:+.1f}). This is {verdict}.",
        finding["confidence"],
        "Association, not proof: +18% mortality per 10 bpm across a population "
        "(Kailuan 2014, n=92,562) and a J-shaped curve with a nadir near 64 bpm "
        "(Gutenberg 2019, n=15,010). Only your own trend matters here.",
        have=finding["have"], need=None, need_unit="nights", note=note,
        action=None if finding["status"] == "ok" else
               "One bad night is normal (heat, alcohol, late meals, training). Two or "
               "three in a row, or any night that comes with feeling unwell, is worth acting on.",
    )


def illness_signal(finding):
    """Two-tier resting-HR anomaly flag, in the style of Mishra 2020."""
    citation = ("Resting-HR anomaly detection (Mishra 2020, Nat Biomed Eng): 63% of "
                "infections flagged, 0.66 false alarms per month in healthy people.")
    if finding["status"] == "building":
        return _insight(
            "illness", "Resting HR drift", "building", None, None,
            f"A raised resting heart rate can precede symptoms, but only against a "
            f"personal baseline. {finding['have']} of 14 days collected.",
            0.0, citation, have=finding["have"], need=finding["need"],
            note=f"{finding['have']} of 14 days",
        )

    if finding["status"] == "alert":
        return _insight(
            "illness", "Resting HR drift", "alert", finding["value"], "z",
            "Resting heart rate has been elevated for two consecutive days. That pattern "
            "often precedes a respiratory infection — it also appears with alcohol, poor "
            "sleep, heat, stress and hard training. It is a prompt to look, not a diagnosis.",
            finding["confidence"], citation,
            action="If you feel unwell, rest and consider a test. If not, check sleep, "
                   "alcohol and training load before worrying.",
            note=f"z = {finding['value']:+.1f} for 2 days",
        )

    if finding["status"] == "watch":
        return _insight(
            "illness", "Resting HR drift", "watch", finding["value"], "z",
            f"Resting heart rate has drifted up without any single day standing out "
            f"({finding['days_in_a_row']} days at or above z {analytics.CUSUM_K:+.1f}). "
            f"That can happen with a coming infection, poor sleep, alcohol or training "
            f"load. It is a prompt to look, not a diagnosis.",
            finding["confidence"], citation,
            action="If you feel unwell, rest and consider a test. If not, check sleep, "
                   "alcohol and training load before worrying.",
            note=f"drift · {finding['days_in_a_row']} days",
        )

    return _insight(
        "illness", "Resting HR drift", "ok", finding["value"], "z",
        "No sustained resting-HR elevation in the last two days.",
        finding["confidence"],
        "Resting-HR anomaly detection (Mishra 2020). Absence of a signal is weak evidence, "
        "not reassurance.",
        note=f"z = {finding['value']:+.1f}",
    )


def sleep_regularity(finding):
    """Sleep-timing regularity. NOT the published SRI - that needs 1-min data."""
    citation = ("Sleep regularity outperforms sleep duration for mortality prediction "
                "(Windred 2024, SLEEP, n=60,977).")
    if finding["status"] == "building":
        return _insight(
            "sleep_regular", "Sleep timing regularity", "building", None, None,
            f"Needs {finding['need']} nights with a usable sleep window; "
            f"{finding['have']} so far.",
            0.0, citation, have=finding["have"], need=finding["need"],
            need_unit="nights", note=f"{finding['have']} usable nights",
        )

    verdict = "consistent" if finding["status"] == "ok" else (
        "somewhat irregular" if finding["magnitude"] <= 60 else "irregular")
    return _insight(
        "sleep_regular", "Sleep timing regularity", finding["status"],
        finding["value"], "min",
        f"Your sleep window typically shifts by ±{finding['magnitude']} min "
        f"({verdict}). Onset ±{finding['onset_dev']} min, "
        f"wake ±{finding['wake_dev']} min.",
        finding["confidence"],
        "Regularity predicts mortality better than duration (Windred 2024, n=60,977; "
        "20-48% lower risk in the most regular group). This proxy uses sleep windows "
        "inferred from heart rate, so it is coarser than the published index.",
        action=None if finding["status"] == "ok" else
               "A fixed wake time is the easier lever: it drags bedtime with it.",
        note=f"{finding['have']} nights · ±{finding['magnitude']} min",
    )


def _step_range(age, override):
    if override:
        return override, int(override * 1.3), "your configured target"
    if age and age >= 60:
        return 6000, 8000, "age 60+ plateau (6000-8000)"
    if age:
        return 8000, 10000, "under-60 plateau (8000-10000)"
    return 7000, 10000, "generic range - set your age in Settings"


def steps_vs_reference(finding):
    """Age-dependent plateau from the steps/mortality meta-analysis."""
    citation = ("Steps vs all-cause mortality (Paluch 2022, Lancet Public Health, n=47,471).")
    today = finding.get("steps_today")

    if finding["status"] == "building":
        last = finding["value"]
        detail = (f"{finding['have']} completed day(s) of history — a weekly average "
                  "needs at least 3")
        detail += (", so this is the last full day, not an average." if last else ".")
        if today:
            detail += f" Today so far: {today:,}."
        return _insight(
            "steps", "Daily steps", "building", last, "steps",
            detail, 0.3, citation, have=finding["have"], need=finding["need"],
            note=f"{finding['have']} completed days",
        )

    verdict = (f"at or above the {finding['basis']}" if finding["status"] == "ok"
               else (f"slightly below the {finding['basis']}"
                     if finding["magnitude"] > -0.3 * finding["low"]
                     else f"below the {finding['basis']}"))
    return _insight(
        "steps", "Daily steps", finding["status"], finding["value"], "steps/day",
        f"Median of your last {finding['have']} completed days: "
        f"{finding['value']:,}, {verdict}."
        + (f" Today so far: {today:,}." if today else ""),
        finding["confidence"],
        "Risk falls with steps up to 6000-8000/day (60+) or 8000-10000 (<60), then "
        "plateaus (Paluch 2022). Wrist devices can differ from research hip counters by "
        "~20%, so treat the range as approximate.",
        action=None if finding["status"] == "ok" else
               "The first 2,000 steps above a sedentary day carry most of the benefit; "
               "a 20-minute walk after a meal is an easy block.",
        note=f"median of {finding['have']} of last 7 days",
    )


def circadian_shape(finding):
    """Day-night heart-rate amplitude: exploratory, not a clinical index."""
    citation = ("Exploratory. Derived from 5-minute optical samples, not from a validated "
                "circadian index.")
    if finding["status"] == "building":
        return _insight(
            "circadian", "Day-night HR swing", "building", None, "bpm",
            f"Needs 2 days with both daytime and night-time coverage; "
            f"{finding['have']} so far.",
            0.0, citation, have=finding["have"], need=finding["need"],
            note=f"{finding['have']} days with full coverage",
        )
    return _insight(
        "circadian", "Day-night HR swing", "info", finding["value"], "bpm",
        f"Daytime heart rate runs about {finding['value']} bpm above your night-time "
        f"level. Ablation of this swing is associated with poor recovery, but the number "
        f"is device-specific so only your own trend is informative.",
        finding["confidence"], citation,
    )


def data_quality(hr_slots, days, nights):
    if not hr_slots:
        return _insight("quality", "Wear coverage", "alert", 0, "%",
                        "No heart-rate data at all.", 0.0,
                        "Data sufficiency gate.", have=0, need=1)
    span_days = max(1, len(days))
    expected = span_days * 288
    coverage = min(100, round(len(hr_slots) / expected * 100))
    status = "ok" if coverage >= 60 else ("watch" if coverage >= 30 else "alert")
    return _insight(
        "quality", "Wear coverage", status, coverage, "%",
        f"{len(hr_slots):,} five-minute slots across {span_days} day(s). "
        f"Everything above is only as good as this number.",
        1.0,
        "Direct measurement. Missing samples are excluded, never plotted as zero.",
        action=None if status == "ok" else
               "Wear it overnight and through the day; gaps look like bradycardia on a chart.",
        note=f"{len(hr_slots):,} slots · {span_days} days",
    )


# ---------------------------------------------------------------- assembly
def build(payload: dict) -> dict:
    config = load_config()
    hr = payload.get("hr") or []
    days = _by_day(hr)
    device = payload.get("device") or {}
    nights = analytics.resting_nights(days)
    night_rows = {
        date: [row for row in rows if row[0].hour < 7]
        for date, rows in days.items()
    }

    completed = sorted(
        (d["date"], d["steps"]) for d in payload.get("days", [])
        if d.get("steps")  # a zero total means "not worn", not a zero-step day
    )
    totals = [steps for _, steps in completed]
    low, high, basis = _step_range(config.get("age"), config.get("step_target"))

    findings = {
        "resting_hr": analytics.resting_hr(nights),
        "illness": analytics.illness(analytics.resting_z_values(nights)),
        "sleep_regular": analytics.sleep_regularity(payload.get("coach_nights") or []),
        "steps": analytics.steps(totals, low, high, basis,
                                 device.get("steps_today")),
        "circadian": analytics.circadian(days, night_rows),
    }

    insights = [
        resting_hr(findings["resting_hr"]),
        illness_signal(findings["illness"]),
        sleep_regularity(findings["sleep_regular"]),
        steps_vs_reference(findings["steps"]),
        circadian_shape(findings["circadian"]),
        data_quality(hr, days, payload.get("coach_nights") or []),
    ]

    order = {"alert": 0, "watch": 1, "building": 2, "insufficient": 3, "ok": 4, "info": 5}
    insights.sort(key=lambda i: order.get(i["status"], 9))

    finding_list = list(findings.values())
    return {
        "insights": insights,
        "findings": finding_list,
        # the narrator reads the findings list only - never the raw payload
        "narrator": narrator.brief(finding_list),
        "config": config,
        "step_reference": dict(zip(("low", "high", "basis"),
                                  (low, high, basis))),
        "not_possible": [
            ["Blood pressure", "needs a cuff; no PPG-only method is validated"],
            ["Blood oxygen", "the 6R exposes no trustworthy SpO2 command"],
            ["ECG / arrhythmia", "no electrodes - single-point PPG cannot detect AFib reliably"],
            ["VO2max / fitness score", "needs GPS + heart-rate response to graded effort"],
            ["Stress score", "vendor-defined; we cannot verify what it means"],
            ["Medical diagnosis", "not possible and not attempted"],
        ],
    }
