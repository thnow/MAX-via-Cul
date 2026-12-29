"""Repair flows: factory settings for unknown values, wrong group IDs."""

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


class GroupFollowersRepairFlow(RepairsFlow):
    """Ask once, then give the room a group no other device follows."""

    def __init__(self, address: str, group_id: int) -> None:
        self._address = address
        self._group_id = group_id

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        coordinator = _coordinator_for(self.hass, self._address)
        if coordinator is None or not coordinator.has_group_followers(self._group_id):
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return self.async_abort(reason="nothing_pending")
        if user_input is not None:
            try:
                await coordinator.async_move_group(self._group_id)
            except CulMaxError as err:
                raise ha_error(err) from err
            return self.async_create_entry(data={})
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders=issue.translation_placeholders if issue else None,
        )


class LoneGroupRepairFlow(RepairsFlow):
    """Ask once, then drop a group that no other device shares."""

    def __init__(self, address: str) -> None:
        self._address = address

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        coordinator = _coordinator_for(self.hass, self._address)
        if coordinator is None or coordinator.lone_group_device(self._address) is None:
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return self.async_abort(reason="nothing_pending")
        if user_input is not None:
            await coordinator.async_forget_lone_group(self._address)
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
    address = str((data or {}).get("address", "")).upper()
    if issue_id.startswith("group_followers_"):
        return GroupFollowersRepairFlow(address, int((data or {}).get("group_id") or 0))
    if issue_id.startswith("group_lone_"):
        return LoneGroupRepairFlow(address)
    return FactorySettingsRepairFlow(address)
