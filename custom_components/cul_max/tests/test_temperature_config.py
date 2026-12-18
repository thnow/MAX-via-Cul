"""ConfigTemperatures (0x11): unknown values are never sent as guesses."""

from __future__ import annotations

import pytest

from custom_components.cul_max.const import MSG_CONFIG_TEMPERATURES
from custom_components.cul_max.coordinator import (
    TEMPERATURE_CONFIG_KEYS,
    CulMaxCoordinator,
)
from custom_components.cul_max.errors import CulMaxError

from .conftest import KIDS, OWN

ALL_TEMPERATURES = {
    "comfort_temperature": 21.5,
    "eco_temperature": 17.0,
    "window_open_temperature": 12.0,
    "window_open_duration": 15,
    "measurement_offset": 0.0,
    "maximum_temperature": 30.5,
    "minimum_temperature": 4.5,
}


def config_telegrams(fake_cul) -> list:
    return [p for p in fake_cul.on_air_to(KIDS) if p.msg_type == MSG_CONFIG_TEMPERATURES]


async def test_unknown_values_are_shown_as_unknown_and_never_sent(coordinator, fake_cul) -> None:
    """A newly paired device: one value alone is refused instead of guessing the rest."""
    assert coordinator.get_temperature_config_value(KIDS, "eco_temperature") is None

    with pytest.raises(CulMaxError) as err:
        await coordinator._async_send_temperature_config(KIDS, comfort_temperature=22.0)
    assert err.value.key == "config_incomplete"
    for key in ("eco_temperature", "minimum_temperature", "maximum_temperature"):
        assert key in str(err.value)
    assert config_telegrams(fake_cul) == []


async def test_complete_set_is_sent_then_single_values_keep_the_rest(coordinator, fake_cul) -> None:
    await coordinator._async_send_temperature_config(KIDS, **ALL_TEMPERATURES)
    assert len(config_telegrams(fake_cul)) == 1
    device = coordinator.get_device(KIDS)
    assert set(device.config_known) == set(TEMPERATURE_CONFIG_KEYS)
    assert coordinator.get_temperature_config_value(KIDS, "comfort_temperature") == 21.5

    await coordinator._async_send_temperature_config(KIDS, eco_temperature=16.0, maximum_temperature=25.0)
    assert len(config_telegrams(fake_cul)) == 2
    assert (device.comfort_temperature, device.eco_temperature) == (21.5, 16.0)
    assert device.maximum_temperature == 25.0


async def test_minimum_above_maximum_is_refused(coordinator, fake_cul) -> None:
    with pytest.raises(CulMaxError) as err:
        await coordinator._async_send_temperature_config(
            KIDS, **{**ALL_TEMPERATURES, "minimum_temperature": 25.0, "maximum_temperature": 20.0}
        )
    assert err.value.key == "temperature_range_invalid"
    assert config_telegrams(fake_cul) == []


async def test_draft_waits_until_all_values_are_given(hass, coordinator, fake_cul, monkeypatch) -> None:
    from homeassistant.helpers import issue_registry as ir

    import custom_components.cul_max.coordinator as coord_mod

    monkeypatch.setattr(coord_mod, "TEMPERATURE_CONFIG_APPLY_DELAY", 0.05)
    await coordinator.async_set_temperature_config_draft(KIDS, "comfort_temperature", 22.0)
    await coordinator._temp_apply_tasks[KIDS]
    assert config_telegrams(fake_cul) == []
    assert coordinator.get_temperature_config_value(KIDS, "comfort_temperature") == 22.0
    issue_id = f"config_incomplete_{KIDS}"
    assert ir.async_get(hass).async_get_issue("cul_max", issue_id) is not None

    # Discarding the draft removes the notice again.
    await coordinator.async_discard_config_draft(KIDS)
    assert ir.async_get(hass).async_get_issue("cul_max", issue_id) is None
    assert coordinator.get_temperature_config_value(KIDS, "comfort_temperature") is None

    for key, value in ALL_TEMPERATURES.items():
        await coordinator.async_set_temperature_config_draft(KIDS, key, value)
    await coordinator._temp_apply_tasks[KIDS]
    assert len(config_telegrams(fake_cul)) == 1
    assert ir.async_get(hass).async_get_issue("cul_max", issue_id) is None


