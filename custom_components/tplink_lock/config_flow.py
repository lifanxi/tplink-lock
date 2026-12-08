"""UI setup for a TP-LINK account, including optional terminal SMS binding."""

from collections.abc import Mapping
from functools import partial
import http.client
import time
from typing import Any
import uuid

try:
    import probatio as vol
except ImportError:  # Home Assistant releases before the probatio migration.
    import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from . import api, cloud
from .const import CONF_SESSION, DOMAIN

CODE = "verification_code"
PASSWORD_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)
REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR})
CODE_SCHEMA = vol.Schema(
    {vol.Required(CODE): TextSelector(TextSelectorConfig(autocomplete="one-time-code"))}
)


class TplinkLockConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create a token-only entry; never save the account password or SMS code."""

    VERSION = 1

    def __init__(self):
        self._account = None
        self._password = None
        self._terminal = None
        self._verify = False
        self._reauth = False

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            self._account = user_input[CONF_USERNAME].strip()
            self._password = user_input[CONF_PASSWORD]
            if not self._account or not self._password:
                errors["base"] = "invalid_auth"
            else:
                self._terminal = f"{uuid.uuid4()}{int(time.time() * 1000):x}"
                result = await self._async_try_login()
                if isinstance(result, str):
                    errors["base"] = result
                else:
                    return result
        return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        self._reauth = True
        session = entry_data[CONF_SESSION]
        self._account = session["cloudUserName"]
        self._terminal = session["terminalUUID"]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            self._password = user_input[CONF_PASSWORD]
            if not self._password:
                errors["base"] = "invalid_auth"
            else:
                result = await self._async_try_login()
                if isinstance(result, str):
                    errors["base"] = result
                else:
                    return result
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=REAUTH_SCHEMA, errors=errors
        )

    async def _async_try_login(self):
        try:
            reply = await self.hass.async_add_executor_job(
                cloud.request_login, self._account, self._password, self._terminal
            )
        except (OSError, ValueError, http.client.HTTPException):
            return "cannot_connect"
        code = reply["error_code"]
        if code in cloud.TERMINAL_CHALLENGES:
            self._verify = cloud.TERMINAL_CHALLENGES[code]
            return await self.async_step_send_code()
        if code:
            return self._login_error(code)
        return await self._async_finish(reply)

    @staticmethod
    def _login_error(code):
        if code == -20627:
            return "real_name_required"
        if code == -20104:
            return "cloud_rejected"
        return "login_rejected"

    async def async_step_send_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            try:
                await self.hass.async_add_executor_job(
                    partial(
                        cloud.request_terminal_code,
                        self._account,
                        self._password,
                        self._terminal,
                        verify=self._verify,
                    )
                )
            except (OSError, ValueError, http.client.HTTPException):
                errors["base"] = "cannot_send_code"
            else:
                return await self.async_step_code()
        return self.async_show_form(
            step_id="send_code", data_schema=vol.Schema({}), errors=errors
        )

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            code = user_input[CODE].strip()
            if not code:
                errors["base"] = "invalid_code"
            else:
                try:
                    reply = await self.hass.async_add_executor_job(
                        partial(
                            cloud.request_login,
                            self._account,
                            self._password,
                            self._terminal,
                            terminal_bind_code=code,
                        )
                    )
                except (OSError, ValueError, http.client.HTTPException):
                    errors["base"] = "cannot_connect"
                else:
                    if reply["error_code"]:
                        errors["base"] = (
                            "cloud_rejected" if reply["error_code"] == -20104
                            else "invalid_code"
                        )
                    else:
                        result = await self._async_finish(reply)
                        if isinstance(result, str):
                            errors["base"] = result
                        else:
                            return result
        return self.async_show_form(step_id="code", data_schema=CODE_SCHEMA, errors=errors)

    async def _async_finish(self, reply):
        try:
            result = cloud.successful_result(reply)
            if not result.get("refreshToken"):
                return "invalid_session"
            session = {
                "cloudUserName": self._account,
                "terminalUUID": self._terminal,
                "loginTime": int(time.time()),
                **{key: result[key] for key in cloud.SESSION_FIELDS if key in result},
            }
            locks = await self.hass.async_add_executor_job(api.list_locks, session)
        except cloud.CloudError as exc:
            return self._login_error(exc.code)
        except (OSError, ValueError, http.client.HTTPException):
            return "cannot_connect"
        if not locks:
            return "no_locks"
        await self.async_set_unique_id(self._account.lower())
        if self._reauth:
            self._abort_if_unique_id_mismatch()
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates={CONF_SESSION: session}
            )
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"TP-LINK Smart Lock ({self._account})", data={CONF_SESSION: session}
        )
