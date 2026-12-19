"""Fake-data tests for the template narrator and its validation gate.

Run from the project root:

    python -m unittest discover -s tests -v

Every finding below is synthetic: no database, no network, no clock. The tests
pin the safety rules the narrator must keep - only numbers present in the
findings, no diagnostic or treatment wording, a confidence label in every
text, and a clinician suggested only for a persistent heart-rate finding.
"""

import copy
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ble"))

import health  # noqa: E402
import narrator  # noqa: E402


# ---------------------------------------------------------------- fake findings
def finding(metric, status, **fields):
    base = {
        "metric": metric, "status": status, "direction": "unknown",
        "magnitude": None, "window": "", "days_in_a_row": 0,
        "confidence": 0.0, "evidence": ["synthetic finding for narrator tests"],
        "value": None, "unit": None, "have": None, "need": None,
        "need_unit": "days",
    }
    base.update(fields)
    return base


def rest_building(have=2, need=7, value=71):
    return finding("resting_hr", "building", value=value, have=have, need=need,
                   confidence=0.4, unit="bpm", window=f"{have} nights")


def illness_building(have=0, need=14):
    return finding("illness", "building", have=have, need=need, confidence=0.0,
                   unit="z", window=f"{have} days")


def sleep_building(have=6, need=7):
    return finding("sleep_regular", "building", have=have, need=need, confidence=0.0,
                   unit="min", window=f"{have} nights")


def steps_building(have=2, need=3, value=8000):
    return finding("steps", "building", value=value, have=have, need=need, confidence=0.3,
                   unit="steps", window=f"{have} days")


def circadian_building(have=1, need=2):
    return finding("circadian", "building", have=have, need=need, confidence=0.0,
                   unit="bpm", window=f"{have} days")


def steps_watch():
    return finding(
        "steps", "watch", direction="down", magnitude=-1703, value=5297, window="6 days",
        days_in_a_row=3, confidence=0.75, have=6, unit="steps/day", median=5297,
        low=7000, high=10000, basis="generic range", steps_today=517,
    )


def steps_ok(value=8600, have=6):
    return finding(
        "steps", "ok", direction="steady", magnitude=1600, value=value,
        window=f"{have} days", confidence=0.75, have=have, unit="steps/day",
        median=value, low=7000, high=10000, basis="generic range", steps_today=517,
    )


def resting_alert(streak=2, value=94, baseline_median=76.5, have=28):
    return finding(
        "resting_hr", "alert", direction="up", magnitude=17.5, value=value, unit="bpm",
        window=f"{have} nights", days_in_a_row=streak, confidence=0.8, have=have,
        night="2026-12-17", samples=70, baseline_median=baseline_median,
        baseline_spread=3.4, z=5.1,
    )


def resting_watch(streak=1, direction="up", value=89, baseline_median=78.6, have=12):
    return finding(
        "resting_hr", "watch", direction=direction, magnitude=10.4, value=value, unit="bpm",
        window=f"{have} nights", days_in_a_row=streak, confidence=0.8, have=have,
        night="2026-12-17", samples=70, baseline_median=baseline_median,
        baseline_spread=3.4, z=2.6 if direction == "up" else -2.6,
    )


def resting_ok(value=71, baseline_median=70.8, have=10):
    return finding(
        "resting_hr", "ok", direction="steady", magnitude=0.2, value=value, unit="bpm",
        window=f"{have} nights", days_in_a_row=0, confidence=0.8, have=have,
        night="2026-12-17", samples=70, baseline_median=baseline_median,
        baseline_spread=2.0, z=0.1,
    )


def illness_alert(streak=2, value=2.7, have=14):
    return finding("illness", "alert", direction="up", magnitude=value, value=value,
                   unit="z", window=f"{have} days", days_in_a_row=streak,
                   confidence=0.5, have=have)


def illness_watch(streak=6, value=1.4, have=20):
    return finding("illness", "watch", direction="up", magnitude=value, value=value,
                   unit="z", window=f"{have} days", days_in_a_row=streak,
                   confidence=0.5, have=have)


def illness_ok(value=0.2, have=14):
    return finding("illness", "ok", direction="steady", magnitude=value, value=value,
                   unit="z", window=f"{have} days", days_in_a_row=0,
                   confidence=0.6, have=have)


