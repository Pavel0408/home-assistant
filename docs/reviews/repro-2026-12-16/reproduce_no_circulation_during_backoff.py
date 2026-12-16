"""Virtual reproduction: failed desired pump + physical OFF of the other pump.

No Home Assistant imports, networking, equipment or repository modifications.
Only genuine observations are fed to the pure controller. A read of OFF is
distinct from proof that the pump can be turned ON.
"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import json
import sys

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[3]
spec = spec_from_file_location(
    'review_pump_only_backoff', ROOT / 'custom_components/two_zone_heating/pump_only.py'
)
module = module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

control = module.PumpOnlyController()
events = []


def tick(when, note):
    command = control.plan(when, 21.5, armed=True, lower_target=20.5)
    events.append({
        'time': when,
        'note': note,
        'command': None if command is None else {'floor': command.floor, 'on': command.on},
        'outlets': {floor: observation.on for floor, observation in control.outlets.items()},
        'pending': {floor: {'on': item[0].on, 'deadline': item[1]} for floor, item in control.pending.items()},
        'retry_after': control.retry_after.copy(),
        'reason': control.reason,
    })
    return command


control.bridge_changed(True)
control.temperature(1, 20.0, 100)
control.temperature(2, 22.0, 100)
control.outlet(1, False, 100)
control.outlet(2, True, 100)
first = tick(100, 'Floor 1 requires heat; floor 2 maintains circulation.')
assert first == module.Command(1, True)
control.dispatched(first, 100)
assert tick(115, 'ON for floor 1 has received no matching report and times out.') is None
assert control.retry_after[1] == 145

# The relay can be read but has not switched ON. This does not cancel backoff.
control.outlet(1, False, 116)
assert tick(120, 'A current physical read confirms floor 1 is still OFF.') is None

# A manual change or unexpected late OFF of the only circulating pump is known.
control.outlet(2, False, 121)
for when in (121, 125, 130, 135, 140):
    assert tick(when, 'Both pumps confirmed OFF; floor 2 has no retry or pending operation.') is None

next_command = tick(145, 'Backoff expires, but the still-failing requested pump gets the next ON.')
assert next_command == module.Command(1, True)
control.dispatched(next_command, 145)
assert tick(150, 'Still no matching ON report.') is None
assert tick(155, 'Still no matching ON report.') is None
assert tick(160, 'Only after the second timeout does the controller request the fallback pump.') == module.Command(2, True)
print(json.dumps(events, ensure_ascii=False, indent=2))
