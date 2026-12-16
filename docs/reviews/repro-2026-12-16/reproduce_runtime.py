"""Offline audit reproductions for snapshot 2754819db6dd827a6ee3015af9f683ed85d676af.

Loads the unchanged PumpRuntime and policy. Home Assistant and MQTT are in-memory
stubs; no network access, actual Home Assistant installation, device or secret is
used. PYTHONDONTWRITEBYTECODE is also set internally to keep the snapshot intact.
Run with: python3 -B docs/reviews/repro-2026-12-16/reproduce_runtime.py
"""

import asyncio
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

sys.dont_write_bytecode = True

SNAPSHOT = Path(__file__).resolve().parents[3]
COMPONENT = SNAPSHOT / 'custom_components/two_zone_heating'


def module(name):
    result = ModuleType(name)
    sys.modules[name] = result
    return result


module('homeassistant')
module('homeassistant.components')
mqtt = module('homeassistant.components.mqtt')
models = module('homeassistant.components.mqtt.models')
models.ReceiveMessage = SimpleNamespace
const = module('homeassistant.const')
const.EVENT_HOMEASSISTANT_STOP = 'homeassistant_stop'
core = module('homeassistant.core')
core.Event = object
core.HomeAssistant = object
core.callback = lambda function: function
exceptions = module('homeassistant.exceptions')
exceptions.HomeAssistantError = type('HomeAssistantError', (Exception,), {})
module('homeassistant.helpers')
event = module('homeassistant.helpers.event')
event.async_track_time_interval = lambda *args: lambda: None


async def capture_publish(hass, topic, payload, **options):
    hass.published.append({'topic': topic, 'payload': json.loads(payload), **options})


mqtt.async_publish = capture_publish

package = module('review_pump')
package.__path__ = [str(COMPONENT)]
for name in ('provenance', 'pump_only', 'runtime'):
    spec = importlib.util.spec_from_file_location('review_pump.' + name, COMPONENT / (name + '.py'))
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = loaded
    spec.loader.exec_module(loaded)

runtime = sys.modules['review_pump.runtime']
provenance = sys.modules['review_pump.provenance']


class Clock:
    now = 100.0


clock = Clock()
runtime.monotonic = lambda: clock.now


class Daytime:
    @staticmethod
    def now(zone):
        return datetime(2026, 12, 16, 12, 0, tzinfo=zone)


runtime.datetime = Daytime


class StateCapture:
    def __init__(self):
        self.values = {}

    def async_set(self, entity, state, attributes):
        self.values[entity] = {'state': state, 'attributes': dict(attributes)}


class FakeHass:
    def __init__(self):
        self.states = StateCapture()
        self.published = []


CONFIG = {
    'base_topic': 'zigbee2mqtt',
    'temperature_devices': ['sensor_1', 'sensor_2'],
    'outlet_devices': ['socket_1', 'socket_2'],
    'timezone': 'Europe/Moscow',
    'commissioned': True,
    'arm_on_start': False,
    'day_lower_target': 20.5,
    'day_target': 21.5,
    'night_lower_target': 21.0,
    'night_target': 22.0,
}
OUTLET_OPTIONS = {
    'optimistic': True,
    'filtered_optimistic': ['state'],
    'filtered_cache': [provenance.OUTLET_READ_CACHE_FILTER],
}
BRIDGE_INFO = {'config': {
    'advanced': {'cache_state_send_on_startup': False, 'output': 'json'},
    'devices': {
        'test_sensor_1': {'friendly_name': 'sensor_1', 'filtered_cache': ['temperature']},
        'test_sensor_2': {'friendly_name': 'sensor_2', 'filtered_cache': ['temperature']},
        'test_socket_1': {'friendly_name': 'socket_1', **OUTLET_OPTIONS},
        'test_socket_2': {'friendly_name': 'socket_2', **OUTLET_OPTIONS},
    },
}}


def message(payload, *, retain=False, timestamp=None):
    return SimpleNamespace(
        payload=json.dumps(payload), retain=retain,
        timestamp=clock.now if timestamp is None else timestamp,
    )


