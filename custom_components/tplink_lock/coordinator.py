"""Poll status without blocking Home Assistant's event loop."""

from datetime import timedelta
import logging

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import NETWORK_ERRORS
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


class LockCoordinator(DataUpdateCoordinator):
    """Share a status poll across every entity of one account."""

    def __init__(self, hass, entry, client, devices):
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=5),
        )
        self.client = client
        self.devices = devices

    async def _async_update_data(self):
        try:
            results = {}
            for device in self.devices:
                results[device["device_id"]] = await self.client.async_status(device)
            return results
        except ConfigEntryAuthFailed:
            raise
        except NETWORK_ERRORS as exc:
            raise UpdateFailed(str(exc)) from exc
