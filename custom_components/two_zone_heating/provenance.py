"""Check the Zigbee2MQTT settings that make a field a useful observation."""

from collections.abc import Mapping, Sequence
from typing import Any


OUTLET_READ_PREFIX = "pump_read_"
OUTLET_READ_CACHE_FILTER = OUTLET_READ_PREFIX + "[0-9a-f]{32}"


def current_field_contract(
    bridge_info: Mapping[str, Any],
    temperature_devices: Sequence[str],
    outlet_devices: Sequence[str],
) -> bool:
    """Keep meter state cached while excluding temperature and tagged reads."""
    configuration = bridge_info.get("config")
    if not isinstance(configuration, Mapping):
        return False
    advanced = configuration.get("advanced")
    devices = configuration.get("devices")
    if not isinstance(advanced, Mapping) or not isinstance(devices, Mapping):
        return False
    if advanced.get("cache_state_send_on_startup") is not False:
        return False
    # Attribute output creates a distinct topic for each tagged read.
    if advanced.get("output", "json") != "json":
        return False
    settings = {
        options.get("friendly_name"): options
        for options in devices.values()
        if isinstance(options, Mapping)
    }
    for name in temperature_devices:
        options = settings.get(name, {})
        filtered = options.get("filtered_cache")
        if (
            options.get("retain", False) is not False
            or not isinstance(filtered, list)
            or "temperature" not in filtered
        ):
            return False
    for name in outlet_devices:
        options = settings.get(name, {})
        if (
            options.get("retain", False) is not False
            or options.get("optimistic") is not True
            or options.get("filtered_optimistic") != ["state"]
            or options.get("filtered_cache") != [OUTLET_READ_CACHE_FILTER]
        ):
            return False
    return True
