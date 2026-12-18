"""Background brake: a device that does not answer cannot eat the send budget."""

from __future__ import annotations

import logging

import pytest

from custom_components.cul_max import coordinator as coord_mod
from custom_components.cul_max.coordinator import (
    UNREACHABLE_AFTER_FAILURES,
    UNREACHABLE_PROBE_DELAY_MAX,
    UNREACHABLE_PROBE_DELAY_MIN,
    DeviceUnreachableError,
    PendingClimateCommand,
)

from .conftest import BATH, KIDS, KITCHEN

MSG_TIME_INFORMATION = 0x03
LOGGER = "custom_components.cul_max.coordinator"


@pytest.fixture(autouse=True)
def fast_time_sync(monkeypatch, fake_cul):
    monkeypatch.setattr(coord_mod, "TIME_INFORMATION_ACK_TIMEOUT", 0.1)
    fake_cul.credit = 99_999  # budget is not what these tests are about


def ack_line(address: str, counter: int = 0x40) -> str:
    body = f"{counter:02X}0202{address}12345600 01".replace(" ", "")
    return f"Z{len(body) // 2:02X}{body}"


async def background_sync(coordinator, address: str = KIDS) -> None:
    await coordinator.async_send_time_information(address, background=True)


async def make_unreachable(coordinator, fake_cul, address: str = KIDS) -> None:
    fake_cul.devices[address].silent = True
    for _ in range(UNREACHABLE_AFTER_FAILURES):
        with pytest.raises(ConnectionError):
            await background_sync(coordinator, address)
    assert coordinator.is_device_unreachable(address)


def open_probe_window(coordinator, address: str = KIDS) -> None:
    coordinator._unreachable[address].next_probe_at = 0.0


async def test_brake_after_several_unanswered_commands(coordinator, fake_cul, caplog) -> None:
    fake_cul.devices[KIDS].silent = True
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        for n in range(1, UNREACHABLE_AFTER_FAILURES):
            with pytest.raises(ConnectionError):
                await background_sync(coordinator)
            assert not coordinator.is_device_unreachable(KIDS), n
        with pytest.raises(ConnectionError):
            await background_sync(coordinator)
    assert coordinator.is_device_unreachable(KIDS)
    assert coordinator.device_unreachable_since(KIDS)
    # every command went out in full before the brake: 1 + 2 repeats each
    assert len(fake_cul.on_air_to(KIDS)) == 3 * UNREACHABLE_AFTER_FAILURES
    braked = [r for r in caplog.records if "background traffic to it is braked" in r.getMessage()]
    assert len(braked) == 1
    # the other devices are not affected
    assert not coordinator.is_device_unreachable(BATH)
    await background_sync(coordinator, BATH)


async def test_braked_background_command_is_not_sent(coordinator, fake_cul) -> None:
    await make_unreachable(coordinator, fake_cul)
    sent = len(fake_cul.on_air)
    with pytest.raises(DeviceUnreachableError):
        await background_sync(coordinator)
    assert len(fake_cul.on_air) == sent


async def test_probe_is_one_send_without_repeats_at_growing_intervals(coordinator, fake_cul) -> None:
    await make_unreachable(coordinator, fake_cul)
    state = coordinator._unreachable[KIDS]
    assert state.probe_delay == UNREACHABLE_PROBE_DELAY_MIN

    delays = []
    for _ in range(6):
        open_probe_window(coordinator)
        sent = len(fake_cul.on_air_to(KIDS))
        with pytest.raises(ConnectionError):
            await background_sync(coordinator)
        assert len(fake_cul.on_air_to(KIDS)) == sent + 1
        delays.append(state.probe_delay)
        # until the next probe is due nothing goes out
        with pytest.raises(DeviceUnreachableError):
            await background_sync(coordinator)
        assert len(fake_cul.on_air_to(KIDS)) == sent + 1
    assert delays == [240.0, 480.0, 960.0, 1800.0, 1800.0, 1800.0]
    assert max(delays) == UNREACHABLE_PROBE_DELAY_MAX


async def test_user_commands_are_never_braked(coordinator, fake_cul) -> None:
    await make_unreachable(coordinator, fake_cul)
    sent = len(fake_cul.on_air_to(KIDS))
    with pytest.raises(ConnectionError) as err:
        await coordinator.async_send_time_information(KIDS)  # e.g. the sync_time action
    assert not isinstance(err.value, DeviceUnreachableError)
    assert len(fake_cul.on_air_to(KIDS)) == sent + 3  # with all repeats


async def test_answer_to_a_user_command_lifts_the_brake(coordinator, fake_cul, caplog) -> None:
    await make_unreachable(coordinator, fake_cul)
    fake_cul.devices[KIDS].silent = False
    with caplog.at_level(logging.INFO, logger=LOGGER):
        await coordinator.async_send_time_information(KIDS)
    assert not coordinator.is_device_unreachable(KIDS)
    assert any("answers again" in r.getMessage() for r in caplog.records)
    sent = len(fake_cul.on_air_to(KIDS))
    await background_sync(coordinator)
    assert len(fake_cul.on_air_to(KIDS)) == sent + 1


