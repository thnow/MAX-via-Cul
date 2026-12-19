"""Room sensors via virtual wall thermostats: one per room, relinking, fallback."""

from __future__ import annotations

import pytest

from custom_components.cul_max.const import (
    DEVICE_WALL_THERMOSTAT,
    MODE_MANUAL,
    MSG_ADD_LINK_PARTNER,
    MSG_REMOVE_LINK_PARTNER,
    MSG_SET_DISPLAY_ACTUAL_TEMPERATURE,
    MSG_WALL_THERMOSTAT_CONTROL,
)
from custom_components.cul_max.coordinator import KnownDevice
from custom_components.cul_max.errors import CulMaxError
from custom_components.cul_max.select import CulMaxDisplaySelect

from .conftest import BATH, KIDS, KITCHEN, OWN
from .fake_cul import DEVICE_TYPE_WALL_THERMOSTAT

FIRST_WT = f"{OWN + 1:06X}"


@pytest.fixture
def sensors(hass):
    for entity_id, value in (
        ("sensor.kueche", "19.4"),
        ("sensor.bad", "22.1"),
        ("sensor.kinderzimmer", "20.3"),
    ):
        hass.states.async_set(entity_id, value, {"unit_of_measurement": "°C"})


@pytest.fixture
def targets(coordinator):
    """Thermostats in manual mode with known targets (sent along by the WT)."""
    for address, target in ((KITCHEN, 19.0), (BATH, 22.0), (KIDS, 20.0)):
        coordinator.get_device(address).last_state = {
            "mode": MODE_MANUAL,
            "desired_temperature": target,
        }


def wt_of(coordinator, address: str) -> str:
    return coordinator.get_device(address).wall_thermostat_address


def wall_thermostat_controls(fake_cul, address: str) -> list:
    return [p for p in fake_cul.on_air_to(address) if p.msg_type == MSG_WALL_THERMOSTAT_CONTROL]


async def test_each_room_gets_its_own_wall_thermostat(coordinator, fake_cul, sensors, targets) -> None:
    """The kitchen bug of 0.6.2: a shared WT made rooms take over targets."""
    await coordinator.async_set_external_temperature_sensor(KITCHEN, "sensor.kueche")
    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.bad")

    assert wt_of(coordinator, KITCHEN) == FIRST_WT
    assert wt_of(coordinator, BATH) not in ("", FIRST_WT)
    assert fake_cul.devices[KITCHEN].wall_thermostats == [FIRST_WT]
    assert fake_cul.devices[BATH].wall_thermostats == [wt_of(coordinator, BATH)]

    # Each room's temperature goes out from its own WT, with its own target.
    kitchen = wall_thermostat_controls(fake_cul, KITCHEN)
    bath = wall_thermostat_controls(fake_cul, BATH)
    assert kitchen and bath
    assert {p.src for p in kitchen} == {FIRST_WT}
    assert {p.src for p in bath} == {wt_of(coordinator, BATH)}


async def test_same_sensor_shares_one_wall_thermostat(coordinator, fake_cul, sensors, targets) -> None:
    """Two radiators in one room with one thermometer: one WT for both."""
    await coordinator.async_set_external_temperature_sensor(KITCHEN, "sensor.kueche")
    await coordinator.async_set_external_temperature_sensor(KIDS, "sensor.kueche")

    assert wt_of(coordinator, KIDS) == wt_of(coordinator, KITCHEN) == FIRST_WT
    assert fake_cul.devices[KIDS].wall_thermostats == [FIRST_WT]


async def test_new_wall_thermostats_are_unique(coordinator, sensors, targets) -> None:
    for address, sensor in ((KITCHEN, "sensor.kueche"), (BATH, "sensor.bad"), (KIDS, "sensor.kinderzimmer")):
        await coordinator.async_set_external_temperature_sensor(address, sensor)

    addresses = {wt_of(coordinator, a) for a in (KITCHEN, BATH, KIDS)}
    assert len(addresses) == 3
    assert coordinator._wall_thermostat_addresses() == {int(a, 16) for a in addresses}
    assert coordinator.get_next_virtual_address() not in addresses


