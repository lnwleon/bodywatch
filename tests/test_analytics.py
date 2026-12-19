"""Fake-data tests for the deterministic analytics layer.

Run from the project root:

    python -m unittest discover -s tests -v

Everything here is synthetic and fixed: no database, no network, no clock
dependence beyond fixed dates. The tests pin the rules that the UI and the
narrator depend on - gates, 28-night window, MAD spread, CuSum, day/night
streak counting - so a future edit cannot quietly change what a number means.
"""

import json
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ble"))

import analytics  # noqa: E402
import health  # noqa: E402
import sleep as sleep_mod  # noqa: E402

START = date(2026, 1, 1)


def iso_days(count, start=START):
    return [(start + timedelta(days=i)).isoformat() for i in range(count)]


def nights(values):
    """The shape analytics.resting_nights() returns: date -> value + samples."""
    return {
        day: {"value": value, "samples": 70}
        for day, value in zip(iso_days(len(values)), values)
    }


def sleep_night(day_offset, onset, wake):
    """One inferred window; onset and wake are (hour, minute) local times."""
    day = START + timedelta(days=day_offset)
    start = datetime(day.year, day.month, day.day, *onset)
    end = datetime(day.year, day.month, day.day, *wake)
    if end <= start:
        end += timedelta(days=1)
    return {
        "date": day.isoformat(),
        "cover": 0.8,
        "sleep": {
            "start": int(start.timestamp()),
            "end": int(end.timestamp()),
            "mins": int((end - start).total_seconds() // 60),
        },
        "thr": 60.0,
        "method": "hr-quantile",
        "estimated": True,
    }


class BaselineTests(unittest.TestCase):
    def test_window_keeps_only_the_most_recent_days(self):
        baseline = analytics.robust_baseline(range(1, 41))  # 1..40
        self.assertEqual(baseline["n"], 28)
        self.assertAlmostEqual(baseline["median"], 26.5)  # 13..40
        self.assertAlmostEqual(baseline["mad"], 7.0)
        self.assertAlmostEqual(baseline["spread"], 1.4826 * 7.0)

    def test_window_excludes_an_old_level_shift(self):
        # Twenty old days at 100 are outside the 28-day window and must not
        # drag the baseline of the last twenty days at 70.
        baseline = analytics.robust_baseline([100] * 20 + [70] * 20)
        self.assertEqual(baseline["n"], 28)
        self.assertAlmostEqual(baseline["median"], 70.0)

    def test_needs_three_values(self):
        self.assertIsNone(analytics.robust_baseline([70, 71]))
        self.assertIsNotNone(analytics.robust_baseline([70, 71, 72]))

    def test_zero_mad_falls_back_to_a_two_bpm_spread(self):
        baseline = analytics.robust_baseline([70] * 10)
        self.assertEqual(baseline["mad"], 0)
        self.assertEqual(baseline["spread"], 2.0)
        self.assertEqual(analytics.z_score(72, baseline), 1.0)

    def test_z_is_none_without_a_baseline(self):
        self.assertIsNone(analytics.z_score(70, None))


class RestingNightTests(unittest.TestCase):
    def test_needs_twelve_samples_before_seven(self):
        day = datetime(2026, 1, 5)
        eleven = [(day + timedelta(minutes=5 * i), 70) for i in range(11)]
        self.assertEqual(analytics.resting_nights({"2026-01-05": eleven}), {})

        twelve = eleven + [(day + timedelta(minutes=55), 70)]
        picked = analytics.resting_nights({"2026-01-05": twelve})
        self.assertEqual(picked["2026-01-05"]["samples"], 12)
        self.assertEqual(picked["2026-01-05"]["value"], 70)

    def test_samples_from_seven_onwards_are_ignored(self):
        day = datetime(2026, 1, 5)
        rows = [(day + timedelta(minutes=5 * i), 70) for i in range(12)]
        rows.append((day + timedelta(hours=7), 200))
        picked = analytics.resting_nights({"2026-01-05": rows})
        self.assertEqual(picked["2026-01-05"]["value"], 70)

    def test_a_missing_date_is_not_a_zero_night(self):
        data = nights([70] * 8)
        del data[iso_days(8)[3]]  # one date simply has no usable night
        finding = analytics.resting_hr(data)
        self.assertEqual(finding["value"], 70)
        self.assertEqual(finding["have"], 6)
        self.assertEqual(finding["status"], "building")


class RestingHrTests(unittest.TestCase):
    def test_building_before_seven_baseline_nights(self):
        finding = analytics.resting_hr(nights([70] * 3))
        self.assertEqual(finding["status"], "building")
        self.assertEqual(finding["have"], 2)
        self.assertEqual(finding["need"], 7)
        self.assertEqual(finding["value"], 70)
        self.assertEqual(finding["direction"], "unknown")
        self.assertIsNone(finding["magnitude"])
        self.assertEqual(finding["days_in_a_row"], 0)

    def test_flat_baseline_is_ok(self):
        finding = analytics.resting_hr(nights([70] * 8))
        self.assertEqual(finding["status"], "ok")
        self.assertEqual(finding["direction"], "steady")
        self.assertEqual(finding["magnitude"], 0.0)
        self.assertEqual(finding["z"], 0.0)
        self.assertEqual(finding["days_in_a_row"], 0)
        self.assertEqual(finding["have"], 7)
        self.assertIsNone(finding["need"])

    def test_sustained_rise_counts_nights_in_a_row(self):
        finding = analytics.resting_hr(nights([70] * 7 + [80] * 3))
        self.assertEqual(finding["status"], "alert")
        self.assertEqual(finding["direction"], "up")
        self.assertEqual(finding["magnitude"], 10.0)
        self.assertEqual(finding["days_in_a_row"], 3)
        self.assertEqual(finding["window"], "9 nights")

    def test_sustained_fall_is_watch_not_alert(self):
        finding = analytics.resting_hr(nights([70] * 7 + [60] * 2))
        self.assertEqual(finding["status"], "watch")
        self.assertEqual(finding["direction"], "down")
        self.assertEqual(finding["magnitude"], -10.0)
        self.assertEqual(finding["days_in_a_row"], 2)

    def test_one_odd_night_is_not_a_streak(self):
        finding = analytics.resting_hr(nights([70] * 9 + [82]))
        self.assertEqual(finding["days_in_a_row"], 1)


class CusumTests(unittest.TestCase):
    def test_steady_series_never_alarms(self):
        result = analytics.cusum([0.0] * 20)
        self.assertFalse(result["up"]["alarm"])
        self.assertEqual(result["up"]["peak"], 0.0)

    def test_rise_alarms_and_reports_the_peak_window(self):
        result = analytics.cusum([0.0] * 10 + [2.0] * 3)
        up = result["up"]
        self.assertTrue(up["alarm"])
        self.assertEqual(up["stat"], 4.5)
        self.assertEqual(up["peak"], 4.5)
        self.assertEqual(up["start"], 10)
        self.assertEqual(up["peak_at"], 12)
        self.assertFalse(result["down"]["alarm"])

    def test_fall_alarms_the_lower_arm(self):
        result = analytics.cusum([0.0] * 10 + [-2.0] * 3)
        self.assertTrue(result["down"]["alarm"])
        self.assertFalse(result["up"]["alarm"])

    def test_a_dip_does_not_erase_accumulated_evidence(self):
        result = analytics.cusum([2.0] * 3 + [-1.0])
        self.assertEqual(result["up"]["peak"], 4.5)
        self.assertEqual(result["up"]["stat"], 3.0)
        self.assertTrue(result["up"]["alarm"])


class IllnessTests(unittest.TestCase):
    def test_gate_is_fourteen_scored_days(self):
        finding = analytics.illness([0.0] * 13)
        self.assertEqual(finding["status"], "building")
        self.assertEqual(finding["have"], 13)
        self.assertEqual(finding["need"], 14)

    def test_two_high_days_alert(self):
        finding = analytics.illness([0.0] * 12 + [2.6, 2.7])
        self.assertEqual(finding["status"], "alert")
        self.assertEqual(finding["direction"], "up")
        self.assertEqual(finding["value"], 2.7)
        self.assertEqual(finding["days_in_a_row"], 2)

    def test_sustained_mild_drift_is_a_watch(self):
        finding = analytics.illness([0.0] * 8 + [1.5] * 6)
        self.assertEqual(finding["status"], "watch")
        self.assertEqual(finding["days_in_a_row"], 6)
        self.assertTrue(finding["cusum"]["up"]["alarm"])

    def test_quiet_fortnight_is_ok(self):
        finding = analytics.illness([0.1, -0.2] * 7)
        self.assertEqual(finding["status"], "ok")
        self.assertEqual(finding["direction"], "steady")
        self.assertEqual(finding["days_in_a_row"], 0)


class SleepRegularityTests(unittest.TestCase):
    def test_gate_is_seven_nights(self):
        regular = [sleep_night(i, (23, 0), (7, 0)) for i in range(6)]
        finding = analytics.sleep_regularity(regular)
        self.assertEqual(finding["status"], "building")
        self.assertEqual(finding["have"], 6)
        self.assertEqual(finding["need"], 7)

    def test_a_fixed_window_is_regular(self):
        regular = [sleep_night(i, (23, 0), (7, 0)) for i in range(7)]
        finding = analytics.sleep_regularity(regular)
        self.assertEqual(finding["status"], "ok")
        self.assertEqual(finding["magnitude"], 0)
        self.assertEqual(finding["onset_dev"], 0)
        self.assertEqual(finding["wake_dev"], 0)

    def test_a_swinging_onset_is_irregular(self):
        onsets = [(21, 0), (22, 0), (23, 0), (0, 0), (1, 0), (2, 0), (3, 0)]
        irregular = [sleep_night(i, onset, (10, 0))
                     for i, onset in enumerate(onsets)]
        finding = analytics.sleep_regularity(irregular)
        self.assertEqual(finding["status"], "watch")
        self.assertEqual(finding["magnitude"], 120)
        self.assertGreater(finding["magnitude"], 60)

    def test_after_midnight_onsets_do_not_wrap_to_a_full_day(self):
        onsets = [(23, 30), (23, 50), (0, 10), (23, 40), (0, 20), (23, 45), (0, 15)]
        shifted = [sleep_night(i, onset, (7, 0)) for i, onset in enumerate(onsets)]
        finding = analytics.sleep_regularity(shifted)
        self.assertLessEqual(finding["magnitude"], 60)
        self.assertLessEqual(finding["onset_dev"], 60)


class StepTests(unittest.TestCase):
    def test_gate_is_three_completed_days(self):
        finding = analytics.steps([9000, 8000], 7000, 10000, "test range")
        self.assertEqual(finding["status"], "building")
        self.assertEqual(finding["value"], 8000)
        self.assertEqual(finding["have"], 2)
        self.assertEqual(finding["need"], 3)
        self.assertIsNone(finding["median"])

    def test_median_above_the_reference_is_ok(self):
        finding = analytics.steps([9000, 9500, 10000], 7000, 10000, "test range")
        self.assertEqual(finding["status"], "ok")
        self.assertEqual(finding["value"], 9500)
        self.assertEqual(finding["direction"], "steady")
        self.assertEqual(finding["magnitude"], 2500)
        self.assertEqual(finding["days_in_a_row"], 0)

    def test_trailing_shortfall_is_counted(self):
        finding = analytics.steps([9000, 6000, 5500, 5000], 7000, 10000, "test range")
        self.assertEqual(finding["status"], "watch")
        self.assertEqual(finding["direction"], "down")
        self.assertEqual(finding["value"], 5750)
        self.assertEqual(finding["magnitude"], -1250)
        self.assertEqual(finding["days_in_a_row"], 3)


class CircadianTests(unittest.TestCase):
    def _day(self, offset):
        day = datetime(START.year, START.month, START.day) + timedelta(days=offset)
        rows = [(day.replace(hour=9) + timedelta(minutes=30 * i), 80) for i in range(24)]
        night = [(day + timedelta(minutes=5 * i), 70) for i in range(84)]  # 00:00-06:55
        return rows, night

    def test_gate_is_two_full_days(self):
        rows, night = self._day(0)
        finding = analytics.circadian({(START).isoformat(): rows}, {START.isoformat(): night})
        self.assertEqual(finding["status"], "building")
        self.assertEqual(finding["have"], 1)

    def test_amplitude_is_the_median_day_night_difference(self):
        day_rows, night_rows = {}, {}
        for offset in (0, 1):
            rows, night = self._day(offset)
            key = (START + timedelta(days=offset)).isoformat()
            day_rows[key] = rows
            night_rows[key] = night
        finding = analytics.circadian(day_rows, night_rows)
        self.assertEqual(finding["status"], "info")
        self.assertEqual(finding["value"], 10)
        self.assertEqual(finding["window"], "2 days")


class SleepWindowTests(unittest.TestCase):
    def test_a_clear_night_is_found_as_one_window(self):
        grid_start = datetime(2026, 1, 1, 20, 0)
        hr = {}
        for slot in range(192):  # 20:00 -> 12:00
            moment = grid_start + timedelta(minutes=5 * slot)
            asleep = datetime(2026, 1, 1, 23, 0) <= moment < datetime(2026, 1, 2, 7, 0)
            hr[int(moment.timestamp())] = 60 if asleep else 80

        found = sleep_mod.nightly_windows(hr)
        self.assertEqual(len(found), 1)
        night = found[0]
        self.assertEqual(night["date"], "2026-01-01")
        self.assertTrue(night["estimated"])
        self.assertIsNotNone(night["sleep"])
        self.assertEqual(night["sleep"]["mins"], 480)
        self.assertEqual(
            datetime.fromtimestamp(night["sleep"]["start"]),
            datetime(2026, 1, 1, 23, 0),
        )
        self.assertEqual(
            datetime.fromtimestamp(night["sleep"]["end"]),
            datetime(2026, 1, 2, 7, 0),
        )


class ContractTests(unittest.TestCase):
    REQUIRED = {
        "metric", "direction", "magnitude", "window",
        "days_in_a_row", "confidence", "evidence",
    }

    def _payload(self):
        hr = []
        for offset in range(16):
            day = datetime(2026, 1, 1) + timedelta(days=offset)
            for minute in range(0, 24 * 60, 5):
                moment = day + timedelta(minutes=minute)
                hr.append([int(moment.timestamp()), 68 if moment.hour < 7 else 82])
        return {
            "hr": hr,
            "days": [{"date": d, "steps": s, "source": "test", "quality": "ok"}
                     for d, s in zip(iso_days(5), [8200, 9000, 7400, 6100, 8800])],
            "coach_nights": [sleep_night(i, (23, 0), (7, 0)) for i in range(8)],
            "device": {"steps_today": 3500, "source": "test", "quality": "ok"},
        }

    def test_every_finding_carries_the_narrator_contract(self):
        coach = health.build(self._payload())
        self.assertEqual(
            [f["metric"] for f in coach["findings"]],
            ["resting_hr", "illness", "sleep_regular", "steps", "circadian"],
        )
        for finding in coach["findings"]:
            self.assertTrue(self.REQUIRED.issubset(finding))
            self.assertIn(finding["direction"], analytics.DIRECTIONS)
            self.assertIsInstance(finding["days_in_a_row"], int)
            self.assertGreaterEqual(finding["days_in_a_row"], 0)
            self.assertGreaterEqual(finding["confidence"], 0.0)
            self.assertLessEqual(finding["confidence"], 1.0)
            self.assertIsInstance(finding["evidence"], list)
            self.assertTrue(finding["evidence"])
            self.assertTrue(all(isinstance(line, str) and line for line in finding["evidence"]))

    def test_insights_keep_their_ui_shape(self):
        coach = health.build(self._payload())
        self.assertEqual(
            {insight["id"] for insight in coach["insights"]},
            {"resting_hr", "illness", "sleep_regular", "steps", "circadian", "quality"},
        )
        for insight in coach["insights"]:
            for key in ("id", "title", "status", "value", "unit", "detail",
                        "confidence", "evidence", "have", "need", "need_unit",
                        "action", "note"):
                self.assertIn(key, insight)
            self.assertIn(insight["status"],
                          {"alert", "watch", "building", "insufficient", "ok", "info"})

    def test_identical_input_gives_identical_output(self):
        payload = self._payload()
        first = json.dumps(health.build(payload), sort_keys=True)
        second = json.dumps(health.build(payload), sort_keys=True)
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main(verbosity=2)
