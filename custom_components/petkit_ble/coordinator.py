"""Data update coordinator for Petkit BLE integration."""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.active_update_processor import ActiveBluetoothProcessorCoordinator
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo

from .const import CONF_ADDRESS, CONF_CHECK_INTERVAL, DEFAULT_CHECK_INTERVAL, DOMAIN
from .ha_bluetooth_adapter import HABluetoothAdapter, PetkitConnectionError
from .PetkitW5BLEMQTT.commands import Commands
from .PetkitW5BLEMQTT.device import Device
from .PetkitW5BLEMQTT.event_handlers import EventHandlers
from .PetkitW5BLEMQTT.utils import Utils

_LOGGER = logging.getLogger(__name__)

# One whole connect, read, disconnect visit
SESSION_TIMEOUT = 60
# How long to wait for the answer to one command
REPLY_TIMEOUT = 2.0
# Before signing in, some fountains don't answer CMD 213 at all, and they hang up
# after a second or two, so don't wait long
IDENTIFY_TIMEOUT = 1.0
# Ask for the state this many times per visit
STATE_REQUESTS = 3
# Let a changed setting take effect before reading it back
MESSAGE_DELAY = 0.3

# Waits after each failed scheduled check, in seconds. The last one repeats.
# A check never waits longer than the normal interval.
RETRY_DELAYS = (15, 30, 60, 120, 300, 900)
# Attempts for something the user asked for just now, and the pause between them
COMMAND_ATTEMPTS = 4
COMMAND_RETRY_DELAY = 3

# Keep showing the last reading for this many intervals, and at least this long
STALE_INTERVALS = 3
MIN_STALE_SECONDS = 6 * 3600


class PetkitBLEData:
    """Data class for Petkit BLE device."""

    def __init__(self, device: Device) -> None:
        self.device = device

    def update(self, service_info: bluetooth.BluetoothServiceInfoBleak) -> None:
        """Update RSSI from bluetooth advertisement."""
        if hasattr(self.device, '_rssi'):
            self.device.status = {"rssi": service_info.rssi}