async def test_switching_sensor_relinks_remove_first(coordinator, fake_cul, sensors, targets) -> None:
    """A thermostat takes only one WT: the old link must go before the new one."""
    await coordinator.async_set_external_temperature_sensor(KITCHEN, "sensor.kueche")
    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.bad")
    old = wt_of(coordinator, BATH)
    sent_before = len(fake_cul.on_air_to(BATH))

    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.kueche")

    assert wt_of(coordinator, BATH) == FIRST_WT
    assert fake_cul.devices[BATH].wall_thermostats == [FIRST_WT]
    link_packets = [
        p.msg_type
        for p in fake_cul.on_air_to(BATH)[sent_before:]
        if p.msg_type in (MSG_ADD_LINK_PARTNER, MSG_REMOVE_LINK_PARTNER)
    ]
    assert link_packets == [MSG_REMOVE_LINK_PARTNER, MSG_ADD_LINK_PARTNER]
    assert old != FIRST_WT


async def test_rejected_relink_restores_old_link(coordinator, fake_cul, sensors, targets) -> None:
    """If the thermostat refuses the new WT (0x81) it keeps the old one."""
    await coordinator.async_set_external_temperature_sensor(KITCHEN, "sensor.kueche")
    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.bad")
    old = wt_of(coordinator, BATH)
    thermostat = fake_cul.devices[BATH]
    # A WT link the integration does not know about (e.g. from an old Cube)
    # blocks any further wall thermostat.
    real_apply = thermostat._apply

    def refuse_new_link(packet):
        if packet.msg_type == MSG_ADD_LINK_PARTNER and packet.raw[22:28].upper() != old:
            return False
        return real_apply(packet)

    thermostat._apply = refuse_new_link

    with pytest.raises(ValueError) as rejected:
        await coordinator.async_set_external_temperature_sensor(BATH, "sensor.kueche")
    assert rejected.value.key == "wall_thermostat_link_rejected"

    assert wt_of(coordinator, BATH) == old
    assert coordinator.get_device(BATH).external_sensor == "sensor.bad"
    assert thermostat.wall_thermostats == [old]


async def test_removing_sensor_unlinks(coordinator, fake_cul, sensors, targets) -> None:
    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.bad")

    await coordinator.async_set_external_temperature_sensor(BATH, None)

    assert fake_cul.devices[BATH].wall_thermostats == []
    assert wt_of(coordinator, BATH) == ""
    assert coordinator.get_device(BATH).external_sensor == ""


async def test_shared_legacy_setup_is_separated(coordinator, fake_cul, sensors, targets) -> None:
    """Setups from 0.6.2: all rooms on one WT. The biggest group keeps it."""
    legacy = {KITCHEN: "sensor.kueche", KIDS: "sensor.kueche", BATH: "sensor.bad"}
    for address, sensor in legacy.items():
        device = coordinator.get_device(address)
        device.external_sensor = sensor
        device.wall_thermostat_address = ""  # 0.6.2 stored none: own address + 1
        fake_cul.devices[address].links[FIRST_WT] = DEVICE_TYPE_WALL_THERMOSTAT

    await coordinator._separate_wall_thermostats()

    assert wt_of(coordinator, KITCHEN) in ("", FIRST_WT)
    assert wt_of(coordinator, KIDS) in ("", FIRST_WT)
    bath_wt = wt_of(coordinator, BATH)
    assert bath_wt not in ("", FIRST_WT)
    assert fake_cul.devices[KITCHEN].wall_thermostats == [FIRST_WT]
    assert fake_cul.devices[KIDS].wall_thermostats == [FIRST_WT]
    assert fake_cul.devices[BATH].wall_thermostats == [bath_wt]
    # the bathroom's temperature now comes from its own WT
    assert wall_thermostat_controls(fake_cul, BATH)[-1].src == bath_wt


async def test_separation_is_idempotent(coordinator, fake_cul, sensors, targets) -> None:
    """Already separated rooms cause no radio traffic on the next start."""
    await coordinator.async_set_external_temperature_sensor(KITCHEN, "sensor.kueche")
    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.bad")
    sent = len(fake_cul.on_air)

    await coordinator._separate_wall_thermostats()

    assert len(fake_cul.on_air) == sent


async def test_unreachable_thermostat_keeps_shared_link(coordinator, fake_cul, sensors, targets) -> None:
    """Separation fails for an unreachable radiator: nothing is lost, retried next start."""
    for address, sensor in ((KITCHEN, "sensor.kueche"), (BATH, "sensor.bad")):
        device = coordinator.get_device(address)
        device.external_sensor = sensor
        fake_cul.devices[address].links[FIRST_WT] = DEVICE_TYPE_WALL_THERMOSTAT
    fake_cul.devices[BATH].silent = True

    await coordinator._separate_wall_thermostats()

    assert wt_of(coordinator, BATH) in ("", FIRST_WT)
    assert fake_cul.devices[BATH].wall_thermostats == [FIRST_WT]


