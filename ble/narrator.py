"""Narrator: one short, safe paragraph built from findings only.

The input is strictly the findings list produced by `analytics.py` - never raw
readings, never the full payload. `brief()` turns the highest-priority finding
into a plain-language sentence with a confidence label; `validate()` is the
gate every sentence must pass:

* every number in the text must exist as a numeric value in the findings
  (so the narrator cannot invent a measurement),
* no diagnostic, normal/abnormal, treatment or over-reassuring wording,
* a confidence label ("still learning" / low / moderate / high confidence)
  must be present.

This module is the deterministic template engine. A local LLM may be added
later behind the same two functions; it would receive this same findings JSON
and its output would go through this same `validate()` gate. No model runs
here and no data leaves the machine.
"""

import math
import re

ENGINE = "template"
MAX_CHARS = 320
LABELS = ("still learning", "low confidence", "moderate confidence", "high confidence")
_CONFIDENCE_RE = re.compile(r"\b(" + "|".join(LABELS) + r")\b", re.IGNORECASE)

# Numbers the narrator may quote: plain integers, decimals, or thousands
# separators. The lookbehind stops a digit inside a word ("h2o") matching.
_NUMBER_RE = re.compile(r"(?<![\w.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")

# Safe disclaimers are removed before the banned-word pass, so "not a
# diagnosis" is allowed while a diagnostic claim is not.
_SAFE_PHRASES = re.compile(
    r"\b(?:not a diagnosis|not a medical device|not a medical finding|not treatment advice)\b",
    re.IGNORECASE,
)

_BANNED = [re.compile(pattern, re.IGNORECASE) for pattern in (
    # diagnosis / certainty
    r"\bdiagnos(?:e|es|ed|ing|is|tic|tics)\b",
    r"\bnormal(?:ly)?\b", r"\babnormal(?:ly)?\b",
    r"\bhealthy\b", r"\bunhealthy\b",
    r"\bdisease\b", r"\bdisorder\b", r"\bcondition\b", r"\bsyndrome\b",
    r"\binfect(?:ed|ion|ions|ious)?\b", r"\bfever\b", r"\bflu\b", r"\bcovid\b",
    r"\bvirus(?:es)?\b", r"\bsick(?:ness)?\b",
    r"\b(?:heart attack|stroke|cancer|diabetes|arrhythmia|tachycardia|bradycardia)\b",
    r"\bindicates?\b", r"\bproves?\b", r"\bconfirms?\b", r"\bmeans you\b",
    r"\byou have\b", r"\byou've got\b", r"\bsuffering\b",
    r"\bdefinitely\b", r"\bcertainly\b",
    # treatment advice
    r"\bcur(?:e|es|ed)\b", r"\btreat(?:s|ed|ing|ment|ments)?\b",
    r"\bmedic(?:ation|ine|ines)\b", r"\bdrugs?\b", r"\bdoses?\b",
    r"\btherap(?:y|ies)\b", r"\bprescri(?:be|bed|ption|ptions)\b",
    r"\bantibiotics?\b", r"\bsupplements?\b",
    r"\b(?:aspirin|ibuprofen|paracetamol|acetaminophen|statin|insulin)\b",
    r"\byou should\b", r"\byou must\b", r"\bi recommend\b",
    # over-reassurance / panic
    r"\bnothing (?:is )?wrong\b", r"\bdon'?t worry\b", r"\bno need to worry\b",
    r"\bno (?:cause for )?(?:concern|alarm)\b",
    r"\b(?:all|everything) (?:is )?(?:fine|good|normal|healthy)\b",
    r"\byou(?:'re| are) (?:fine|ok|okay|good|healthy|normal)\b", r"\brisk\b",
    # signals this watch cannot measure
    r"\bspo2\b", r"\bhrv\b", r"\becg\b", r"\bblood pressure\b", r"\boxygen\b", r"\bvo2\b",
)]

# The order the UI also uses for "which finding leads the summary".
_RANK = {"alert": 5, "watch": 4, "ok": 3, "building": 2, "insufficient": 2, "info": 1}
_PRIORITY = {"resting_hr": 5, "steps": 4, "sleep_regular": 3, "illness": 2, "circadian": 1}
_TRACKED = ("resting_hr", "illness", "sleep_regular")
_HR_METRICS = ("resting_hr", "illness")
_UNITS = {"resting_hr": "nights", "illness": "drift days", "sleep_regular": "sleep windows"}

_FALLBACK = "The findings below stand on their own. Not a diagnosis. Low confidence."


# ---------------------------------------------------------------- helpers
def _label(confidence):
    """Same thresholds the feed uses for its confidence word."""
    try:
        value = float(confidence)
    except (TypeError, ValueError):
        return "low confidence"
    if value >= 0.8:
        return "high confidence"
    if value >= 0.6:
        return "moderate confidence"
    return "low confidence"


def _label_for(finding):
    if finding.get("status") in ("building", "insufficient"):
        return "still learning"
    return _label(finding.get("confidence"))


def _cap(label):
    return label[:1].upper() + label[1:]