async def test_any_telegram_from_the_device_lifts_the_brake(coordinator, fake_cul) -> None:
    await make_unreachable(coordinator, fake_cul)
    await coordinator._handle_line(ack_line(KIDS))
    assert not coordinator.is_device_unreachable(KIDS)
    assert KIDS not in coordinator._unreachable


async def test_a_nack_is_an_answer(coordinator, fake_cul) -> None:
    await make_unreachable(coordinator, fake_cul)
    device = fake_cul.devices[KIDS]
    device.silent = False
    device.nack = True
    open_probe_window(coordinator)
    with pytest.raises(ConnectionError):
        await background_sync(coordinator)
    assert not coordinator.is_device_unreachable(KIDS)


async def test_failures_must_be_in_a_row(coordinator, fake_cul) -> None:
    device = fake_cul.devices[KIDS]
    for _ in range(3):
        device.silent = True
        for _ in range(UNREACHABLE_AFTER_FAILURES - 1):
            with pytest.raises(ConnectionError):
                await background_sync(coordinator)
        device.silent = False
        await background_sync(coordinator)  # answered: the count starts again
    assert not coordinator.is_device_unreachable(KIDS)


async def test_lovf_is_not_counted_as_no_answer(coordinator, fake_cul) -> None:
    """A packet the CUL dropped never reached the device: not its fault."""
    for _ in range(UNREACHABLE_AFTER_FAILURES + 1):
        fake_cul.lovf_next = 1
        await background_sync(coordinator)
    assert KIDS not in coordinator._unreachable or coordinator._unreachable[KIDS].failures == 0


async def test_brake_follows_the_answering_device_of_a_virtual_contact(coordinator, fake_cul) -> None:
    """A virtual contact's state is ACKed by its thermostat: that one is braked."""
    contact = "A00001"
    await coordinator.async_create_virtual_shutter_contact(contact, "Fenster", 1)
    coordinator.get_device(contact).linked_partners = [KIDS]
    coordinator.get_device(KIDS).linked_partners = [contact]
    await make_unreachable(coordinator, fake_cul)

    sent = len(fake_cul.on_air_to(KIDS))
    confirmed = await coordinator._deliver_virtual_contact_state(
        coordinator.get_device(contact), True, reason="refresh", background=True
    )
    assert confirmed is False
    assert len(fake_cul.on_air_to(KIDS)) == sent
    assert not coordinator.is_device_unreachable(contact)


async def test_background_week_profile_retry_is_braked_user_save_is_not(coordinator, fake_cul) -> None:
    await make_unreachable(coordinator, fake_cul)
    command = PendingClimateCommand(
        op="config_week_profile", description="Week profile Monday part 1", day=2, part=0,
        chunk_hex="4049" * 7,
    )
    sent = len(fake_cul.on_air_to(KIDS))
    with pytest.raises(DeviceUnreachableError):
        await coordinator._send_climate_pending_command(KIDS, command, trigger="background_retry")
    assert len(fake_cul.on_air_to(KIDS)) == sent
    with pytest.raises(ConnectionError) as err:
        await coordinator._send_climate_pending_command(KIDS, command, trigger="save_week_profile")
    assert not isinstance(err.value, DeviceUnreachableError)
    assert len(fake_cul.on_air_to(KIDS)) > sent


async def test_periodic_time_sync_to_a_braked_device_stays_quiet(coordinator, fake_cul, caplog) -> None:
    await make_unreachable(coordinator, fake_cul)
    for address in (KITCHEN, BATH):
        coordinator.get_device(address).time_slot = 99  # not due
    device = coordinator.get_device(KIDS)
    from datetime import datetime

    device.time_slot = datetime.now().astimezone().hour % 12
    device.last_time_sync_at = ""
    sent = len(fake_cul.on_air)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        await coordinator._run_periodic_time_sync()
    assert len(fake_cul.on_air) == sent
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_topology_shows_the_braked_device(coordinator, fake_cul) -> None:
    await make_unreachable(coordinator, fake_cul)
    svg = coordinator.render_topology()
    assert "not answering" in svg


def test_budget_of_a_dead_device_per_hour() -> None:
    """Probes in the first hour after the brake, and per hour later on."""
    t, delay, probes_first_hour = 0.0, UNREACHABLE_PROBE_DELAY_MIN, 0
    while True:
        t += delay
        if t > 3600:
            break
        probes_first_hour += 1
        delay = min(UNREACHABLE_PROBE_DELAY_MAX, delay * 2)
    assert probes_first_hour <= 5
    assert 3600 / UNREACHABLE_PROBE_DELAY_MAX == 2  # later: two single sends per hour
