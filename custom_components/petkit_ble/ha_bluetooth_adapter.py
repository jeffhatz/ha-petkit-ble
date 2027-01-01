"""Home Assistant Bluetooth adapter for Petkit BLE integration.

Connections are short-lived on purpose. A Bluetooth proxy has one radio and few
connection slots, so the coordinator connects, signs in, exchanges a few messages
and disconnects.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import Any

from bleak_retry_connector import establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .PetkitW5BLEMQTT.constants import Constants

_LOGGER = logging.getLogger(__name__)

# Keep this low: the coordinator spaces out its own retries
MAX_CONNECT_ATTEMPTS = 2


class PetkitConnectionError(Exception):
    """The fountain could not be reached or dropped the connection."""


class ConnectionStatus(Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"


class HABluetoothAdapter:
    """Adapter to bridge HA's bluetooth integration with existing Petkit BLE library."""

    def __init__(self, hass: HomeAssistant, address: str, event_handler=None, logger=None):
        """Initialize the HA Bluetooth adapter."""
        self.hass = hass
        self.address = address
        self.event_handler = event_handler
        self.logger = logger or _LOGGER
        self.connectiondata: dict[str, Any] = {}
        self._client = None
        # Commands the fountain has answered on this connection
        self._replies: set[int] = set()
        self._reply_event = asyncio.Event()

        self._connection_status = ConnectionStatus.DISCONNECTED
        self._last_seen: str | None = None
        # Failed attempts since the last good reading, maintained by the coordinator
        self.connection_attempts = 0
        self.connection_error: str | None = None

    # ── Public properties ──────────────────────────────────────────

    @property
    def connection_status(self) -> str:
        return self._connection_status.value

    @property
    def last_seen(self) -> str | None:
        """When the fountain last sent us data."""
        return self._last_seen

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    # ── Scan ───────────────────────────────────────────────────────

    def scan(self) -> bool:
        """Look up the fountain's advertisement, which identifies its model."""
        info = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
        # Byte 5 of the service data is the model number
        if info is None or sum(map(len, info.service_data.values())) < 6:
            return False
        service_data = info.service_data
        self.connectiondata[self.address] = type('MockDevice', (), {
            'name': info.name,
            'address': info.address,
            'rssi': info.rssi,
            'details': {
                'props': {
                    'RSSI': info.rssi,
                    'ServiceData': service_data,
                }
            }
        })()
        return True

    # ── Connect / Disconnect ───────────────────────────────────────

    async def connect(self) -> None:
        """Connect and subscribe to notifications, or raise PetkitConnectionError."""
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if not ble_device:
            raise PetkitConnectionError("not seen by any connectable Bluetooth adapter or proxy")

        self._connection_status = ConnectionStatus.CONNECTING
        self._replies.clear()
        try:
            # Imported here because HA swaps in its own wrapper at startup
            from bleak import BleakClient
            self._client = await establish_connection(
                BleakClient, ble_device, self.address, max_attempts=MAX_CONNECT_ATTEMPTS
            )
            await self._client.start_notify(Constants.READ_UUID, self._on_notification)
        except Exception as err:
            raise PetkitConnectionError(f"connection failed: {err or type(err).__name__}") from err
        self._connection_status = ConnectionStatus.CONNECTED

    async def disconnect(self) -> None:
        """Release the connection so other devices can use the proxy."""
        client, self._client = self._client, None
        self._connection_status = ConnectionStatus.DISCONNECTED
        if client is None:
            return
        try:
            await client.disconnect()
        except Exception as err:
            self.logger.debug("Error during disconnect: %s", err)

    # ── Messages ───────────────────────────────────────────────────

    async def message_producer(self, message: bytes) -> None:
        """Write a message built by Commands to the fountain."""
        if not self.is_connected:
            raise PetkitConnectionError("the fountain closed the connection")
        try:
            await self._client.write_gatt_char(Constants.WRITE_UUID, message)
        except Exception as err:
            raise PetkitConnectionError(f"write failed: {err or type(err).__name__}") from err

    async def request(
        self, command: Callable[[], Awaitable[None]], cmd: int, timeout: float
    ) -> bool:
        """Send a command and wait for the fountain to answer it."""
        self._replies.discard(cmd)
        await command()
        try:
            async with asyncio.timeout(timeout):
                while cmd not in self._replies:
                    self._reply_event.clear()
                    await self._reply_event.wait()
        except TimeoutError:
            return False
        return True

    @property
    def replies(self) -> list[int]:
        """Commands answered on this connection, for log messages."""
        return sorted(self._replies)

    async def _on_notification(self, sender, data):
        """Handle incoming BLE notification."""
        self._last_seen = dt_util.now().isoformat()
        self.logger.debug("Notification from %s: %s", sender, data.hex() if data else None)
        if self.event_handler:
            try:
                parsed = await self.event_handler.handle_notification(sender, data)
                self._replies.add(parsed["cmd"])
                self._reply_event.set()
            except Exception as err:
                self.logger.error("Error processing notification: %s", err)