async def test_devices_stored_before_the_change_keep_their_values(hass, coordinator) -> None:
    """Upgrade: values stored by an earlier version stay known (no new prompts)."""
    data = coordinator._build_storage_data()
    for stored in data["devices"].values():
        stored.pop("config_known", None)
    data["devices"][KIDS]["comfort_temperature"] = 20.5
    await coordinator._store.async_save(data)

    restarted = CulMaxCoordinator(hass, "fake-cul", 2323, own_address=OWN)
    await restarted._load_devices()
    assert set(restarted.get_device(KIDS).config_known) == set(TEMPERATURE_CONFIG_KEYS)
    assert restarted.get_temperature_config_value(KIDS, "comfort_temperature") == 20.5

    # Saved again with the new field: a device without known values stays unknown.
    await restarted._save_devices_now()
    data = await restarted._store.async_load()
    data["devices"][KIDS]["config_known"] = []
    await restarted._store.async_save(data)
    again = CulMaxCoordinator(hass, "fake-cul", 2323, own_address=OWN)
    await again._load_devices()
    assert again.get_temperature_config_value(KIDS, "comfort_temperature") is None


async def test_factory_settings_only_when_the_user_accepts_them(hass, coordinator, fake_cul, monkeypatch) -> None:
    """Repair notice → "Fix": the waiting change goes out with factory settings."""
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.helpers import issue_registry as ir
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    import custom_components.cul_max.coordinator as coord_mod
    from custom_components.cul_max import repairs
    from custom_components.cul_max.const import DOMAIN, MSG_CONFIG_VALVE

    monkeypatch.setattr(coord_mod, "TEMPERATURE_CONFIG_APPLY_DELAY", 0.05)
    entry = MockConfigEntry(domain=DOMAIN, state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    entry.runtime_data = coordinator

    await coordinator.async_set_temperature_config_draft(KIDS, "boost_duration", 10)
    await coordinator.async_set_temperature_config_draft(KIDS, "comfort_temperature", 22.0)
    await coordinator._temp_apply_tasks[KIDS]
    issue_id = f"config_incomplete_{KIDS}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue.is_fixable
    assert "decalcification_day = saturday" in issue.translation_placeholders["factory"]
    assert "eco_temperature = 17.0" in issue.translation_placeholders["factory"]

    flow = await repairs.async_create_fix_flow(hass, issue_id, issue.data)
    flow.hass, flow.handler, flow.issue_id = hass, DOMAIN, issue_id
    form = await flow.async_step_init()
    assert form["type"] == "form"
    assert config_telegrams(fake_cul) == []  # showing the dialog sends nothing

    done = await flow.async_step_confirm({})
    assert done["type"] == "create_entry"
    assert len(config_telegrams(fake_cul)) == 1
    assert [p.raw[22:] for p in fake_cul.on_air_to(KIDS) if p.msg_type == MSG_CONFIG_VALVE] == ["500CFF00"]  # 10 min, 80 %, Sat 12:00, 100 %, 0 %
    device = coordinator.get_device(KIDS)
    assert (device.comfort_temperature, device.eco_temperature, device.boost_duration) == (22.0, 17.0, 10)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None

    # A second "Fix" (e.g. an old browser tab) has nothing left to do.
    again = await flow.async_step_confirm({})
    assert again["type"] == "abort"


async def test_measurement_offset_entity_sends_the_offset(coordinator, fake_cul, monkeypatch) -> None:
    """The offset setting is staged and sent like the other values."""
    import custom_components.cul_max.coordinator as coord_mod

    monkeypatch.setattr(coord_mod, "TEMPERATURE_CONFIG_APPLY_DELAY", 0.05)
    await coordinator._async_send_temperature_config(KIDS, **ALL_TEMPERATURES)
    await coordinator.async_set_temperature_config_draft(KIDS, "measurement_offset", -1.5)
    await coordinator._temp_apply_tasks[KIDS]
    telegrams = config_telegrams(fake_cul)
    assert len(telegrams) == 2
    assert telegrams[-1].raw[22 + 8 : 22 + 10] == "04"  # (-1.5 + 3.5) * 2
    assert coordinator.get_temperature_config_value(KIDS, "measurement_offset") == -1.5