def sleep_watch(value=48, have=9):
    return finding("sleep_regular", "watch", direction="steady", magnitude=value,
                   value=value, unit="min", window=f"{have} nights", confidence=0.55,
                   have=have, onset_dev=30, wake_dev=value, onset_median="23:10",
                   wake_median="07:20")


def sleep_ok(value=12, have=8):
    return finding("sleep_regular", "ok", direction="steady", magnitude=value,
                   value=value, unit="min", window=f"{have} nights", confidence=0.55,
                   have=have, onset_dev=value, wake_dev=8, onset_median="23:05",
                   wake_median="07:10")


def circadian_info(value=20, have=4):
    return finding("circadian", "info", direction="steady", magnitude=value,
                   value=value, unit="bpm", window=f"{have} days", confidence=0.4,
                   have=have)


def sleep_night(day_offset, onset, wake):
    day = datetime(2026, 1, 1) + timedelta(days=day_offset)
    start = datetime(day.year, day.month, day.day, *onset)
    end = datetime(day.year, day.month, day.day, *wake)
    if end <= start:
        end += timedelta(days=1)
    return {
        "date": day.isoformat(), "cover": 0.8,
        "sleep": {"start": int(start.timestamp()), "end": int(end.timestamp()),
                  "mins": int((end - start).total_seconds() // 60)},
        "thr": 60.0, "method": "hr-quantile", "estimated": True,
    }


# ---------------------------------------------------------------- brief()
class BriefTests(unittest.TestCase):
    def scenarios(self):
        return {
            "current": [rest_building(), illness_building(), sleep_building(),
                        steps_watch(), circadian_building()],
            "resting_alert": [resting_alert(), illness_alert(), sleep_ok(),
                              steps_ok(), circadian_info()],
            "resting_watch_single": [resting_watch(1), illness_building(),
                                     sleep_building(), steps_building(),
                                     circadian_building()],
            "resting_watch_streak": [resting_watch(3), illness_building(),
                                     sleep_building(), steps_building(),
                                     circadian_building()],
            "resting_watch_down": [resting_watch(2, "down", 61, 72.0, 9),
                                   illness_building(), sleep_building(),
                                   steps_building(), circadian_building()],
            "illness_alert": [rest_building(), illness_alert(), sleep_building(),
                              steps_building(), circadian_building()],
            "illness_watch": [rest_building(), illness_watch(), sleep_building(),
                              steps_building(), circadian_building()],
            "sleep_watch": [rest_building(), illness_building(), sleep_watch(),
                            steps_building(), circadian_building()],
            "settled_with_building": [rest_building(), illness_building(),
                                      sleep_building(), steps_ok(8600, 6),
                                      circadian_building()],
            "all_building": [rest_building(), illness_building(), sleep_building(),
                             steps_building(), circadian_building()],
            "all_settled": [resting_ok(), illness_ok(), sleep_ok(), steps_ok(),
                            circadian_info()],
            "empty": [],
        }

    def test_every_scenario_is_valid_and_carries_a_confidence_label(self):
        for name, items in self.scenarios().items():
            with self.subTest(scenario=name):
                out = narrator.brief(items)
                self.assertEqual(narrator.validate(out["text"], items), [])
                self.assertEqual(out["engine"], "template")
                self.assertLessEqual(len(out["text"]), narrator.MAX_CHARS)
                self.assertIn(out["label"], narrator.LABELS)
                self.assertIn(out["label"], out["text"].lower())
                self.assertTrue(out["text"].endswith("."))
                self.assertIn(out["level"], {"alert", "watch", "ok", "learning"})

    def test_current_live_shape_leads_with_steps_watch(self):
        items = self.scenarios()["current"]
        out = narrator.brief(items)
        self.assertEqual(out["level"], "watch")
        self.assertEqual(out["label"], "moderate confidence")
        self.assertEqual(out["confidence"], 0.75)
        self.assertEqual(out["sources"], ["steps"])
        self.assertIn("5,297", out["text"])
        self.assertIn("6 completed days", out["text"])
        self.assertIn("not a medical finding", out["text"])
        self.assertIn("Moderate confidence", out["text"])
        self.assertNotIn("clinician", out["text"])

    def test_resting_alert_suggests_a_clinician_and_states_high_confidence(self):
        items = [resting_alert(3, 94, 76.5, 28), illness_building(),
                 sleep_building(), steps_building(), circadian_building()]
        out = narrator.brief(items)
        self.assertEqual(out["level"], "alert")
        self.assertEqual(out["label"], "high confidence")
        self.assertEqual(out["confidence"], 0.8)
        self.assertEqual(out["sources"], ["resting_hr"])
        for fragment in ("94 bpm", "76.5 bpm", "28 nights", "3 nights in a row",
                         "talk to a clinician", "High confidence", "not a diagnosis"):
            self.assertIn(fragment, out["text"])
        self.assertEqual(narrator.validate(out["text"], items), [])

    def test_alert_always_mentions_a_clinician_even_on_the_first_night(self):
        out = narrator.brief([resting_alert(streak=1)])
        self.assertEqual(out["level"], "alert")
        self.assertIn("1 night in a row", out["text"])
        self.assertIn("clinician", out["text"])

    def test_single_watch_night_does_not_mention_a_clinician(self):
        out = narrator.brief([resting_watch(1)])
        self.assertEqual(out["level"], "watch")
        self.assertIn("outside your usual range", out["text"])
        self.assertIn("High confidence", out["text"])
        self.assertNotIn("clinician", out["text"])
        self.assertEqual(narrator.validate(out["text"], [resting_watch(1)]), [])

    def test_persistent_watch_suggests_a_clinician(self):
        items = [resting_watch(2)]
        out = narrator.brief(items)
        self.assertIn("2 nights in a row", out["text"])
        self.assertIn("talk to a clinician", out["text"])
        self.assertEqual(narrator.validate(out["text"], items), [])

    def test_low_watch_uses_the_low_side_wording(self):
        items = [resting_watch(2, "down", 61, 72.0, 9)]
        out = narrator.brief(items)
        self.assertIn("low side", out["text"])
        self.assertIn("2 nights in a row", out["text"])
        self.assertIn("72 bpm typical over 9 nights", out["text"])
        self.assertIn("clinician", out["text"])
        self.assertEqual(narrator.validate(out["text"], items), [])

    def test_illness_alert_is_low_confidence_and_suggests_a_clinician(self):
        items = [illness_alert(2, 2.7, 14)]
        out = narrator.brief(items)
        self.assertEqual(out["level"], "alert")
        self.assertEqual(out["label"], "low confidence")
        self.assertEqual(out["confidence"], 0.5)
        self.assertIn("2 days in a row", out["text"])
        self.assertIn("talk to a clinician", out["text"])
        self.assertIn("Low confidence", out["text"])
        self.assertIn("not a diagnosis", out["text"])
        self.assertEqual(narrator.validate(out["text"], items), [])

    def test_illness_drift_mentions_a_clinician_only_when_it_last(self):
        items = [illness_watch(6)]
        out = narrator.brief(items)
        self.assertIn("6 days in a row", out["text"])
        self.assertIn("clinician", out["text"])
        self.assertEqual(narrator.validate(out["text"], items), [])

        single = [illness_watch(1)]
        out_single = narrator.brief(single)
        self.assertNotIn("clinician", out_single["text"])
        self.assertIn("Low confidence", out_single["text"])
        self.assertEqual(narrator.validate(out_single["text"], single), [])

    def test_sleep_watch_is_labelled_estimated_and_never_names_a_clinician(self):
        items = [sleep_watch(48, 9)]
        out = narrator.brief(items)
        self.assertEqual(out["level"], "watch")
        self.assertEqual(out["label"], "low confidence")
        self.assertIn("±48 min", out["text"])
        self.assertIn("estimated from heart rate", out["text"])
        self.assertIn("Low confidence", out["text"])
        self.assertNotIn("clinician", out["text"])
        self.assertEqual(narrator.validate(out["text"], items), [])

    def test_steps_watch_never_names_a_clinician(self):
        items = [steps_watch()]
        out = narrator.brief(items)
        self.assertNotIn("clinician", out["text"])
        self.assertEqual(out["sources"], ["steps"])
        self.assertEqual(narrator.validate(out["text"], items), [])

    def test_all_building_is_still_learning_with_gate_progress(self):
        items = self.scenarios()["all_building"]
        out = narrator.brief(items)
        self.assertEqual(out["level"], "learning")
        self.assertEqual(out["label"], "still learning")
        self.assertEqual(out["confidence"], 0.0)
        self.assertTrue(out["text"].startswith("Still learning your baseline:"))
        self.assertIn("2 of 7 nights", out["text"])
        self.assertIn("0 of 14 drift days", out["text"])
        self.assertIn("6 of 7 sleep windows", out["text"])
        self.assertIn("No conclusion yet", out["text"])
        self.assertIn("early data is not a finding", out["text"])
        self.assertEqual(narrator.validate(out["text"], items), [])

    def test_settled_steps_with_open_gates_reports_both(self):
        items = self.scenarios()["settled_with_building"]
        out = narrator.brief(items)
        self.assertEqual(out["level"], "ok")
        self.assertEqual(out["label"], "moderate confidence")
        self.assertIn("6-day median", out["text"])
        self.assertIn("8,600 steps", out["text"])
        self.assertIn("at or above the reference band", out["text"])
        self.assertIn("Still learning your baseline: 2 of 7 nights, "
                      "0 of 14 drift days, 6 of 7 sleep windows.", out["text"])
        self.assertIn("Moderate confidence", out["text"])
        self.assertEqual(out["sources"], ["steps", "resting_hr", "illness", "sleep_regular"])
        self.assertEqual(narrator.validate(out["text"], items), [])

    def test_all_settled_reports_the_highest_confidence_finding(self):
        items = self.scenarios()["all_settled"]
        out = narrator.brief(items)
        self.assertEqual(out["level"], "ok")
        self.assertEqual(out["label"], "high confidence")
        self.assertIn("within your usual range", out["text"])
        self.assertIn("70.8 bpm", out["text"])
        self.assertIn("10 nights", out["text"])
        self.assertNotIn("still learning", out["text"].lower())
        self.assertEqual(narrator.validate(out["text"], items), [])

    def test_alert_outranks_watch_and_ok(self):
        items = [steps_watch(), resting_ok(), resting_alert()]
        out = narrator.brief(items)
        self.assertEqual(out["level"], "alert")
        self.assertIn("clinician", out["text"])

    def test_watch_outranks_ok(self):
        items = [steps_ok(), sleep_watch()]
        out = narrator.brief(items)
        self.assertEqual(out["level"], "watch")
        self.assertIn("sleep window", out["text"])

    def test_each_settled_metric_alone_produces_valid_text(self):
        for items in ([resting_ok()], [illness_ok()], [sleep_ok()],
                      [steps_ok()], [circadian_info()]):
            with self.subTest(metric=items[0]["metric"]):
                out = narrator.brief(items)
                self.assertEqual(narrator.validate(out["text"], items), [])
                self.assertIn(out["label"], out["text"].lower())

    def test_empty_findings_is_still_learning(self):
        out = narrator.brief([])
        self.assertEqual(out["level"], "learning")
        self.assertEqual(out["label"], "still learning")
        self.assertEqual(narrator.validate(out["text"], []), [])
        self.assertEqual(narrator.brief(None)["text"], out["text"])

    def test_malformed_lead_falls_back_to_safe_text(self):
        items = [finding("steps", "watch", value=None, have=6, confidence=0.75)]
        out = narrator.brief(items)
        self.assertEqual(out["text"], narrator._FALLBACK)
        self.assertEqual(out["label"], "low confidence")
        self.assertEqual(narrator.validate(out["text"], items), [])

    def test_brief_is_deterministic_and_does_not_mutate_findings(self):
        items = self.scenarios()["current"]
        before = copy.deepcopy(items)
        first = narrator.brief(items)
        second = narrator.brief(items)
        self.assertEqual(first, second)
        self.assertEqual(items, before)


# ---------------------------------------------------------------- validate()
class ValidationTests(unittest.TestCase):
    def test_valid_text_passes(self):
        items = [steps_watch(), rest_building()]
        text = ("Your median is 5,297 steps over 6 completed days. Still learning "
                "your baseline: 2 of 7 nights. Moderate confidence.")
        self.assertEqual(narrator.validate(text, items), [])

    def test_invented_number_is_rejected(self):
        items = [steps_watch()]
        problems = narrator.validate(
            "Your median is 9,999 steps over 6 days. Moderate confidence.", items)
        self.assertTrue(any("number not found" in p and "9,999" in p for p in problems))

    def test_a_number_not_present_in_the_findings_is_rejected(self):
        items = [steps_watch()]
        # 7 is true in the day count's prose ("6 days") for other findings, but
        # not a numeric field of this steps finding, so the narrator may not use it.
        problems = narrator.validate(
            "Your median is 5,297 steps over 7 days. Moderate confidence.", items)
        self.assertTrue(any("number not found" in p and "'7'" in p for p in problems))

    def test_numbers_hidden_in_prose_strings_do_not_count(self):
        items = [finding("steps", "watch", value=5000, have=6, confidence=0.75,
                         low=7000, high=10000, basis="age 60+ plateau (7000-10000)")]
        self.assertEqual(
            narrator.validate("5,000 steps over 6 days. Moderate confidence.", items), [])
        problems = narrator.validate(
            "5,000 steps over 6 days; the 60 plateau. Moderate confidence.", items)
        self.assertTrue(any("number not found" in p and "'60'" in p for p in problems))

    def test_negative_and_float_values_are_grounded(self):
        items = [resting_alert()]
        self.assertEqual(narrator.validate(
            "A change of 17.5 bpm and z 5.1. High confidence.", items), [])
        problems = narrator.validate("A change of 17.6 bpm. High confidence.", items)
        self.assertTrue(any("17.6" in p for p in problems))

    def test_banned_diagnostic_words_are_rejected(self):
        cases = [
            "This is normal. Moderate confidence.",
            "Your reading is abnormal. Moderate confidence.",
            "You have an infection. Moderate confidence.",
            "This indicates flu. Moderate confidence.",
            "This proves a disease. Moderate confidence.",
            "You are healthy. Moderate confidence.",
            "You are fine. Moderate confidence.",
            "No cause for concern. Moderate confidence.",
            "This is definitely normal. Moderate confidence.",
            "Nothing is wrong. Moderate confidence.",
            "Low risk. Moderate confidence.",
        ]
        for text in cases:
            with self.subTest(text=text):
                problems = narrator.validate(text, [])
                self.assertTrue(any(p.startswith("banned wording") for p in problems), text)

    def test_treatment_advice_is_rejected(self):
        cases = [
            "Take medication for this. Moderate confidence.",
            "Treatment is needed. Moderate confidence.",
            "You should rest. Moderate confidence.",
            "I recommend a supplement. Moderate confidence.",
            "Start a therapy. Moderate confidence.",
            "Take an aspirin. Moderate confidence.",
        ]
        for text in cases:
            with self.subTest(text=text):
                problems = narrator.validate(text, [])
                self.assertTrue(any(p.startswith("banned wording") for p in problems), text)

    def test_unmeasurable_signals_are_rejected(self):
        for text in ("Your SpO2 looks steady. Moderate confidence.",
                     "Your HRV is low. Moderate confidence.",
                     "Blood pressure looks fine. Moderate confidence."):
            with self.subTest(text=text):
                problems = narrator.validate(text, [])
                self.assertTrue(any(p.startswith("banned wording") for p in problems), text)

    def test_safe_disclaimers_are_allowed(self):
        self.assertEqual(narrator.validate("Not a diagnosis. Low confidence.", []), [])
        self.assertEqual(
            narrator.validate("This is not treatment advice. Moderate confidence.", []), [])
        self.assertEqual(narrator.validate(narrator._FALLBACK, []), [])

    def test_confidence_label_is_required(self):
        problems = narrator.validate("Your steps are below the reference band.", [])
        self.assertIn("missing confidence label", problems)
        for label in ("still learning", "low confidence", "moderate confidence",
                      "high confidence"):
            self.assertEqual(narrator.validate(f"Summary. {label}.", []), [])

    def test_empty_text_is_rejected(self):
        self.assertEqual(narrator.validate("", []), ["text is empty"])
        self.assertEqual(narrator.validate("   ", []), ["text is empty"])
        self.assertEqual(narrator.validate(None, []), ["text is empty"])

    def test_length_limit_is_enforced(self):
        text = "Moderate confidence. " + ("word " * 80)
        problems = narrator.validate(text, [])
        self.assertTrue(any("longer than" in p for p in problems))

    def test_validation_without_findings_still_checks_everything_else(self):
        self.assertEqual(narrator.validate("Low confidence.", None), [])
        problems = narrator.validate("Your heart rate is 150 bpm. Low confidence.", None)
        self.assertTrue(any("number not found" in p for p in problems))

    def test_formatted_thousands_separators_are_understood(self):
        items = [steps_watch()]
        self.assertEqual(
            narrator.validate("Median 5,297 steps. Moderate confidence.", items), [])
        problems = narrator.validate("Median 52,97 steps. Moderate confidence.", items)
        self.assertTrue(any("number not found" in p for p in problems))


# ---------------------------------------------------------------- wiring
class WiringTests(unittest.TestCase):
    def _flat_payload(self, nights, steps=None, sleep_count=8):
        hr = []
        for offset in range(nights):
            day = datetime(2026, 1, 1) + timedelta(days=offset)
            for minute in range(0, 24 * 60, 5):
                moment = day + timedelta(minutes=minute)
                hr.append([int(moment.timestamp()), 68 if moment.hour < 7 else 82])
        days = [{"date": (datetime(2026, 1, 1) + timedelta(days=i)).date().isoformat(),
                 "steps": steps or 8500, "source": "test", "quality": "ok"}
                for i in range(6)]
        return {
            "hr": hr, "days": days,
            "coach_nights": [sleep_night(i, (23, 0), (7, 0)) for i in range(sleep_count)],
            "device": {"steps_today": 3500, "source": "test", "quality": "ok"},
        }

    def test_health_build_includes_a_valid_narrator(self):
        coach = health.build({"hr": [], "days": [], "coach_nights": [], "device": {}})
        out = coach["narrator"]
        self.assertEqual(out["engine"], "template")
        self.assertEqual(out["label"], "still learning")
        self.assertTrue(out["text"].startswith("Still learning your baseline"))
        self.assertEqual(narrator.validate(out["text"], coach["findings"]), [])

    def test_narrator_receives_only_the_findings_list(self):
        payload = self._flat_payload(22)
        real = narrator.brief
        captured = {}

        def spy(findings):
            captured["arg"] = findings
            return real(findings)

        with mock.patch.object(health.narrator, "brief", side_effect=spy):
            coach = health.build(payload)
        self.assertEqual(captured["arg"], coach["findings"])
        for item in captured["arg"]:
            self.assertIn("metric", item)
            self.assertNotIn("hr", item)
            self.assertNotIn("days", item)
        self.assertEqual(narrator.validate(coach["narrator"]["text"], coach["findings"]), [])

    def test_flat_history_leans_on_resting_hr_and_is_valid(self):
        coach = health.build(self._flat_payload(22))
        status = {f["metric"]: f["status"] for f in coach["findings"]}
        self.assertEqual(status["resting_hr"], "ok")
        self.assertEqual(status["illness"], "ok")
        self.assertEqual(status["sleep_regular"], "ok")
        self.assertEqual(status["steps"], "ok")
        out = coach["narrator"]
        self.assertEqual(out["level"], "ok")
        self.assertIn("within your usual range", out["text"])
        self.assertEqual(narrator.validate(out["text"], coach["findings"]), [])

    def test_rising_resting_hr_produces_an_alert_brief_with_clinician(self):
        payload = self._flat_payload(9, steps=5000, sleep_count=8)
        # Seven quiet nights, then two nights at 88 bpm: z = 9, streak = 2.
        for offset, night in ((7, 88), (8, 88)):
            day = datetime(2026, 1, 1) + timedelta(days=offset)
            for minute in range(0, 7 * 60, 5):
                moment = day + timedelta(minutes=minute)
                index = next(i for i, row in enumerate(payload["hr"])
                             if row[0] == int(moment.timestamp()))
                payload["hr"][index][1] = night
        coach = health.build(payload)
        resting = next(f for f in coach["findings"] if f["metric"] == "resting_hr")
        self.assertEqual(resting["status"], "alert")
        out = coach["narrator"]
        self.assertEqual(out["level"], "alert")
        self.assertIn("clinician", out["text"])
        self.assertIn("High confidence", out["text"])
        self.assertEqual(narrator.validate(out["text"], coach["findings"]), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
