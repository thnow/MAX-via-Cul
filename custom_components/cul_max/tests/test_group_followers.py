"""A room that follows the group of another room: notice, repair, way back."""

from __future__ import annotations

import pytest

from custom_components.cul_max import repairs
from custom_components.cul_max.const import (
    DEVICE_HEATING_THERMOSTAT,
    DEVICE_SHUTTER_CONTACT,
    DOMAIN,
    MODE_AUTO,
    MODE_MANUAL,
)
from custom_components.cul_max.coordinator import CulMaxCoordinator, KnownDevice
from custom_components.cul_max.errors import CulMaxError

from .conftest import BATH, KIDS, KITCHEN, OWN, wait_for

MSG_SET_GROUP = 0x22
MSG_SET_TEMPERATURE = 0x40
WINDOW = "0C0001"
OFFICE = "0A0004"


@pytest.fixture
def rooms(coordinator, fake_cul):
    """Kitchen and kids share group 2; the bathroom has a window contact."""
    for address in (KITCHEN, KIDS):
        coordinator.get_device(address).group_id = 2
    coordinator._devices[WINDOW] = KnownDevice(
        address=WINDOW, device_type=DEVICE_SHUTTER_CONTACT, name="Fenster Bad", paired=True,
        linked_partners=[BATH],
    )
    coordinator._devices[OFFICE] = KnownDevice(
        address=OFFICE, device_type=DEVICE_HEATING_THERMOSTAT, name="Büro", paired=True
    )
    fake_cul.add_device(OFFICE)
    for address in (KITCHEN, BATH, KIDS, OFFICE):
        coordinator.get_device(address).last_state = {"desired_temperature": 19.0, "mode": MODE_AUTO}
    return coordinator


async def report(coordinator, address: str, target: float, mode: int = MODE_AUTO) -> None:
    await coordinator._merge_thermostat_state(
        address, {"desired_temperature": target, "mode": mode}, keep_missing_measurement=True
    )


def issues(hass) -> dict:
    from homeassistant.helpers import issue_registry as ir

    return {
        issue_id: issue
        for (domain, issue_id), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN and issue_id.startswith("group_")
    }


def sent(fake_cul, address: str, msg_type: int) -> list:
    return [p for p in fake_cul.on_air_to(address) if p.msg_type == msg_type]


async def open_dialog(hass, coordinator, issue_id: str):
    from homeassistant.config_entries import ConfigEntryState
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    entry.runtime_data = coordinator
    flow = await repairs.async_create_fix_flow(hass, issue_id, issues(hass)[issue_id].data)
    flow.hass, flow.handler, flow.issue_id = hass, DOMAIN, issue_id
    return flow


async def follow_with_open_window(coordinator) -> None:
    coordinator.get_device(WINDOW).last_state = {"is_open": True}
    await report(coordinator, BATH, 12.0)
    await coordinator.async_set_temperature(KITCHEN, 21.0, mode=MODE_AUTO)
    await report(coordinator, BATH, 21.0)


async def test_open_window_reports_at_once_and_names_the_rooms(hass, rooms) -> None:
    await follow_with_open_window(rooms)
    (issue,) = issues(hass).values()
    assert issue.is_fixable
    assert issue.translation_placeholders == {
        "followers": "Bad", "source": "Küche", "members": "Küche, Kinderzimmer", "group": "2",
    }


async def test_without_a_window_the_second_time_counts(hass, rooms) -> None:
    await rooms.async_set_temperature(KITCHEN, 21.0, mode=MODE_AUTO)
    await report(rooms, OFFICE, 21.0)
    assert issues(hass) == {}
    await rooms.async_set_temperature(KITCHEN, 20.0, mode=MODE_AUTO)
    await report(rooms, OFFICE, 20.0)
    assert len(issues(hass)) == 1


@pytest.mark.parametrize("reason", ["linked", "own_command", "same_group", "program", "other_target", "no_group"])
async def test_intended_changes_are_not_reported(hass, rooms, monkeypatch, reason: str) -> None:
    rooms.get_device(WINDOW).last_state = {"is_open": True}
    if reason == "linked":
        rooms.get_device(KIDS).linked_partners = [BATH]
    elif reason == "same_group":
        rooms.get_device(BATH).group_id = 2
    elif reason == "program":
        monkeypatch.setattr(rooms, "get_expected_week_profile_temperature", lambda address: 21.0)
    elif reason == "no_group":
        rooms.get_device(KITCHEN).group_id = rooms.get_device(KIDS).group_id = 0
    await rooms.async_set_temperature(KITCHEN, 21.0, mode=MODE_AUTO)
    if reason == "own_command":
        await rooms.async_set_temperature(BATH, 21.0, mode=MODE_AUTO)
    await report(rooms, BATH, 20.5 if reason == "other_target" else 21.0)
    assert issues(hass) == {}
    assert rooms._group_watch.followers == {}