class PetkitBLECoordinator(ActiveBluetoothProcessorCoordinator[PetkitBLEData]):
    """Petkit BLE data update coordinator.

    Visits the fountain on a schedule instead of staying connected: it connects,
    signs in, reads, disconnects, and leaves the proxy free until next time.
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self.address = entry.data[CONF_ADDRESS]
        self.check_interval = self._interval_from(entry)

        # Core BLE components
        self.device = Device(self.address)
        self.commands = Commands(ble_manager=None, device=self.device, logger=_LOGGER)
        self.event_handlers = EventHandlers(
            device=self.device, commands=self.commands, logger=_LOGGER
        )
        self.ble_manager = HABluetoothAdapter(
            hass=hass, address=self.address,
            event_handler=self.event_handlers, logger=_LOGGER,
        )

        # Wire up circular refs
        self.commands.ble_manager = self.ble_manager
        self.commands.mac = self.address
        self.device.set_ble_manager(self.ble_manager)

        self.data = PetkitBLEData(self.device)

        # ── Poll callbacks (required by ActiveBluetoothProcessorCoordinator) ──
        # We visit the fountain on our own schedule in _check_loop, so _async_poll
        # just returns existing data without issuing BLE commands.
        async def _async_poll(service_info: bluetooth.BluetoothServiceInfoBleak) -> PetkitBLEData:
            self.data.update(service_info)
            return self.data

        def _needs_poll(service_info: bluetooth.BluetoothServiceInfoBleak, last_poll: float | None) -> bool:
            return False  # We poll on our own schedule

        super().__init__(
            hass, _LOGGER,
            address=self.address,
            mode=bluetooth.BluetoothScanningMode.ACTIVE,
            update_method=self.data.update,
            needs_poll_method=_needs_poll,
            poll_method=_async_poll,
            connectable=True,
        )

        self._listeners: set = set()
        self._session_lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._check_task: asyncio.Task | None = None
        self._stop_advertisements: Callable[[], None] | None = None
        self._identified = False
        self._saved_device_info: DeviceInfo | None = None
        self._last_reading: float | None = None

        # Keep the unsubscribe callable; ConfigEntry.async_remove_update_listener no longer exists
        self._unsub_options_update = entry.add_update_listener(self._on_options_updated)

    @staticmethod
    def _interval_from(entry: ConfigEntry) -> int:
        """Return the check interval in seconds."""
        return entry.options.get(CONF_CHECK_INTERVAL, DEFAULT_CHECK_INTERVAL) * 60

    # ── Device page ────────────────────────────────────────────────

    @property
    def device_info(self) -> DeviceInfo:
        """Describe the fountain, leaving out what we haven't learned yet.

        Left-out details keep the value HA already has, so the model and firmware
        survive a restart instead of being blanked until the first check.
        """
        info = DeviceInfo(
            identifiers={(DOMAIN, self.address)},
            name="Water Fountain",
            manufacturer="Petkit",
        )
        if self._identified:
            info["model"] = self.device.product_name
        if self.device.firmware:
            info["sw_version"] = str(self.device.firmware)
        return info

    def _update_device_page(self) -> None:
        """Save newly learned details; entities only supply them once, at startup."""
        info = self.device_info
        if info != self._saved_device_info:
            dr.async_get(self.hass).async_get_or_create(
                config_entry_id=self.entry.entry_id, **info
            )
            self._saved_device_info = info

    # ── Lifecycle ──────────────────────────────────────────────────

    async def async_start(self) -> None:
        """Start listening for advertisements and checking the fountain."""
        self._stop_advertisements = super().async_start()
        self._check_task = self.entry.async_create_background_task(
            self.hass, self._check_loop(), f"petkit_ble check {self.address}"
        )

    async def async_shutdown(self) -> None:
        """Shutdown and release resources."""
        if self._unsub_options_update is not None:
            self._unsub_options_update()
            self._unsub_options_update = None
        if self._check_task is not None:
            self._check_task.cancel()
            await asyncio.gather(self._check_task, return_exceptions=True)
            self._check_task = None
        if self._stop_advertisements is not None:
            self._stop_advertisements()
            self._stop_advertisements = None
        await self.ble_manager.disconnect()

    # ── Scheduled checks ───────────────────────────────────────────

    async def _check_loop(self) -> None:
        """Read the status once per interval, retrying with growing gaps on failure."""
        failures = 0
        while True:
            self._wake.clear()
            try:
                await self._visit()
            except PetkitConnectionError as err:
                failures += 1
                self._log_failure(failures, err)
            except Exception:
                failures += 1
                _LOGGER.exception("Unexpected error checking the fountain")
            else:
                if failures >= len(RETRY_DELAYS):
                    _LOGGER.warning("Fountain is answering again after %s failed checks", failures)
                failures = 0

            self._expire_old_reading()
            self.async_update_listeners()

            delay = self.check_interval
            if failures:
                delay = min(delay, RETRY_DELAYS[min(failures, len(RETRY_DELAYS)) - 1])
            try:
                async with asyncio.timeout(delay):
                    await self._wake.wait()
            except TimeoutError:
                pass

    @staticmethod
    def _log_failure(failures: int, err: Exception) -> None:
        """Warn once per outage; single dropouts are normal for this fountain."""
        level = logging.WARNING if failures == len(RETRY_DELAYS) else logging.DEBUG
        _LOGGER.log(level, "Fountain check failed (%s in a row), will keep retrying: %s", failures, err)

    def _expire_old_reading(self) -> None:
        """Make entities unavailable once the last reading is too old to trust."""
        if self._last_reading is None:
            return
        limit = max(MIN_STALE_SECONDS, STALE_INTERVALS * self.check_interval)
        if time.monotonic() - self._last_reading > limit:
            self.device.status_received = False

    # ── A visit to the fountain ────────────────────────────────────

    async def _visit(self, command: Callable[[], Awaitable[None]] | None = None) -> None:
        """Connect, sign in, read, optionally send a command, and disconnect.

        Raises PetkitConnectionError if the state was not read or the command not sent.
        """
        async with self._session_lock:
            try:
                async with asyncio.timeout(SESSION_TIMEOUT):
                    self._identify()
                    await self.ble_manager.connect()
                    await self._sign_in()
                    await self._read_state()
                    if command is not None:
                        await self._read_settings()
                        await command()
                    await self._read_extras(reread=command is not None)
            except (PetkitConnectionError, TimeoutError) as err:
                self.ble_manager.connection_attempts += 1
                self.ble_manager.connection_error = str(err) or "timed out"
                if isinstance(err, TimeoutError):
                    raise PetkitConnectionError("timed out") from err
                raise
            else:
                self.ble_manager.connection_attempts = 0
                self.ble_manager.connection_error = None
                self._update_device_page()
            finally:
                await self.ble_manager.disconnect()

    def _identify(self) -> None:
        """Work out the model from its advertisement, which decides how data is parsed."""
        if self._identified:
            return
        if self.ble_manager.scan():
            self.commands.init_device_data()
            self._identified = True
        elif self.device.name == "Uninitialized":
            self.device.name = "Petkit Water Fountain"
            self.device.name_readable = "Petkit Water Fountain"
            self.device.product_name = "Petkit BLE Water Fountain"
            self.device.device_type = 14
            self.device.type_code = 14

    async def _sign_in(self) -> None:
        """Authenticate this connection.

        The fountain ignores everything else and hangs up without this, and it
        forgets it on every disconnect, so each visit needs it.
        """
        request = self.ble_manager.request
        if not self.device.device_id:
            await request(self.commands.get_device_details, 213, IDENTIFY_TIMEOUT)
        if not await request(self.commands.init_device, 73, REPLY_TIMEOUT):
            _LOGGER.debug("No answer to the sign-in, trying to read anyway")
        await request(self.commands.set_datetime, 84, REPLY_TIMEOUT)

    async def _read_state(self) -> None:
        """Read water, filter and running state (CMD 210).

        CMD 230 can't be asked for: the fountain pushes it when it likes, and what
        get_device_update() sends is the acknowledgement.
        """
        for _ in range(STATE_REQUESTS):
            if await self.ble_manager.request(self.commands.get_device_state, 210, REPLY_TIMEOUT):
                self._last_reading = time.monotonic()
                return
        raise PetkitConnectionError(
            f"connected, but got no state (commands answered: {self.ble_manager.replies or 'none'})"
        )

    async def _read_settings(self) -> bool:
        """Read the settings (CMD 211). Not every model answers this."""
        return await self.ble_manager.request(self.commands.get_device_config, 211, REPLY_TIMEOUT)

    async def _read_extras(self, reread: bool) -> None:
        """Fetch nice-to-have data. The fountain hanging up here is not a failure."""
        try:
            if reread:
                await asyncio.sleep(MESSAGE_DELAY)
                await self._read_state()
            await self._read_settings()
            await self.ble_manager.request(self.commands.get_battery, 66, REPLY_TIMEOUT)
            if not self.device.firmware:
                await self.ble_manager.request(self.commands.get_device_info, 200, REPLY_TIMEOUT)
            if self.device.serial == "Uninitialized":
                await self.ble_manager.request(self.commands.get_device_details, 213, REPLY_TIMEOUT)
        except PetkitConnectionError as err:
            _LOGGER.debug("Fountain hung up before sending everything: %s", err)
            if reread:
                self._wake.set()  # confirm the change with a separate visit
        self._derive_status()

    def _derive_status(self) -> None:
        """Work out the values that only the pushed status (CMD 230) spells out."""
        device = self.device
        if not device.config_received:
            return  # the filter estimate depends on the smart mode times
        status = device.status
        runtime, today = device._pump_runtime, device._pump_runtime_today
        days_left, water, water_today, energy = Utils.calculate_values(
            status["mode"], status["filter_percentage"], status["smart_time_on"],
            status["smart_time_off"], device.alias, today, runtime,
        )
        device.status = {
            "filter_time_left": days_left,
            "purified_water": water,
            "purified_water_today": water_today,
            "energy_consumed": energy,
            "pump_runtime_readable": Utils.get_timestamp_days(runtime),
            "pump_runtime_today_readable": Utils.get_timestamp_hours(today),
        }

    # ── Public actions ─────────────────────────────────────────────

    async def _send(self, command: Callable[[], Awaitable[None]]) -> None:
        """Visit the fountain to send a command, retrying a few times."""
        for attempt in range(1, COMMAND_ATTEMPTS + 1):
            try:
                await self._visit(command)
            except PetkitConnectionError as err:
                if attempt == COMMAND_ATTEMPTS:
                    raise HomeAssistantError(f"Could not reach the fountain: {err}") from err
                await asyncio.sleep(COMMAND_RETRY_DELAY)
            else:
                self.async_update_listeners()
                return

    async def async_set_device_mode(self, state: int | None = None, mode: int | None = None) -> None:
        """Set power and/or mode, keeping whichever is None as the fountain reports it."""
        async def command() -> None:
            await self.commands.set_device_mode(
                self.device.status["power_status"] if state is None else state,
                self.device.status["mode"] if mode is None else mode,
            )
        await self._send(command)

    async def async_reset_filter(self) -> None:
        await self._send(self.commands.set_reset_filter)

    async def async_update_config(self, **overrides) -> None:
        """Update device config with overrides, keeping everything else unchanged."""
        async def command() -> None:
            # Built here, after the visit has read the fountain's current settings.
            # Writing without them would overwrite everything else with defaults.
            if not self.device.config_received:
                raise PetkitConnectionError("the fountain did not report its current settings")
            config = self.device.config
            defaults = {
                "smart_time_on": 30,
                "smart_time_off": 60,
                "led_switch": 1,
                "led_brightness": 80,
                "led_on_byte1": 0,
                "led_on_byte2": 0,
                "led_off_byte1": 0,
                "led_off_byte2": 0,
                "do_not_disturb_switch": 0,
                "dnd_on_byte1": 0,
                "dnd_on_byte2": 0,
                "dnd_off_byte1": 0,
                "dnd_off_byte2": 0,
                "is_locked": 0,
            }
            await self.commands.set_device_config(
                [
                    overrides[key] if key in overrides
                    else default if config.get(key) is None
                    else config[key]
                    for key, default in defaults.items()
                ]
            )
        await self._send(command)

    async def async_request_refresh(self) -> None:
        """Check the fountain now, e.g. from homeassistant.update_entity."""
        self._wake.set()

    # ── Options ────────────────────────────────────────────────────

    async def _on_options_updated(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        interval = self._interval_from(entry)
        if interval != self.check_interval:
            self.check_interval = interval
            self._wake.set()

    # ── Listener management ────────────────────────────────────────

    def async_add_listener(self, update_callback, context=None) -> Callable[[], None]:
        self._listeners.add(update_callback)
        def remove():
            self._listeners.discard(update_callback)
        return remove

    def async_remove_listener(self, update_callback) -> None:
        self._listeners.discard(update_callback)

    def async_update_listeners(self) -> None:
        for cb in list(self._listeners):
            cb()

    # ── Data access ────────────────────────────────────────────────

    @property
    def current_data(self) -> dict[str, Any]:
        return {
            "status": self.device.status,
            "config": self.device.config,
            "info": self.device.info,
            "name": self.device.name_readable,
            "product_name": self.device.product_name,
            "firmware": self.device.firmware,
            "serial": self.device.serial,
        }
