"""Repair flows: accept factory settings for unknown thermostat settings."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .coordinator import CulMaxCoordinator
from .errors import CulMaxError, ha_error


def _coordinator_for(hass: HomeAssistant, address: str) -> CulMaxCoordinator | None:
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is not None and coordinator.get_device(address) is not None:
            return coordinator
    return None


class FactorySettingsRepairFlow(RepairsFlow):
    """Ask once, then send the staged change with factory settings for the rest."""

    def __init__(self, address: str) -> None:
        self._address = address

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        coordinator = _coordinator_for(self.hass, self._address)
        if coordinator is None or not coordinator.factory_settings_for_missing(self._address):
            # nothing waits any more (sent, discarded or device gone)
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return self.async_abort(reason="nothing_pending")
        if user_input is not None:
            try:
                await coordinator.async_apply_factory_settings_for_missing(self._address)
            except CulMaxError as err:
                raise ha_error(err) from err
            return self.async_create_entry(data={})
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders=issue.translation_placeholders if issue else None,
        )


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the fix flow of a repair issue of this integration."""
    return FactorySettingsRepairFlow(str((data or {}).get("address", "")).upper())
