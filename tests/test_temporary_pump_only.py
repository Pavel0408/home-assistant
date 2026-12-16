"""Test transitions using monotonic virtual time and no Home Assistant runtime."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
import unittest

# The pure policy deliberately has no Home Assistant dependency.
source = Path(__file__).parents[1] / "custom_components/two_zone_heating/pump_only.py"
spec = spec_from_file_location("pump_only", source)
assert spec and spec.loader
pump_only = module_from_spec(spec)
sys.modules[spec.name] = pump_only
spec.loader.exec_module(pump_only)
Command = pump_only.Command
PumpOnlyController = pump_only.PumpOnlyController
Timing = pump_only.Timing


class PumpOnlyTest(unittest.TestCase):
    def setUp(self):
        self.control = PumpOnlyController(Timing(stable_request=20))
        self.control.bridge_changed(True)
        self.control.temperature(1, 20, 100)
        self.control.temperature(2, 22, 100)

    def plan(self, now, *, armed=True, target=21.5, lower_target=None):
        return self.control.plan(now, target, armed=armed, lower_target=lower_target)

    def outlets(self, first, second, now):
        self.control.outlet(1, first, now)
        self.control.outlet(2, second, now)

    def test_disarmed_cannot_send_any_commands(self):
        self.outlets(False, True, 100)
        self.assertIsNone(self.plan(100, armed=False))
        self.assertIsNone(self.plan(121, armed=False))

    def test_both_below_target_start_both_and_keep_both(self):
        self.control.temperature(2, 21.4, 100)
        self.outlets(False, False, 100)
        first = self.plan(100)
        self.assertEqual(first, Command(1, True))
        self.control.dispatched(first, 100)
        self.control.outlet(1, True, 101)
        self.assertEqual(self.plan(102), Command(2, True))
        self.control.outlet(2, True, 103)
        self.assertIsNone(self.plan(124))

    def test_changeover_requires_confirmed_on_priming_and_stability(self):
        self.outlets(False, True, 100)
        self.assertEqual(self.plan(100), Command(1, True))
        self.control.dispatched(Command(1, True), 100)
        self.assertIsNone(self.plan(110))
        self.control.outlet(1, True, 112)
        self.control.outlet(1, True, 119)
        self.assertIsNone(self.plan(121))
        self.assertEqual(self.plan(122), Command(2, False))

    def test_changeover_in_reverse(self):
        self.control.temperature(1, 23, 100)
        self.control.temperature(2, 21, 100)
        self.outlets(True, False, 100)
        self.assertEqual(self.plan(100), Command(2, True))
        self.control.outlet(2, True, 101)
        self.assertEqual(self.plan(120), Command(1, False))

    def test_returning_demand_clears_previous_off_plan(self):
        self.outlets(True, True, 100)
        self.assertIsNone(self.plan(100))
        self.control.temperature(2, 20.5, 116)
        self.assertIsNone(self.plan(121))

    def test_equal_temperatures_keep_only_confirmed_existing_choice(self):
        self.control.temperature(1, 22, 100)
        self.outlets(False, True, 100)
        self.assertIsNone(self.plan(100))
        self.assertIsNone(self.plan(121))
        self.outlets(True, True, 130)
        self.assertIsNone(self.plan(151))
        self.assertIsNone(self.control.candidate)

    def test_temperature_fault_restores_both_available_circuits(self):
        self.outlets(True, False, 100)
        self.control.temperature(2, None, 100)
        self.assertEqual(self.plan(100), Command(2, True))

    def test_feedback_timeout_holds_other_pump_and_backs_off(self):
        self.outlets(False, True, 100)
        self.assertEqual(self.plan(100), Command(1, True))
        self.control.dispatched(Command(1, True), 100)
        self.assertIsNone(self.plan(114))
        self.assertIsNone(self.plan(115))
        self.assertIsNone(self.plan(144))
        self.assertEqual(self.plan(145), Command(1, True))

    def test_available_backup_starts_while_preferred_pump_is_in_backoff(self):
        self.outlets(False, True, 100)
        first = self.plan(100, lower_target=20.5)
        self.assertEqual(first, Command(1, True))
        self.control.dispatched(first, 100)
        self.assertIsNone(self.plan(115, lower_target=20.5))
        self.control.outlet(1, False, 116)
        self.control.outlet(2, False, 121)
        self.assertEqual(self.plan(121, lower_target=20.5), Command(2, True))

    def test_uncertain_off_recovers_circulation_without_backoff(self):
        self.outlets(True, True, 100)
        self.assertIsNone(self.plan(100))
        off = self.plan(121)
        self.assertEqual(off, Command(2, False))
        self.control.dispatched(off, 121)
        self.assertEqual(self.plan(136), Command(2, True))

    def test_returning_demand_counters_in_flight_off(self):
        self.outlets(True, True, 100)
        self.assertIsNone(self.plan(100))
        off = self.plan(121)
        self.assertEqual(off, Command(2, False))
        self.control.dispatched(off, 121)
        self.control.temperature(2, 20.5, 122)
        self.assertEqual(self.plan(122), Command(2, True))

    def test_restart_discards_stale_readiness(self):
        self.outlets(True, True, 100)
        self.assertIsNone(self.plan(100))
        self.control.bridge_changed(True, new_session=True)
        self.assertEqual(self.plan(121), Command(1, True))
        self.assertIsNone(self.control.candidate)

    def test_late_physical_off_revokes_pump_readiness(self):
        self.outlets(True, True, 100)
        self.assertIsNone(self.plan(100))
        self.control.outlet(1, False, 121)
        self.assertEqual(self.plan(122), Command(1, True))

    def test_older_feedback_does_not_replace_current_observations(self):
        self.outlets(False, True, 110)
        self.control.outlet(1, True, 109)
        self.control.temperature(1, 25, 99)
        self.assertEqual(self.plan(110), Command(1, True))

    def test_invalid_target_cannot_shut_down_a_pump(self):
        self.outlets(True, False, 100)
        self.assertEqual(self.plan(100, target=float('nan')), Command(2, True))

    def test_second_pump_waits_for_lower_threshold_after_stopping(self):
        self.control.temperature(2, 21.7, 100)
        self.outlets(True, True, 100)
        self.assertIsNone(self.plan(100, lower_target=20.5))
        self.assertEqual(self.plan(120, lower_target=20.5), Command(2, False))
        self.control.outlet(2, False, 121)
        self.control.temperature(2, 21.3, 122)
        self.assertIsNone(self.plan(122, lower_target=20.5))
        self.assertEqual(self.control.reason, "floor_1_requested")
        self.control.temperature(2, 20.5, 123)
        self.assertEqual(self.plan(123, lower_target=20.5), Command(2, True))

    def test_running_pump_keeps_its_request_until_upper_threshold(self):
        self.outlets(True, True, 100)
        self.control.temperature(2, 20.5, 100)
        self.assertIsNone(self.plan(100, lower_target=20.5))
        self.control.temperature(2, 21.3, 109)
        self.assertIsNone(self.plan(109, lower_target=20.5))
        self.assertEqual(self.control.reason, "both_below_target")
        self.control.temperature(2, 21.5, 111)
        self.assertIsNone(self.plan(111, lower_target=20.5))
        self.assertEqual(self.plan(131, lower_target=20.5), Command(2, False))

    def test_schedule_change_retains_demand_inside_new_band(self):
        self.outlets(True, False, 100)
        self.control.temperature(2, 21.2, 100)
        self.assertIsNone(self.plan(100, lower_target=20.5))
        self.assertIsNone(self.plan(110, target=22.0, lower_target=21.0))
        self.control.temperature(2, 21.0, 115)
        self.assertEqual(self.plan(115, target=22.0, lower_target=21.0), Command(2, True))
        self.control.outlet(2, True, 116)
        self.control.temperature(2, 21.2, 120)
        self.assertIsNone(self.plan(140, target=22.0, lower_target=21.0))
        self.control.temperature(2, 22.0, 141)
        self.assertIsNone(self.plan(141, target=22.0, lower_target=21.0))
        self.outlets(True, True, 155)
        self.assertEqual(self.plan(161, target=22.0, lower_target=21.0), Command(2, False))

    def test_crossing_lower_threshold_survives_an_in_band_report_before_tick(self):
        self.outlets(True, False, 100)
        self.assertIsNone(self.plan(100, lower_target=20.5))
        self.control.temperature(2, 20.5, 110, target=21.5, lower_target=20.5)
        self.control.temperature(2, 20.7, 111, target=21.5, lower_target=20.5)
        self.assertEqual(self.plan(112, lower_target=20.5), Command(2, True))

    def test_opposite_thresholds_reset_the_stable_selection_between_ticks(self):
        self.outlets(True, True, 100)
        self.assertIsNone(self.plan(100, lower_target=20.5))
        self.control.temperature(2, 20.5, 115, target=21.5, lower_target=20.5)
        self.control.temperature(2, 21.5, 116, target=21.5, lower_target=20.5)
        self.control.temperature(2, 21.2, 117, target=21.5, lower_target=20.5)
        self.assertIsNone(self.plan(120, lower_target=20.5))
        self.assertEqual(self.control.heat_requests, {1})
        self.assertEqual(self.plan(136, lower_target=20.5), Command(2, False))

    def test_first_night_report_applies_schedule_to_last_day_sample_first(self):
        self.outlets(True, False, 100)
        self.control.temperature(2, 20.8, 100, target=21.5, lower_target=20.5)
        self.assertIsNone(self.plan(100, lower_target=20.5))
        self.control.temperature(2, 21.3, 110, target=22.0, lower_target=21.0)
        self.assertEqual(self.plan(111, target=22.0, lower_target=21.0), Command(2, True))

    def test_no_demand_keeps_one_running_pump_across_temperature_crossover(self):
        self.outlets(True, False, 100)
        self.control.temperature(1, 21.3, 100)
        self.control.temperature(2, 21.1, 100)
        self.assertIsNone(self.plan(100, lower_target=20.5))
        self.assertIsNone(self.plan(121, lower_target=20.5))
        self.control.temperature(2, 20.5, 125)
        self.assertEqual(self.plan(125, lower_target=20.5), Command(2, True))
        self.control.outlet(2, True, 127)
        self.assertEqual(self.plan(145, lower_target=20.5), Command(1, False))

    def test_outlet_fault_still_requests_both_despite_hysteresis(self):
        self.outlets(True, False, 100)
        self.assertIsNone(self.plan(100, lower_target=20.5))
        self.control.outlet(1, True, 161)
        self.assertEqual(self.plan(161, lower_target=20.5), Command(2, True))
        self.assertEqual(self.control.reason, "outlet_unverified")

    def test_temperature_fault_discards_hysteresis_and_requests_both(self):
        self.outlets(True, False, 100)
        self.control.temperature(2, 20.5, 100)
        self.assertEqual(self.plan(100, lower_target=20.5), Command(2, True))
        self.control.temperature(2, None, 103)
        self.assertEqual(self.plan(104, lower_target=20.5), Command(2, True))
        self.assertEqual(self.control.reason, "temperature_unverified")
        self.control.temperature(2, 21.3, 105)
        self.assertIsNone(self.plan(106, lower_target=20.5))
        self.assertEqual(self.control.reason, "floor_1_requested")


if __name__ == '__main__':
    unittest.main()
