"""Room vacation: single rooms away, independent of each other and of the house."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.cul_max.const import (
    DEVICE_WALL_THERMOSTAT,
    MODE_AUTO,
    MODE_MANUAL,
    MODE_VACATION,
)
from custom_components.cul_max.coordinator import KnownDevice
from custom_components.cul_max.errors import CulMaxError

from .conftest import BATH, KIDS, KITCHEN, wait_for
from .test_summer_mode import set_temperatures

WALL = "0B0001"


def in_days(days: float):
    return dt_util.now() + timedelta(days=days)


@pytest.fixture(autouse=True)
def program_running(coordinator):
    for address, temperature in ((KITCHEN, 21.0), (BATH, 22.0), (KIDS, 22.0)):
        coordinator.get_device(address).last_state = {"mode": MODE_AUTO, "desired_temperature": temperature}


async def wait_room(coordinator, address: str) -> None:
    await wait_for(lambda: coordinator._room_vacations[address]["status"] == "confirmed", timeout=5)


async def wait_house(coordinator) -> None:
    await wait_for(
        lambda: all(r["status"] == "confirmed" for r in coordinator._vacation["devices"].values()), timeout=5
    )


async def test_only_the_room_is_lowered_and_comes_back(coordinator, fake_cul) -> None:
    await coordinator.async_start_room_vacation([KIDS], end=in_days(5), temperature=17)
    await wait_room(coordinator, KIDS)
    assert set_temperatures(fake_cul, KIDS) == [(MODE_VACATION, 17.0)]
    assert set_temperatures(fake_cul, KITCHEN) == []
    assert coordinator.get_vacation_status()["active"] is False
    assert coordinator.room_vacation_for(KIDS)["temperature"] == 17.0

    await coordinator.async_end_room_vacation([KIDS])
    await wait_for(lambda: KIDS not in coordinator._room_vacations, timeout=5)
    assert set_temperatures(fake_cul, KIDS)[-1] == (MODE_AUTO, 0.0)


async def test_rooms_have_their_own_temperature_and_end(coordinator, fake_cul) -> None:
    await coordinator.async_start_room_vacation([KIDS], end=in_days(5), temperature=17)
    await coordinator.async_start_room_vacation([BATH], end=in_days(2), temperature=15)
    await wait_room(coordinator, KIDS)
    await wait_room(coordinator, BATH)

    await coordinator.async_end_room_vacation([BATH])
    await wait_for(lambda: BATH not in coordinator._room_vacations, timeout=5)
    assert coordinator.room_vacation_for(KIDS) is not None
    assert set_temperatures(fake_cul, KIDS) == [(MODE_VACATION, 17.0)]


async def test_linked_thermostats_go_along(coordinator, fake_cul) -> None:
    fake_cul.add_device(WALL)
    coordinator._devices[WALL] = KnownDevice(
        address=WALL, device_type=DEVICE_WALL_THERMOSTAT, name="Wand", paired=True, linked_partners=[KIDS]
    )
    await coordinator.async_start_room_vacation([WALL], end=in_days(5), temperature=17)
    await wait_room(coordinator, WALL)
    await wait_room(coordinator, KIDS)
    assert set_temperatures(fake_cul, KIDS) == [(MODE_VACATION, 17.0)]
    assert set_temperatures(fake_cul, KITCHEN) == []


async def test_changing_keeps_the_state_from_before(coordinator, fake_cul) -> None:
    coordinator.get_device(KIDS).last_state = {"mode": MODE_MANUAL, "desired_temperature": 19.0}
    await coordinator.async_start_room_vacation([KIDS], end=in_days(5), temperature=17)
    await wait_room(coordinator, KIDS)
    await coordinator.async_start_room_vacation([KIDS], end=in_days(9), temperature=16)
    await wait_room(coordinator, KIDS)
    assert set_temperatures(fake_cul, KIDS) == [(MODE_VACATION, 17.0), (MODE_VACATION, 16.0)]

    await coordinator.async_end_room_vacation([KIDS])
    await wait_for(lambda: KIDS not in coordinator._room_vacations, timeout=5)
    assert set_temperatures(fake_cul, KIDS)[-1] == (MODE_MANUAL, 19.0)


async def test_planned_end_needs_no_radio_for_the_program(coordinator, fake_cul) -> None:
    await coordinator.async_start_room_vacation([KIDS], end=in_days(5), temperature=17)
    await wait_room(coordinator, KIDS)
    await coordinator.async_end_room_vacation([KIDS], reason="finished")
    await wait_for(lambda: KIDS not in coordinator._room_vacations, timeout=5)
    assert set_temperatures(fake_cul, KIDS) == [(MODE_VACATION, 17.0)]
    assert coordinator.get_device(KIDS).last_state["mode"] == MODE_AUTO


async def test_house_leaves_a_longer_room_vacation_alone(coordinator, fake_cul) -> None:
    await coordinator.async_start_room_vacation([KIDS], end=in_days(9), temperature=17)
    await wait_room(coordinator, KIDS)
    await coordinator.async_start_vacation(temperature=14, end=in_days(3))
    await wait_house(coordinator)
    assert set_temperatures(fake_cul, KITCHEN) == [(MODE_VACATION, 14.0)]
    assert set_temperatures(fake_cul, KIDS) == [(MODE_VACATION, 17.0)]

    # The house is back, the room stays away.
    await coordinator.async_end_vacation()
    await wait_for(lambda: set_temperatures(fake_cul, KITCHEN)[-1] == (MODE_AUTO, 0.0), timeout=5)
    assert coordinator.room_vacation_for(KIDS) is not None
    assert set_temperatures(fake_cul, KIDS) == [(MODE_VACATION, 17.0)]


async def test_house_takes_over_a_shorter_room_vacation(coordinator, fake_cul) -> None:
    coordinator.get_device(KIDS).last_state = {"mode": MODE_MANUAL, "desired_temperature": 19.0}
    await coordinator.async_start_room_vacation([KIDS], end=in_days(2), temperature=17)
    await wait_room(coordinator, KIDS)
    await coordinator.async_start_vacation(temperature=14, end=in_days(9))
    await wait_house(coordinator)
    assert KIDS not in coordinator._room_vacations
    assert KIDS not in coordinator._room_vacation_timers
    assert set_temperatures(fake_cul, KIDS)[-1] == (MODE_VACATION, 14.0)
    assert coordinator._vacation["devices"][KIDS]["prev_temperature"] == 19.0


@pytest.mark.parametrize("reason", ["manual", "finished"])
async def test_room_joins_the_house_that_is_still_away(coordinator, fake_cul, reason) -> None:
    await coordinator.async_start_vacation(temperature=14, end=in_days(5))
    await wait_house(coordinator)
    await coordinator.async_start_room_vacation([KIDS], end=in_days(2), temperature=18)
    await wait_room(coordinator, KIDS)
    assert KIDS not in coordinator._vacation["devices"]

    await coordinator.async_end_room_vacation([KIDS], reason=reason)
    await wait_house(coordinator)
    assert KIDS in coordinator._vacation["devices"]
    assert KIDS not in coordinator._room_vacations
    assert set_temperatures(fake_cul, KIDS)[-1] == (MODE_VACATION, 14.0)
    assert coordinator._vacation["devices"][KIDS]["prev_mode"] == MODE_AUTO


async def test_changed_by_hand_is_no_room_vacation_any_more(coordinator) -> None:
    await coordinator.async_start_room_vacation([KIDS], end=in_days(5), temperature=17)
    await wait_room(coordinator, KIDS)
    coordinator.get_device(KIDS).last_state["mode"] = MODE_AUTO
    assert coordinator.room_vacation_for(KIDS) is None


async def test_end_in_the_past_and_summer_are_refused(coordinator) -> None:
    with pytest.raises(CulMaxError) as err:
        await coordinator.async_start_room_vacation([KIDS], end=in_days(-1), temperature=17)
    assert err.value.key == "vacation_end_past"
    assert coordinator._room_vacations == {}

    await coordinator.async_start_room_vacation([KIDS], end=in_days(5), temperature=17)
    with pytest.raises(CulMaxError) as err:
        await coordinator.async_start_summer()
    assert err.value.key == "room_vacation_blocks_summer"


async def test_stored_and_resumed_after_restart(coordinator, fake_cul) -> None:
    await coordinator.async_start_room_vacation([KIDS], end=in_days(5), temperature=17)
    await wait_room(coordinator, KIDS)
    stored = coordinator._build_storage_data()["room_vacations"][KIDS]
    assert stored["temperature"] == 17.0 and stored["prev_mode"] == MODE_AUTO

    # not confirmed before the restart: sent again
    coordinator._room_vacations[KIDS]["status"] = "pending"
    coordinator._cancel_room_vacation_timer(KIDS)
    coordinator._resume_room_vacations()
    await wait_room(coordinator, KIDS)
    assert KIDS in coordinator._room_vacation_timers
    assert set_temperatures(fake_cul, KIDS) == [(MODE_VACATION, 17.0)] * 2

    # the end passed while Home Assistant was off
    coordinator._room_vacations[KIDS]["device_end"] = in_days(-1).isoformat()
    coordinator._resume_room_vacations()
    await wait_for(lambda: KIDS not in coordinator._room_vacations, timeout=5)