def sent_temperatures(fake_cul, address: str) -> list[float]:
    """Room temperatures a thermostat was sent (9 bits, in tenths)."""
    out = []
    for packet in wall_thermostat_controls(fake_cul, address):
        payload = bytes.fromhex(packet.raw[22:])
        out.append((((payload[0] & 0x80) << 1) | payload[1]) / 10)
    return out


async def test_sharp_drop_goes_out_in_steps(hass, coordinator, fake_cul, sensors, targets) -> None:
    """A thermostat would take a sharp drop for an open window."""
    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.bad")
    for value in ("19.6", "19.6", "19.6", "23.0"):
        hass.states.async_set("sensor.bad", value, {"unit_of_measurement": "°C"})
        await hass.async_block_till_done()
        coordinator._ext_last[BATH]["at"] -= 3600
        await coordinator._external_temperature_tick(BATH, reason="test")
    # down in steps of 1 °C at most, up at once
    assert sent_temperatures(fake_cul, BATH) == [22.1, 21.1, 20.1, 19.6, 23.0]


async def test_unconfirmed_step_is_repeated(hass, coordinator, fake_cul, sensors, targets) -> None:
    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.bad")
    hass.states.async_set("sensor.bad", "18.0", {"unit_of_measurement": "°C"})
    await hass.async_block_till_done()
    fake_cul.devices[BATH].silent = True
    for silent in (True, False):
        fake_cul.devices[BATH].silent = silent
        coordinator._ext_last[BATH]["at"] -= 3600
        await coordinator._external_temperature_tick(BATH, reason="test")
    assert set(sent_temperatures(fake_cul, BATH)[1:]) == {21.1}


async def test_lost_answer_to_link_removal_counts_as_done(coordinator, fake_cul, sensors, targets) -> None:
    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.bad")
    fake_cul.devices[BATH].lose_acks = 1

    await coordinator.async_set_external_temperature_sensor(BATH, None)

    removals = [p for p in fake_cul.on_air_to(BATH) if p.msg_type == MSG_REMOVE_LINK_PARTNER]
    assert len(removals) == 2
    assert wt_of(coordinator, BATH) == ""


async def test_link_removal_refused_at_once_is_an_error(coordinator, fake_cul, sensors, targets) -> None:
    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.bad")
    fake_cul.devices[BATH].nack = True
    with pytest.raises(ConnectionError):
        await coordinator.async_set_external_temperature_sensor(BATH, None)
    assert coordinator.get_device(BATH).external_sensor == "sensor.bad"


async def test_display_of_a_wall_thermostat(coordinator, fake_cul) -> None:
    wall = "0B0001"
    fake_cul.add_device(wall)
    device = coordinator._devices[wall] = KnownDevice(
        address=wall, device_type=DEVICE_WALL_THERMOSTAT, name="Wand", paired=True
    )
    select = CulMaxDisplaySelect(coordinator, device)
    assert select.current_option is None
    await select.async_select_option("actual")
    assert select.current_option == "actual"
    await select.async_select_option("target")
    assert select.current_option == "target"
    sent = [p.raw[22:] for p in fake_cul.on_air_to(wall) if p.msg_type == MSG_SET_DISPLAY_ACTUAL_TEMPERATURE]
    assert sent == ["04", "00"]

    # messages without the setting do not make it unknown
    await coordinator._merge_thermostat_state(
        wall, {"mode": MODE_MANUAL, "display_actual_temperature": None}, keep_missing_measurement=True
    )
    assert select.current_option == "target"

    with pytest.raises(CulMaxError) as err:
        await coordinator.async_set_display_actual_temperature(BATH, True)
    assert err.value.key == "no_display_setting"


async def test_dead_thermostat_does_not_eat_the_budget(hass, coordinator, fake_cul, sensors, targets, caplog) -> None:
    """Room temperature to a thermostat that does not answer: braked, and quiet."""
    import logging

    from custom_components.cul_max.coordinator import UNREACHABLE_AFTER_FAILURES

    fake_cul.credit = 99_999  # the budget is not what this test is about
    await coordinator.async_set_external_temperature_sensor(BATH, "sensor.bad")
    fake_cul.devices[BATH].silent = True

    async def tick() -> None:
        coordinator._ext_last[BATH]["at"] -= 3600  # the next send is due
        await coordinator._external_temperature_tick(BATH, reason="test")

    for _ in range(UNREACHABLE_AFTER_FAILURES):
        await tick()
    assert coordinator.is_device_unreachable(BATH)
    sent = len(wall_thermostat_controls(fake_cul, BATH))

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="custom_components.cul_max.coordinator"):
        for _ in range(60):  # an hour of one-minute retries
            await tick()
    assert len(wall_thermostat_controls(fake_cul, BATH)) == sent
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    coordinator._unreachable[BATH].next_probe_at = 0.0  # probe due
    await tick()
    assert len(wall_thermostat_controls(fake_cul, BATH)) == sent + 1

    # back again: the next answer lifts the brake, the value goes out normally
    fake_cul.devices[BATH].silent = False
    coordinator._unreachable[BATH].next_probe_at = 0.0
    await tick()
    assert not coordinator.is_device_unreachable(BATH)
    assert coordinator._ext_last[BATH]["confirmed"]