async def test_fix_moves_the_room_and_waits_for_the_window(hass, rooms, fake_cul) -> None:
    await follow_with_open_window(rooms)
    (issue_id,) = issues(hass)
    flow = await open_dialog(hass, rooms, issue_id)
    assert (await flow.async_step_init())["type"] == "form"
    assert sent(fake_cul, KITCHEN, MSG_SET_GROUP) == []  # showing the dialog sends nothing

    assert (await flow.async_step_confirm({}))["type"] == "create_entry"
    new = rooms.get_device(KITCHEN).group_id
    assert new == rooms.get_device(KIDS).group_id == 20
    assert sent(fake_cul, KITCHEN, MSG_SET_GROUP) and sent(fake_cul, KIDS, MSG_SET_GROUP)
    assert issues(hass) == {}
    assert rooms._group_watch.moves == {}

    # Window still open: nothing goes out that would end the lowering.
    await rooms._restore_group_followers()
    assert sent(fake_cul, BATH, MSG_SET_TEMPERATURE) == []
    rooms.get_device(WINDOW).last_state = {"is_open": False}
    await rooms._restore_group_followers()
    (packet,) = sent(fake_cul, BATH, MSG_SET_TEMPERATURE)
    assert packet.raw[-2:] == "00"  # automatic mode: back to the week profile
    await rooms._restore_group_followers()
    assert len(sent(fake_cul, BATH, MSG_SET_TEMPERATURE)) == 1

    # The old group stays reserved; a second click has nothing left to do.
    assert rooms.get_next_free_group_id() not in (2, new)
    assert (await flow.async_step_confirm({}))["type"] == "abort"


async def test_target_changed_in_the_meantime_stays(rooms, fake_cul) -> None:
    await follow_with_open_window(rooms)
    await rooms.async_move_group(2)
    await report(rooms, BATH, 18.0)
    rooms.get_device(WINDOW).last_state = {"is_open": False}
    await rooms._restore_group_followers()
    assert sent(fake_cul, BATH, MSG_SET_TEMPERATURE) == []


async def test_manual_mode_gets_its_earlier_target(rooms, fake_cul) -> None:
    await report(rooms, OFFICE, 19.0, MODE_MANUAL)
    for target in (21.0, 20.0):
        await rooms.async_set_temperature(KITCHEN, target, mode=MODE_AUTO)
        await report(rooms, OFFICE, target)
    await rooms.async_move_group(2)
    await wait_for(lambda: sent(fake_cul, OFFICE, MSG_SET_TEMPERATURE))
    (packet,) = sent(fake_cul, OFFICE, MSG_SET_TEMPERATURE)
    assert int(packet.raw[-2:], 16) == (MODE_MANUAL << 6) | 38  # 19.0 °C, not 21.0


async def test_failed_move_can_be_repeated_with_the_same_group(hass, rooms, monkeypatch) -> None:
    await follow_with_open_window(rooms)
    real = rooms.async_set_group_id
    answers = {KIDS: False}

    async def flaky(address: str, group_id: int) -> None:
        if not answers.get(address, True):
            raise ConnectionError("no answer")
        await real(address, group_id)

    monkeypatch.setattr(rooms, "async_set_group_id", flaky)
    with pytest.raises(CulMaxError) as err:
        await rooms.async_move_group(2)
    assert err.value.key == "group_move_failed"
    assert len(issues(hass)) == 1  # still to do
    answers[KIDS] = True
    await rooms.async_move_group(2)
    assert rooms.get_device(KITCHEN).group_id == rooms.get_device(KIDS).group_id
    assert issues(hass) == {}


async def test_notice_survives_a_restart(hass, rooms) -> None:
    await follow_with_open_window(rooms)
    await rooms._save_devices_now()
    again = CulMaxCoordinator(hass, "fake-cul", 2323, own_address=OWN)
    await again._load_devices()
    again._sync_group_issues(report_lone=True)
    assert len(issues(hass)) == 1
    assert again.get_next_free_group_id() == 20
    assert again._group_watch.blocked == {2}


async def test_a_new_group_on_the_follower_ends_the_notice(hass, rooms) -> None:
    await follow_with_open_window(rooms)
    await rooms.async_set_group_id(BATH, 30)
    assert BATH not in rooms._group_watch.followers
    assert not any(i.startswith("group_followers") for i in issues(hass))


async def test_lone_group_is_reported_at_startup_and_removed_on_request(hass, rooms, fake_cul) -> None:
    rooms.get_device(OFFICE).group_id = 7
    rooms._sync_group_issues()
    assert issues(hass) == {}  # not while rooms are being set up
    rooms._sync_group_issues(report_lone=True)
    (issue_id,) = issues(hass)
    flow = await open_dialog(hass, rooms, issue_id)
    assert (await flow.async_step_init())["type"] == "form"
    assert (await flow.async_step_confirm({}))["type"] == "create_entry"
    assert rooms.get_device(OFFICE).group_id == 0
    assert 7 in rooms._group_watch.blocked
    assert issues(hass) == {}
    assert fake_cul.on_air_to(OFFICE) == []


async def test_thermostat_with_its_window_contact_is_not_alone(hass, rooms) -> None:
    rooms.get_device(BATH).group_id = rooms.get_device(WINDOW).group_id = 9
    rooms._sync_group_issues(report_lone=True)
    assert issues(hass) == {}