def _fmt_int(value):
    return f"{int(value):,}"


def _fmt_float(value):
    return f"{float(value):g}"


def _streak(count, unit="night"):
    count = int(count)
    return f"{count} {unit}{'' if count == 1 else 's'} in a row"


def _allowed_numbers(obj, out):
    """Numeric fields only; numbers hidden inside prose strings do not count."""
    if isinstance(obj, bool) or obj is None:
        return out
    if isinstance(obj, (int, float)):
        if math.isfinite(obj):
            out.add(float(obj))
    elif isinstance(obj, dict):
        for value in obj.values():
            _allowed_numbers(value, out)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            _allowed_numbers(value, out)
    return out


def _parse_number(token):
    return float(token.replace(",", ""))


# ---------------------------------------------------------------- validation
def validate(text, findings):
    """Return a list of problems; an empty list means the text may ship."""
    problems = []
    if not isinstance(text, str) or not text.strip():
        return ["text is empty"]

    if len(text) > MAX_CHARS:
        problems.append(f"text is longer than {MAX_CHARS} characters")

    if not _CONFIDENCE_RE.search(text):
        problems.append("missing confidence label")

    scrubbed = _SAFE_PHRASES.sub(" ", text)
    for pattern in _BANNED:
        match = pattern.search(scrubbed)
        if match:
            problems.append(f"banned wording: {match.group(0)!r}")

    allowed = _allowed_numbers(findings or [], set())
    for token in _NUMBER_RE.findall(text):
        number = _parse_number(token)
        if not any(abs(number - known) < 1e-9 for known in allowed):
            problems.append(f"number not found in findings: {token!r}")

    return problems


# ---------------------------------------------------------------- sentences
def _learning_parts(by_metric):
    """Gate progress for the three tracked baselines, e.g. '2 of 7 nights'."""
    parts, metrics = [], []
    for metric in _TRACKED:
        finding = by_metric.get(metric)
        if not finding or finding.get("status") not in ("building", "insufficient"):
            continue
        have, need = finding.get("have"), finding.get("need")
        if have is None or need is None:
            continue
        parts.append(f"{int(have)} of {int(need)} {_UNITS[metric]}")
        metrics.append(metric)
    return parts, metrics


def _all_building(parts):
    if parts:
        return ("Still learning your baseline: " + ", ".join(parts)
                + ". No conclusion yet; early data is not a finding.")
    return "Still learning your baseline. No conclusion yet; early data is not a finding."


def _resting_sentence(lead, persistent):
    value = lead.get("value")
    baseline = lead.get("baseline_median")
    have = lead.get("have")
    streak = int(lead.get("days_in_a_row") or 0)
    status = lead.get("status")
    if value is None or baseline is None or have is None:
        return None
    context = f"{_fmt_int(value)} bpm last night"
    typical = f"({_fmt_float(baseline)} bpm typical over {_fmt_int(have)} nights)"
    label = _cap(_label_for(lead))
    if status == "alert":
        return (f"Resting heart rate was {context}, outside your usual range {typical}, "
                f"{_streak(streak)}. If it persists or you feel unwell, talk to a clinician. "
                f"{label}; not a diagnosis.")
    if lead.get("direction") == "down":
        side = "outside your usual range on the low side"
    else:
        side = "outside your usual range"
    if persistent:
        return (f"Resting heart rate was {context}, {side} {typical}, "
                f"{_streak(streak)}. If it persists or you feel unwell, talk to a clinician. "
                f"{label}; not a diagnosis.")
    if lead.get("direction") == "down":
        return (f"Resting heart rate was {context}, {side} {typical}. "
                f"{label}; not a diagnosis.")
    return (f"Resting heart rate was {context}, {side} {typical}. One night can follow "
            f"heat, alcohol, late meals or hard training. {label}; not a diagnosis.")


def _illness_sentence(lead, persistent):
    streak = int(lead.get("days_in_a_row") or 0)
    status = lead.get("status")
    label = _cap(_label_for(lead))
    if status == "alert":
        return (f"Resting heart rate has stayed outside your usual range for "
                f"{_streak(streak, 'day')}. That can show up before you feel unwell, but also "
                f"follows poor sleep, alcohol, heat or hard training. If it persists or you feel "
                f"unwell, talk to a clinician. {label}; not a diagnosis.")
    if persistent:
        return (f"Resting heart rate has drifted outside your usual range for "
                f"{_streak(streak, 'day')}. That can follow poor sleep, alcohol, heat or hard "
                f"training, and can show up before you feel unwell. If it persists or you feel "
                f"unwell, talk to a clinician. {label}; not a diagnosis.")
    return ("Resting heart rate has drifted outside your usual range. That can follow poor "
            f"sleep, alcohol, heat or hard training. {label}; not a diagnosis.")


