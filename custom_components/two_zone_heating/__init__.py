"""Set up the separately commissioned temporary pump mode."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, callback
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType

from .runtime import PumpRuntime

DOMAIN = "two_zone_heating"
_TOPIC_COMPONENT = vol.Match(r"[A-Za-z0-9_-]+\Z")


def _timezone(name: str) -> str:
    try:
        return ZoneInfo(name).key
    except (TypeError, ValueError, ZoneInfoNotFoundError) as err:
        raise vol.Invalid("Expected a valid IANA timezone") from err


def _validate_settings(value: dict) -> dict:
    labels = [*value["temperature_devices"], *value["outlet_devices"]]
    if len(set(labels)) != len(labels):
        raise vol.Invalid("Each temperature and outlet binding must be a distinct MQTT device")
    for period in ("day", "night"):
        lower = value.get(f"{period}_lower_target")
        if lower is not None and not lower < value[f"{period}_target"]:
            raise vol.Invalid(f"{period}_lower_target must be below {period}_target")
    return value


CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.All(
            vol.Schema(
                {
                    vol.Required("temperature_devices"): vol.All([_TOPIC_COMPONENT], vol.Length(min=2, max=2)),
                    vol.Required("outlet_devices"): vol.All([_TOPIC_COMPONENT], vol.Length(min=2, max=2)),
                    vol.Optional("base_topic", default="zigbee2mqtt"): _TOPIC_COMPONENT,
                    vol.Optional("timezone", default="Europe/Moscow"): _timezone,
                    vol.Optional("day_target", default=21.5): vol.All(vol.Coerce(float), vol.Range(min=5, max=30)),
                    vol.Optional("night_target", default=22.0): vol.All(vol.Coerce(float), vol.Range(min=5, max=30)),
                    vol.Optional("day_lower_target"): vol.All(vol.Coerce(float), vol.Range(min=5, max=30)),
                    vol.Optional("night_lower_target"): vol.All(vol.Coerce(float), vol.Range(min=5, max=30)),
                    vol.Optional("commissioned", default=False): cv.boolean,
                    vol.Optional("arm_on_start", default=False): cv.boolean,
                }
            ),
            _validate_settings,
        )
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    settings = config.get(DOMAIN)
    if settings is None:
        return True
    runtime = PumpRuntime(hass, settings)
    await runtime.start()

    @callback
    def arm_pumps(_: ServiceCall) -> None:
        runtime.arm()

    @callback
    def disarm_pumps(_: ServiceCall) -> None:
        runtime.disarm()

    async_register_admin_service(hass, DOMAIN, "arm_pumps", arm_pumps)
    async_register_admin_service(hass, DOMAIN, "disarm_pumps", disarm_pumps)
    return True
