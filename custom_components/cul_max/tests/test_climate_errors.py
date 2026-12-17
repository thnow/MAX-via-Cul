"""Feedback of climate changes: confirmed on ACK, readable error without."""

from __future__ import annotations

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.cul_max.climate import CulMaxClimate

from .conftest import KITCHEN


async def test_silent_thermostat_gives_readable_error(hass, coordinator, fake_cul) -> None:
    fake_cul.devices[KITCHEN].silent = True
    entity = CulMaxClimate(coordinator, coordinator.get_device(KITCHEN))
    entity.hass = hass
    entity.entity_id = "climate.kitchen"
    entity.async_write_ha_state = lambda: None

    with pytest.raises(HomeAssistantError) as failed:
        await entity.async_set_temperature(temperature=22.0)

    assert failed.value.translation_key == "command_no_answer"
    assert failed.value.translation_placeholders == {"device": coordinator.get_device(KITCHEN).name}
    # the entity shows the last confirmed state again
    assert entity.extra_state_attributes["command_status"] == "failed"


async def test_confirmed_change_leaves_sending_state(hass, coordinator) -> None:
    """After the ACK the card must not keep showing 'sending …' (0.6.8 bug)."""
    entity = CulMaxClimate(coordinator, coordinator.get_device(KITCHEN))
    entity.hass = hass
    entity.entity_id = "climate.kitchen"
    entity.async_write_ha_state = lambda: None

    await entity.async_set_temperature(temperature=21.0)

    assert entity.extra_state_attributes["command_status"] == "confirmed"


@pytest.mark.parametrize("preset", ["eco", "comfort"])
async def test_preset_needs_a_known_temperature(hass, coordinator, fake_cul, preset) -> None:
    """Eco/comfort use the thermostat's own value, never a built-in guess."""
    from custom_components.cul_max.const import MSG_SET_TEMPERATURE

    entity = CulMaxClimate(coordinator, coordinator.get_device(KITCHEN))
    entity.hass = hass
    entity.entity_id = "climate.kitchen"
    entity.async_write_ha_state = lambda: None

    with pytest.raises(HomeAssistantError) as failed:
        await entity.async_set_preset_mode(preset)
    assert failed.value.translation_key == f"{preset}_temperature_unknown"
    assert [p for p in fake_cul.on_air_to(KITCHEN) if p.msg_type == MSG_SET_TEMPERATURE] == []

    device = coordinator.get_device(KITCHEN)
    device.eco_temperature, device.comfort_temperature = 16.5, 21.5
    device.config_known = ["eco_temperature", "comfort_temperature"]
    await entity.async_set_preset_mode(preset)
    sent = [p.raw[22:24] for p in fake_cul.on_air_to(KITCHEN) if p.msg_type == MSG_SET_TEMPERATURE]
    # manual mode (0x40) | temperature * 2: 16.5 °C = 0x61, 21.5 °C = 0x6B
    assert sent[-1:] == (["61"] if preset == "eco" else ["6B"])