def sent_targets(fake_cul, address: str) -> list[float]:
    """Targets a thermostat was sent along with the room temperature."""
    return [(bytes.fromhex(p.raw[22:])[0] & 0x7F) / 2 for p in wall_thermostat_controls(fake_cul, address)]


@pytest.fixture
def window(coordinator, fake_cul):
    """One window contact linked to two radiators that share a room sensor (#13)."""
    from custom_components.cul_max.const import DEVICE_SHUTTER_CONTACT

    fake_cul.credit = 99_999  # the budget is not what these tests are about

    contact = "0F0001"
    coordinator._devices[contact] = KnownDevice(
        address=contact, device_type=DEVICE_SHUTTER_CONTACT, name="Fenster", paired=True,
        linked_partners=[KITCHEN, KIDS], last_state={"is_open": False},
    )
    for address in (KITCHEN, KIDS):
        device = coordinator.get_device(address)
        device.linked_partners = [contact]
        device.window_open_temperature = 12.0
        device.config_known = ["window_open_temperature"]
    return coordinator.get_device(contact)


async def test_open_window_is_not_ended_by_the_room_temperature(
    hass, coordinator, fake_cul, sensors, targets, window
) -> None:
    """A real WT sends the window-open temperature while the window is open."""
    from datetime import UTC, datetime, timedelta

    await coordinator.async_set_external_temperature_sensor(KITCHEN, "sensor.kueche")
    await coordinator.async_set_external_temperature_sensor(KIDS, "sensor.kueche")

    async def tick(address: str) -> None:
        coordinator._ext_last[address]["at"] -= 3600
        await coordinator._external_temperature_tick(address, reason="test")

    assert sent_targets(fake_cul, KITCHEN)[-1] == 19.0

    # window opens; the thermostats lower to their window-open temperature
    window.last_state = {"is_open": True}
    for address in (KITCHEN, KIDS):
        state = coordinator.get_device(address).last_state
        state["desired_temperature"] = 12.0
        await tick(address)
    assert sent_targets(fake_cul, KITCHEN)[-1] == 12.0
    assert sent_targets(fake_cul, KIDS)[-1] == 12.0
    await tick(KITCHEN)  # heartbeat while open: still the window-open temperature
    assert sent_targets(fake_cul, KITCHEN)[-1] == 12.0

    # window closes; the thermostats' last report still says 12
    window.last_state = {"is_open": False}
    for address in (KITCHEN, KIDS):
        coordinator.get_device(address).last_seen = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    await tick(KITCHEN)
    await tick(KIDS)
    assert sent_targets(fake_cul, KITCHEN)[-1] == 19.0  # the target from before
    assert sent_targets(fake_cul, KIDS)[-1] == 20.0

    # after the thermostat reported again its own target counts again
    kitchen = coordinator.get_device(KITCHEN)
    kitchen.last_state["desired_temperature"] = 21.0
    kitchen.last_seen = (datetime.now(UTC) + timedelta(seconds=1)).isoformat()
    await tick(KITCHEN)
    assert sent_targets(fake_cul, KITCHEN)[-1] == 21.0
    assert KITCHEN not in coordinator._ext_window


async def test_unknown_window_temperature_sends_nothing_while_open(
    hass, coordinator, fake_cul, sensors, targets, window
) -> None:
    await coordinator.async_set_external_temperature_sensor(KITCHEN, "sensor.kueche")
    coordinator.get_device(KITCHEN).config_known = []
    window.last_state = {"is_open": True}
    sent = len(wall_thermostat_controls(fake_cul, KITCHEN))
    coordinator._ext_last[KITCHEN]["at"] -= 3600
    await coordinator._external_temperature_tick(KITCHEN, reason="test")
    assert len(wall_thermostat_controls(fake_cul, KITCHEN)) == sent
