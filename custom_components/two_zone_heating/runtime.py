"""Home Assistant transport for the temporary, pump-only commissioning mode."""

import asyncio
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
import json
from time import monotonic
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from homeassistant.components import mqtt
from homeassistant.components.mqtt.models import ReceiveMessage
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval

from .provenance import OUTLET_READ_PREFIX, current_field_contract
from .pump_only import FLOORS, Command, PumpOnlyController


class PumpRuntime:
    """Single MQTT writer. Boiler topics are outside this adapter's interface."""

    def __init__(self, hass: HomeAssistant, config: Mapping[str, Any]) -> None:
        self.hass = hass
        self.config = config
        self.base = config["base_topic"]
        self.sensors = tuple(config["temperature_devices"])
        self.outlets = tuple(config["outlet_devices"])
        self.clock_zone = ZoneInfo(config["timezone"])
        self.control = PumpOnlyController()
        self.mqtt_online = False
        self.bridge_online = False
        self.wire_contract = False
        self.armed = config["commissioned"] and config["arm_on_start"]
        self.poll_after = 0.0
        self.poll_floor = FLOORS[0]
        self.confirm_floor: int | None = None
        self.outlet_queries: dict[int, tuple[str, float]] = {}
        self.lock = asyncio.Lock()
        self.unsubscribers: list[Callable[[], None]] = []

    async def start(self) -> None:
        self.mqtt_online = mqtt.is_connected(self.hass)
        self.unsubscribers.append(mqtt.async_subscribe_connection_status(self.hass, self._mqtt_changed))
        self.unsubscribers.append(await mqtt.async_subscribe(self.hass, f"{self.base}/bridge/state", self._bridge_message))
        self.unsubscribers.append(await mqtt.async_subscribe(self.hass, f"{self.base}/bridge/info", self._bridge_info))
        for floor, (sensor, outlet) in enumerate(zip(self.sensors, self.outlets, strict=True), 1):
            self.unsubscribers.append(await mqtt.async_subscribe(self.hass, f"{self.base}/{sensor}", self._temperature_callback(floor)))
            self.unsubscribers.append(await mqtt.async_subscribe(self.hass, f"{self.base}/{outlet}", self._outlet_callback(floor)))
        self.unsubscribers.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=5)))
        self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._stop)
        self._diagnostics()

    def arm(self) -> None:
        if not self.config["commissioned"]:
            raise HomeAssistantError("Complete pump commissioning before arming output control")
        if not (self.mqtt_online and self.bridge_online and self.wire_contract):
            raise HomeAssistantError("Current Zigbee2MQTT configuration and connectivity are not verified")
        self.control.bridge_changed(True, new_session=True)
        self.outlet_queries.clear()
        self.confirm_floor = None
        self.poll_after = 0
        self.armed = True
        self._diagnostics()

    def disarm(self) -> None:
        self.armed = False
        self.control.candidate = None
        self._diagnostics()

    @callback
    def _stop(self, _: Event) -> None:
        self.disarm()
        for unsubscribe in self.unsubscribers:
            unsubscribe()

    @callback
    def _mqtt_changed(self, connected: bool) -> None:
        self.mqtt_online = connected
        if not connected:
            self.bridge_online = False
            self.wire_contract = False
            self.control.bridge_changed(False, new_session=True)
        self._synchronise_bridge()

    @staticmethod
    def _json(message: ReceiveMessage) -> Mapping[str, Any]:
        try:
            value = json.loads(message.payload)
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, Mapping) else {}

    def _synchronise_bridge(self) -> None:
        online = self.mqtt_online and self.bridge_online and self.wire_contract
        if not online or not self.control.bridge_online:
            self.outlet_queries.clear()
            self.confirm_floor = None
        self.control.bridge_changed(online)
        self._diagnostics()

    @callback
    def _bridge_message(self, message: ReceiveMessage) -> None:
        online = self._json(message).get("state") == "online"
        if self.bridge_online and not online:
            self.wire_contract = False
        self.bridge_online = online
        self._synchronise_bridge()

    @callback
    def _bridge_info(self, message: ReceiveMessage) -> None:
        self.wire_contract = current_field_contract(self._json(message), self.sensors, self.outlets)
        self._synchronise_bridge()

    def _temperature_callback(self, floor: int) -> Callable[[ReceiveMessage], None]:
        @callback
        def process(message: ReceiveMessage) -> None:
            if message.retain:
                return
            data = self._json(message)
            if "temperature" in data:
                value = data["temperature"]
                self.control.temperature(floor, value if type(value) in (float, int) else None, message.timestamp)
        return process

    def _outlet_callback(self, floor: int) -> Callable[[ReceiveMessage], None]:
        @callback
        def process(message: ReceiveMessage) -> None:
            query = self.outlet_queries.get(floor)
            if message.retain or query is None:
                return
            key, issued_at = query
            if not 0 <= message.timestamp - issued_at <= self.control.timing.command_timeout:
                return
            result = self._json(message).get(key)
            if not isinstance(result, Mapping):
                return
            value = result.get("onOff")
            if type(value) is int and value in (0, 1):
                del self.outlet_queries[floor]
                self.control.outlet(floor, value == 1, message.timestamp)
        return process

    async def _read_outlet(self, floor: int) -> None:
        key = OUTLET_READ_PREFIX + uuid4().hex
        topic = f"{self.base}/{self.outlets[floor - 1]}/set"
        payload = json.dumps({"read": {"cluster": "genOnOff", "attributes": ["onOff"], "state_property": key}})
        self.outlet_queries[floor] = (key, monotonic())
        await mqtt.async_publish(self.hass, topic, payload, retain=False)

    async def _publish_command(self, command: Command, now: float) -> None:
        topic = f"{self.base}/{self.outlets[command.floor - 1]}/set"
        payload = json.dumps({"state": "ON" if command.on else "OFF"})
        self.control.dispatched(command, now)
        self.outlet_queries.pop(command.floor, None)
        await mqtt.async_publish(self.hass, topic, payload, retain=False)
        self.confirm_floor = command.floor

    async def _tick(self, _: datetime) -> None:
        if self.lock.locked():
            return
        async with self.lock:
            now = monotonic()
            hour = datetime.now(self.clock_zone).hour
            period = "day" if 7 <= hour < 23 else "night"
            command = self.control.plan(
                now,
                self.config[f"{period}_target"],
                armed=self.armed,
                lower_target=self.config.get(f"{period}_lower_target"),
            )
            if self.control.bridge_online:
                if self.confirm_floor is not None:
                    floor, self.confirm_floor = self.confirm_floor, None
                    await self._read_outlet(floor)
                elif command is not None:
                    await self._publish_command(command, now)
                elif now >= self.poll_after:
                    floor = self.poll_floor
                    self.poll_floor = 3 - floor
                    self.poll_after = now + 15
                    await self._read_outlet(floor)
            self._diagnostics()

    @callback
    def _diagnostics(self) -> None:
        self.hass.states.async_set(
            "sensor.pump_only_runtime",
            self.control.reason,
            {
                "friendly_name": "Насосы — временное управление",
                "armed": self.armed,
                "commissioned": self.config["commissioned"],
                "mqtt_online": self.mqtt_online,
                "bridge_online": self.bridge_online,
                "wire_contract_verified": self.wire_contract,
            },
        )
