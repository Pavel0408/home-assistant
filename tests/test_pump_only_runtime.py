"""Exercise the MQTT callbacks with buffered messages and virtual time."""

import asyncio
from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo


def load_runtime():
    source = Path(__file__).parents[1] / "custom_components/two_zone_heating"
    package = ModuleType("test_pump_adapter")
    package.__path__ = [str(source)]
    dependencies = {
        "homeassistant.components": SimpleNamespace(mqtt=SimpleNamespace()),
        "homeassistant.components.mqtt.models": SimpleNamespace(ReceiveMessage=object),
        "homeassistant.const": SimpleNamespace(EVENT_HOMEASSISTANT_STOP="stop"),
        "homeassistant.core": SimpleNamespace(Event=object, HomeAssistant=object, callback=lambda fn: fn),
        "homeassistant.exceptions": SimpleNamespace(HomeAssistantError=RuntimeError),
        "homeassistant.helpers.event": SimpleNamespace(async_track_time_interval=Mock()),
        package.__name__: package,
    }
    spec = spec_from_file_location(f"{package.__name__}.runtime", source / "runtime.py")
    assert spec and spec.loader
    with patch.dict(sys.modules, dependencies):
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


adapter = load_runtime()


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.settings = {
            "base_topic": "fixture",
            "temperature_devices": ("sensor_1", "sensor_2"),
            "outlet_devices": ("socket_1", "socket_2"),
            "timezone": ZoneInfo("Europe/Moscow").key,
            "day_target": 21.5,
            "day_lower_target": 20.5,
            "night_target": 22.0,
            "night_lower_target": 21.0,
            "commissioned": True,
            "arm_on_start": True,
        }
        self.runtime = adapter.PumpRuntime(SimpleNamespace(states=Mock()), self.settings)
        self.runtime.mqtt_online = True
        self.runtime.bridge_online = True
        self.runtime.wire_contract = True
        self.runtime.control.bridge_changed(True)
        self.control = self.runtime.control

    @staticmethod
    def message(data, timestamp, *, retain=False):
        return SimpleNamespace(payload=json.dumps(data), timestamp=timestamp, retain=retain)

    def plan(self, now):
        return self.control.plan(now, 21.5, lower_target=20.5, armed=True)

    def prepare_single_circuit(self):
        self.control.temperature(1, 20, 100)
        self.control.temperature(2, 22, 100)
        for floor in (1, 2):
            self.control.outlet(floor, True, 100)
        self.assertIsNone(self.plan(100))
        for floor in (1, 2):
            self.control.outlet(floor, True, 150)
        self.assertEqual(self.plan(162), adapter.Command(2, False))

    def test_ordinary_off_without_a_query_revokes_readiness(self):
        self.prepare_single_circuit()
        report = self.runtime._outlet_callback(1)
        report(self.message({"state": "OFF"}, 163))
        self.assertNotIn(1, self.control.outlets)
        self.assertEqual(self.plan(165), adapter.Command(1, True))

    def test_ordinary_off_invalidates_an_older_read_but_allows_a_new_read(self):
        self.prepare_single_circuit()
        report = self.runtime._outlet_callback(1)
        self.runtime.outlet_queries[1] = ("old", 160)
        report(self.message({"state": "OFF"}, 163))
        report(self.message({"old": {"onOff": 1}}, 164))
        self.assertNotIn(1, self.control.outlets)
        self.assertEqual(self.plan(165), adapter.Command(1, True))
        self.runtime.outlet_queries[1] = ("new", 166)
        report(self.message({"new": {"onOff": 1}, "state": "OFF"}, 167))
        self.assertEqual(self.control.outlets[1].on_since, 167)
        self.assertIsNone(self.plan(168))

    def test_retained_off_and_older_report_leave_fresh_verification_intact(self):
        self.prepare_single_circuit()
        report = self.runtime._outlet_callback(1)
        report(self.message({"state": "OFF"}, 163, retain=True))
        report(self.message({"state": "OFF"}, 149))
        self.assertEqual(self.plan(164), adapter.Command(2, False))

    def test_reconnect_requests_metadata_again_without_reusing_old_observations(self):
        self.prepare_single_circuit()
        subscribe = AsyncMock(side_effect=lambda *_: Mock())
        publish = AsyncMock()
        previous_unsubscribe = Mock()
        self.runtime.unsubscribe_bridge_info = previous_unsubscribe
        self.runtime._bridge_message(self.message({"state": "offline"}, 200))
        self.assertFalse(self.runtime.wire_contract)
        self.runtime._bridge_message(self.message({"state": "online"}, 201))
        with (
            patch.object(adapter, "mqtt", SimpleNamespace(async_subscribe=subscribe, async_publish=publish)),
            patch.object(adapter, "monotonic", side_effect=[205, 210, 235]),
        ):
            async def tick_three_times():
                for _ in range(3):
                    await self.runtime._tick(datetime.now())

            asyncio.run(tick_three_times())
        self.assertEqual(subscribe.await_count, 2)
        self.assertEqual(subscribe.await_args.args[1], "fixture/bridge/info")
        previous_unsubscribe.assert_called_once()
        publish.assert_not_awaited()
        self.assertEqual(self.control.reason, "waiting_for_bridge_contract")
        self.assertFalse(self.control.outlets)
        self.assertFalse(self.control.temperatures)

    def test_sensor_callbacks_use_receive_time_on_each_side_of_schedule_boundary(self):
        now = datetime(2026, 12, 16, 23, 0, 1, tzinfo=self.runtime.clock_zone)
        self.control.temperature(1, 19.8, 100, target=21.5, lower_target=20.5)
        report = self.runtime._temperature_callback(2)
        with patch.object(adapter, "monotonic", return_value=104), patch.object(adapter, "datetime") as wall:
            wall.now.return_value = now
            report(self.message({"temperature": 20.8}, 102))
            self.assertEqual(self.control.heat_requests, {1})
            report(self.message({"temperature": 21.3}, 104))
            self.assertEqual(self.control.heat_requests, {1, 2})
