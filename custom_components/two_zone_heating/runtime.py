"""Home Assistant transport for the temporary, pump-only commissioning mode."""

import asyncio
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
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

BRIDGE_INFO_RETRY_SECONDS = 30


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
        self.unsubscribe_bridge_info: Callable[[], None] | None = None
        self.bridge_info_retry_after = 0.0
        self.lock = asyncio.Lock()
        self.unsubscribers: list[Callable[[], None]] = []

    async def start(self) -> None:
        self.mqtt_online = mqtt.is_connected(self.hass)
        self.unsubscribers.append(mqtt.async_subscribe_connection_status(self.hass, self._mqtt_changed))
        self.unsubscribers.append(await mqtt.async_subscribe(self.hass, f"{self.base}/bridge/state", self._bridge_message))
        await self._subscribe_bridge_info()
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
        if self.unsubscribe_bridge_info is not None:
            self.unsubscribe_bridge_info()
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
        if not online:
            self.wire_contract = False
        elif not self.bridge_online:
            self.bridge_info_retry_after = 0.0
        self.bridge_online = online
        self._synchronise_bridge()

    @callback
    def _bridge_info(self, message: ReceiveMessage) -> None:
        if not (self.mqtt_online and self.bridge_online):
            return
        self.wire_contract = current_field_contract(self._json(message), self.sensors, self.outlets)
        self._synchronise_bridge()

    async def _subscribe_bridge_info(self) -> None:
        # A new HA MQTT subscription gets broker-retained metadata even if only
        # Zigbee2MQTT reconnected. Replace the old callback after registering it.
        unsubscribe = await mqtt.async_subscribe(self.hass, f"{self.base}/bridge/info", self._bridge_info)
        if self.unsubscribe_bridge_info is not None:
            self.unsubscribe_bridge_info()
        self.unsubscribe_bridge_info = unsubscribe

    def _thresholds(self, when: datetime) -> tuple[float, float | None]:
        period = "day" if 7 <= when.astimezone(self.clock_zone).hour < 23 else "night"
        return self.config[f"{period}_target"], self.config.get(f"{period}_lower_target")

    def _temperature_callback(self, floor: int) -> Callable[[ReceiveMessage], None]:
        @callback
        def process(message: ReceiveMessage) -> None:
            if message.retain:
                return
            data = self._json(message)
            if "temperature" in data:
                value = data["temperature"]
                delay = max(0, monotonic() - message.timestamp)
                # ReceiveMessage uses a monotonic timestamp; resolve its local
                # schedule from the corresponding wall time, including midnight.
                received_at = datetime.now(timezone.utc) - timedelta(seconds=delay)
                target, lower_target = self._thresholds(received_at)
                self.control.temperature(
                    floor, value if type(value) in (float, int) else None, message.timestamp,
                    target=target, lower_target=lower_target,
                )
        return process

    def _outlet_callback(self, floor: int) -> Callable[[ReceiveMessage], None]:
        @callback
        def process(message: ReceiveMessage) -> None:
            if message.retain or not self.control.bridge_online:
                return
            data = self._json(message)
            query = self.outlet_queries.get(floor)
            if query is not None:
                key, issued_at = query
                result = data.get(key)
                if (
                    isinstance(result, Mapping)
                    and 0 <= message.timestamp - issued_at <= self.control.timing.command_timeout
                ):
                    value = result.get("onOff")
                    if type(value) is int and value in (0, 1):
                        del self.outlet_queries[floor]
                        self.control.outlet(floor, value == 1, message.timestamp)
                        return
            if data.get("state") != "OFF" or not self.control.outlet_off_hint(floor, message.timestamp):
                return
            if query is not None and message.timestamp >= query[1]:
                del self.outlet_queries[floor]
            self.poll_after = 0
            self.poll_floor = floor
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
            target, lower_target = self._thresholds(datetime.now(self.clock_zone))
            command = self.control.plan(
                now, target, armed=self.armed, lower_target=lower_target,
            )
            if self.mqtt_online and self.bridge_online and not self.wire_contract:
                if self.armed:
                    self.control.reason = "waiting_for_bridge_contract"
                if now >= self.bridge_info_retry_after:
                    self.bridge_info_retry_after = now + BRIDGE_INFO_RETRY_SECONDS
                    await self._subscribe_bridge_info()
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
