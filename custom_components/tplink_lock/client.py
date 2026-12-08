"""Async adapter around the existing synchronous, read-only cloud calls."""

import asyncio
from functools import partial
import http.client
import logging
import ssl

from homeassistant.exceptions import ConfigEntryAuthFailed

from . import api, cloud
from .const import CONF_SESSION

_LOGGER = logging.getLogger(__name__)


class LockClient:
    """Keep one account session and refresh it after an expired token."""

    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        self.session = dict(entry.data[CONF_SESSION])
        self._refresh_lock = asyncio.Lock()

    async def _run(self, function, *args, **kwargs):
        session = self.session
        try:
            return await self.hass.async_add_executor_job(
                partial(function, session, *args, **kwargs)
            )
        except cloud.CloudError:
            async with self._refresh_lock:
                if self.session is session:
                    try:
                        updated = await self.hass.async_add_executor_job(
                            cloud.refresh_session, session
                        )
                    except cloud.CloudError as exc:
                        raise ConfigEntryAuthFailed("TP-LINK session expired") from exc
                    self.session = updated
                    self.hass.config_entries.async_update_entry(
                        self.entry,
                        data={**self.entry.data, CONF_SESSION: updated},
                    )
            return await self.hass.async_add_executor_job(
                partial(function, self.session, *args, **kwargs)
            )

    async def async_list_locks(self):
        return await self._run(api.list_locks)

    async def async_status(self, device):
        return await self._run(api.fetch_status, device)

    async def async_history(self, device, start):
        return await self._run(api.fetch_history, device, start, 50, 3)


NETWORK_ERRORS = (OSError, ValueError, http.client.HTTPException, ssl.SSLError)