def _watch_or_alert(lead):
    """Alert/watch lead. Returns (text, level, label, persistent)."""
    metric = lead.get("metric")
    status = lead.get("status")
    label = _label_for(lead)
    streak = int(lead.get("days_in_a_row") or 0)
    # A clinician is suggested only for a heart-rate finding that has persisted
    # (or is already at alert level). Other metrics never trigger that line.
    persistent = metric in _HR_METRICS and (status == "alert" or streak >= 2)

    if metric == "resting_hr":
        text = _resting_sentence(lead, persistent)
    elif metric == "illness":
        text = _illness_sentence(lead, persistent)
    elif metric == "steps":
        value, have = lead.get("value"), lead.get("have")
        if value is None or have is None:
            return None
        text = (f"Your recent daily steps sit below the reference band: a median of "
                f"{_fmt_int(value)} steps over {_fmt_int(have)} completed days. That is a "
                f"movement signal, not a medical finding. {_cap(label)}.")
    elif metric == "sleep_regular":
        value = lead.get("value")
        if value is None:
            return None
        text = (f"Your inferred sleep window shifts by about ±{_fmt_int(value)} min night "
                f"to night, wider than the steady range. The windows are estimated from heart "
                f"rate alone, not a sleep study. {_cap(label)}.")
    else:
        return None

    if not text:
        return None
    return text, status, label, persistent


def _settled_sentence(lead):
    """Sentence for an ok/info lead when nothing is at alert/watch level."""
    metric = lead.get("metric")
    status = lead.get("status")
    if metric == "resting_hr":
        value, baseline, have = lead.get("value"), lead.get("baseline_median"), lead.get("have")
        if value is None or baseline is None or have is None:
            return None
        return (f"Resting heart rate was {_fmt_int(value)} bpm last night, within your usual "
                f"range ({_fmt_float(baseline)} bpm typical over {_fmt_int(have)} nights).")
    if metric == "illness":
        return "Resting heart rate stayed within your usual range with no sustained drift."
    if metric == "steps":
        value, have = lead.get("value"), lead.get("have")
        if value is None or have is None:
            return None
        return f"Your {_fmt_int(have)}-day median is {_fmt_int(value)} steps, at or above the reference band."
    if metric == "sleep_regular":
        value = lead.get("value")
        if value is None:
            return None
        return (f"Your inferred sleep window shifts by about ±{_fmt_int(value)} min night to "
                f"night, within the steady range; it is estimated from heart rate alone.")
    if metric == "circadian":
        value, have = lead.get("value"), lead.get("have")
        if value is None or have is None:
            return None
        return (f"Daytime heart rate runs about {_fmt_int(value)} bpm above your night-time "
                f"level across {_fmt_int(have)} days; this is exploratory and device-specific.")
    return None


# ---------------------------------------------------------------- public API
def brief(findings):
    """Summarise a findings list in one short, validated paragraph.

    Returns `{text, confidence, label, level, engine, sources}`. Only the
    findings list is read; no raw samples, no clock, no network, no model.
    """
    items = [f for f in (findings or []) if isinstance(f, dict) and f.get("metric")]
    if not items:
        return {
            "text": "Still learning — no findings yet. Sync your watch to start collecting "
                    "your baseline.",
            "confidence": 0.0,
            "label": "still learning",
            "level": "learning",
            "engine": ENGINE,
            "sources": [],
        }

    by_metric = {f["metric"]: f for f in items}
    ordered = sorted(items, key=lambda f: (
        -_RANK.get(f.get("status"), 0),
        -(float(f.get("confidence") or 0.0)),
        -_PRIORITY.get(f.get("metric"), 0),
    ))
    lead = ordered[0]
    status = lead.get("status")
    parts, learning_metrics = _learning_parts(by_metric)

    if status in ("alert", "watch"):
        built = _watch_or_alert(lead)
        if built is None:
            text, confidence, label, level, sources = _FALLBACK, 0.0, "low confidence", status, []
        else:
            text, level, label, _persistent = built
            confidence = float(lead.get("confidence") or 0.0)
            sources = [lead["metric"]]
    elif status in ("ok", "info"):
        lead_sentence = _settled_sentence(lead)
        label = _label_for(lead)
        if lead_sentence is None:
            text, confidence, label, level, sources = _FALLBACK, 0.0, "low confidence", "ok", []
        else:
            if parts:
                learning = "Still learning your baseline: " + ", ".join(parts) + "."
            else:
                learning = ""
            text = " ".join(x for x in (lead_sentence, learning, _cap(label) + ".") if x)
            confidence = float(lead.get("confidence") or 0.0)
            level = "ok"
            sources = [lead["metric"]] + learning_metrics
    else:
        text = _all_building(parts)
        confidence = 0.0
        label = "still learning"
        level = "learning"
        sources = list(learning_metrics)

    if validate(text, items):
        # Templates are tested to pass; if real data ever breaks a rule, the
        # safe fallback still carries a confidence label and no numbers.
        text, confidence, label, sources = _FALLBACK, 0.0, "low confidence", []
        level = level if level in ("alert", "watch", "ok", "learning") else "learning"

    return {
        "text": text,
        "confidence": round(confidence, 2),
        "label": label,
        "level": level,
        "engine": ENGINE,
        "sources": sources,
    }
