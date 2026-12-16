"""Config flow: one entry; the options hold the scene-copy settings."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_EXCLUDE,
    CONF_SCENES_FILE,
    CONF_SETTLE,
    CONF_TIMEOUT,
    CONF_WRITE_COPIES,
    CONF_Z2M_BASE,
    DEFAULT_EXCLUDE,
    DEFAULT_SCENES_FILE,
    DEFAULT_SETTLE,
    DEFAULT_TIMEOUT,
    DOMAIN,
    NAME,
)


class ColorLightManagerFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return self.async_create_entry(title=NAME, data={})
        return self.async_show_form(step_id="user")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ColorLightManagerOptions()


class ColorLightManagerOptions(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        opts = self.config_entry.options
        if user_input is not None:
            exclude = [p.strip() for p in user_input.get(CONF_EXCLUDE, "").splitlines() if p.strip()]
            return self.async_create_entry(data={**user_input, CONF_EXCLUDE: exclude})
        schema = vol.Schema(
            {
                vol.Required(CONF_SCENES_FILE, default=opts.get(CONF_SCENES_FILE, DEFAULT_SCENES_FILE)): str,
                vol.Optional(
                    CONF_EXCLUDE, default="\n".join(opts.get(CONF_EXCLUDE, DEFAULT_EXCLUDE))
                ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
                vol.Required(CONF_SETTLE, default=opts.get(CONF_SETTLE, DEFAULT_SETTLE)): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0.5, max=10, step=0.5, unit_of_measurement="s")
                ),
                vol.Required(CONF_TIMEOUT, default=opts.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=5, max=120, step=1, unit_of_measurement="s")
                ),
                vol.Required(CONF_WRITE_COPIES, default=opts.get(CONF_WRITE_COPIES, False)): bool,
                vol.Required(CONF_Z2M_BASE, default=opts.get(CONF_Z2M_BASE, "zigbee2mqtt")): str,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