def connected_runtime():
    clock.now = 100.0
    instance = runtime.PumpRuntime(FakeHass(), dict(CONFIG))
    instance._mqtt_changed(True)
    instance._bridge_info(message(BRIDGE_INFO, retain=True))
    instance._bridge_message(message({'state': 'online'}, retain=True))
    instance.arm()
    assert instance.control.bridge_online and instance.armed
    return instance


async def readback(instance, floor, on, timestamp):
    clock.now = timestamp
    await instance._read_outlet(floor)
    key, issued = instance.outlet_queries[floor]
    instance._outlet_callback(floor)(message({key: {'onOff': int(on)}}, timestamp=issued + 0.1))
    assert floor not in instance.outlet_queries
    assert instance.control.outlets[floor].on is on


async def ignored_physical_off():
    instance = connected_runtime()
    instance._temperature_callback(1)(message({'temperature': 20.0}))
    instance._temperature_callback(2)(message({'temperature': 22.0}))
    await readback(instance, 1, True, 100.0)
    await readback(instance, 2, True, 100.2)
    # Explicit readbacks below replace periodic polling in this short fixture.
    instance.poll_after = float('inf')
    clock.now = 101.0
    await instance._tick(None)
    assert instance.control.candidate == 1
    await readback(instance, 1, True, 150.0)
    await readback(instance, 2, True, 150.2)
    instance.hass.published.clear()

    # A physical button/protection OFF arrives as the ordinary Z2M state report.
    clock.now = 161.0
    physical = {1: False, 2: True}
    instance._outlet_callback(1)(message({'state': 'OFF', 'power': 0}))
    remembered = instance.control.outlets[1].on
    clock.now = 162.0
    await instance._tick(None)
    sent = instance.hass.published
    assert remembered is True
    assert sent == [{'topic': 'zigbee2mqtt/socket_2/set', 'payload': {'state': 'OFF'}, 'retain': False}]
    physical[2] = False  # Apply the captured command only to this in-memory model.
    return {
        'scenario': 'ordinary_physical_OFF_is_ignored_before_reducing_to_one_pump',
        'physical_OFF_report_timestamp': 161.0,
        'controller_still_remembers_pump_1_ON': remembered,
        'emitted_at_162': sent,
        'physical_model_after_emitted_OFF': physical,
    }


async def bridge_only_reconnect():
    instance = connected_runtime()
    instance.hass.published.clear()
    clock.now = 110.0
    instance._bridge_message(message({'state': 'offline'}))
    clock.now = 120.0
    instance._bridge_message(message({'state': 'online'}))
    # HA stayed connected/subscribed. Z2M got its retained bridge/info at its
    # own resubscription, cancelling its republish timer (upstream mqtt.ts).
    # Therefore this subscriber receives no new bridge/info publication.
    clock.now = 3720.0
    await instance._tick(None)
    arm_error = None
    try:
        instance.arm()
    except exceptions.HomeAssistantError as error:
        arm_error = str(error)
    stalled = {
        'mqtt_online': instance.mqtt_online,
        'bridge_online': instance.bridge_online,
        'wire_contract': instance.wire_contract,
        'controller_bridge_online': instance.control.bridge_online,
        'armed': instance.armed,
        'reason': instance.control.reason,
        'published': list(instance.hass.published),
        'arm_service_error': arm_error,
    }
    assert stalled['mqtt_online'] and stalled['bridge_online']
    assert not stalled['wire_contract'] and not stalled['controller_bridge_online']
    assert stalled['reason'] == 'waiting_for_bridge' and not stalled['published']
    assert arm_error

    # A separate event that actually republishes bridge/info resolves the stall.
    instance._bridge_info(message(BRIDGE_INFO))
    clock.now = 3725.0
    await instance._tick(None)
    assert instance.control.bridge_online
    assert instance.hass.published[0]['payload'] == {'state': 'ON'}
    return {
        'scenario': 'Z2M_only_MQTT_reconnect_with_retained_bridge_info_at_broker',
        'one_hour_after_online_without_new_bridge_info': stalled,
        'after_separate_bridge_info_publication': {
            'wire_contract': instance.wire_contract,
            'controller_bridge_online': instance.control.bridge_online,
            'published': instance.hass.published,
        },
    }


async def main():
    for reproduce in (ignored_physical_off, bridge_only_reconnect):
        print(json.dumps(await reproduce(), indent=2, ensure_ascii=False))


if __name__ == '__main__':
    asyncio.run(main())
