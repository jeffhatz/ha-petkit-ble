"""Petkit BLE Water Fountain integration for Home Assistant."""
from __future__ import annotations

import logging
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv, device_registry as dr

from .const import DOMAIN
from .coordinator import PetkitBLECoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.TIME,
    Platform.SELECT,
]

# Service schemas
SERVICE_RESET_FILTER = "reset_filter"
SERVICE_SET_DEVICE_CONFIG = "set_device_config"

SERVICE_RESET_FILTER_SCHEMA = vol.Schema({}, extra=vol.ALLOW_EXTRA)

SERVICE_SET_DEVICE_CONFIG_SCHEMA = vol.Schema(
    {
        vol.Optional("smart_time_on"): cv.positive_int,
        vol.Optional("smart_time_off"): cv.positive_int,
        vol.Optional("led_brightness"): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=100)
        ),
        vol.Optional("led_switch"): cv.boolean,
        vol.Optional("do_not_disturb"): cv.boolean,
        vol.Optional("is_locked"): cv.boolean,
    },
    extra=vol.ALLOW_EXTRA,
)


def _get_coordinators_from_service_call(
    hass: HomeAssistant, call: ServiceCall
) -> list[PetkitBLECoordinator]:
    """Resolve target device_ids to coordinators."""
    device_ids = call.data.get("device_id", [])
    if isinstance(device_ids, str):
        device_ids = [device_ids]

    if not device_ids:
        return list(hass.data[DOMAIN].values())

    dev_reg = dr.async_get(hass)
    coordinators: list[PetkitBLECoordinator] = []
    for device_id in device_ids:
        device_entry = dev_reg.async_get(device_id)
        if not device_entry:
            continue
        for entry_id in device_entry.config_entries:
            if entry_id in hass.data[DOMAIN]:
                coordinators.append(hass.data[DOMAIN][entry_id])
    return coordinators


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Petkit BLE from a config entry."""
    coordinator = PetkitBLECoordinator(hass, entry)

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Start the coordinator
    entry.async_create_task(hass, coordinator.async_start())

    # Only register services once (first entry)
    if len(hass.data[DOMAIN]) > 1:
        return True

    async def handle_reset_filter(call: ServiceCall) -> None:
        """Handle the reset filter service call."""
        for coord in _get_coordinators_from_service_call(hass, call):
            await coord.async_reset_filter()

    async def handle_set_device_config(call: ServiceCall) -> None:
        """Handle the set device config service call."""
        names = {"do_not_disturb": "do_not_disturb_switch"}
        overrides = {
            names.get(key, key): int(call.data[key])
            for key in (
                "smart_time_on",
                "smart_time_off",
                "led_brightness",
                "led_switch",
                "do_not_disturb",
                "is_locked",
            )
            if key in call.data
        }
        for coord in _get_coordinators_from_service_call(hass, call):
            await coord.async_update_config(**overrides)

    hass.services.async_register(
        DOMAIN,
        SERVICE_RESET_FILTER,
        handle_reset_filter,
        schema=SERVICE_RESET_FILTER_SCHEMA,
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_DEVICE_CONFIG,
        handle_set_device_config,
        schema=SERVICE_SET_DEVICE_CONFIG_SCHEMA,
    )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        coordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.async_shutdown()

        # Remove services if no more entries
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, SERVICE_RESET_FILTER)
            hass.services.async_remove(DOMAIN, SERVICE_SET_DEVICE_CONFIG)

    return unload_ok
