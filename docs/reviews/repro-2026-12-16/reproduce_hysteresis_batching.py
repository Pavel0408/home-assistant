"""Read-only reproduction against the exact repository snapshot.

Uses virtual monotonic seconds, no Home Assistant, network or equipment.
Each pair of sensor reports is five seconds apart. A planning tick is delayed
or skipped (the production runtime has a periodic tick and an async lock).
"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import json
import sys

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[3]
spec = spec_from_file_location(
    'review_pump_only', ROOT / 'custom_components/two_zone_heating/pump_only.py'
)
module = module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


def plan(control, when):
    command = control.plan(when, 21.5, armed=True, lower_target=20.5)
    return None if command is None else {'floor': command.floor, 'on': command.on}


def setup(second):
    control = module.PumpOnlyController()
    control.bridge_changed(True)
    control.temperature(1, 20.0, 100)
    control.temperature(2, second, 100)
    control.outlet(1, True, 100)
    control.outlet(2, True, 100)
    plan(control, 100)
    # Keep both outlet observations current while the selection matures.
    control.outlet(1, True, 150)
    control.outlet(2, True, 150)
    plan(control, 150)
    return control


def outcome(control, when=160):
    command = plan(control, when)
    return {
        'command': command,
        'heat_requests': sorted(control.heat_requests),
        'candidate': control.candidate,
        'candidate_since': control.candidate_since,
        'reason': control.reason,
    }


def case(initial, samples, tick_on_first_report):
    control = setup(initial)
    for index, (when, value) in enumerate(samples):
        control.temperature(2, value, when)
        if index == 0 and tick_on_first_report:
            plan(control, when)
    return outcome(control)


cases = [
    ('lower_threshold_then_band', 20.7, [(154, 20.5), (159, 20.7)]),
    ('upper_threshold_then_band', 20.5, [(154, 21.5), (159, 21.3)]),
    ('unstable_choice_then_same_choice', 20.7, [(154, 20.5), (159, 21.5)]),
]

results = {}
for name, initial, samples in cases:
    results[name] = {
        'initial_floor_2_temperature': initial,
        'reports': samples,
        'actual_periodic_planning': case(initial, samples, False),
        'same_inputs_with_first_report_consumed': case(initial, samples, True),
    }

assert results['lower_threshold_then_band']['actual_periodic_planning']['command'] == {'floor': 2, 'on': False}
assert results['lower_threshold_then_band']['same_inputs_with_first_report_consumed']['heat_requests'] == [1, 2]
assert results['upper_threshold_then_band']['actual_periodic_planning']['heat_requests'] == [1, 2]
assert results['upper_threshold_then_band']['same_inputs_with_first_report_consumed']['heat_requests'] == [1]
assert results['unstable_choice_then_same_choice']['actual_periodic_planning']['command'] == {'floor': 2, 'on': False}
assert results['unstable_choice_then_same_choice']['same_inputs_with_first_report_consumed']['candidate_since'] == 160

print(json.dumps(results, ensure_ascii=False, indent=2))
