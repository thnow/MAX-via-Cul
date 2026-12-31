"""Overlapping telegrams that culfw reports as one line (real log lines)."""

from __future__ import annotations

import pytest

from custom_components.cul_max import coordinator as coord_mod
from custom_components.cul_max.const import DEVICE_SHUTTER_CONTACT, DEVICE_WALL_THERMOSTAT, MODE_AUTO
from custom_components.cul_max.coordinator import KnownDevice
from custom_components.cul_max.protocol import telegram_fault

from .conftest import BATH, KIDS, KITCHEN, wait_for

WALL = "02B6DA"
MSG_SET_TEMPERATURE = 0x40

# The two that changed the group of a wall thermostat (to 14 and to 2).
GROUP_14 = "Z0C74044202B6DA06434E0E8A0202"
GROUP_2 = "Z0C91044202B6DA060EB002020ADD"
BROKEN = [
    GROUP_14,
    GROUP_2,
    "Z0F00046006432C0000000E2602020AD591",  # state continues with an ACK
    "Z1D911234570001380F260D8A0E8A02020AD5911234570001380F260E8B8B00",
    "Z123457000138072614840EB002020ADD54123457",
    "Z0C15851B044202B6DA06432C002A",  # shifted by two bytes
    "Z013807",
    "Z0001",
    "Z05834507404F00",
    "Z0CB304115002020E8703A0000200",  # too short for temperature settings
    "Z0ADD54123457000138072614",  # too short for valve settings
]
# Shifted: the sender does not exist, a known address stands in the wrong place.
SHIFTED = [
    "Z0B0E3C02020AD5911234570001",
    "Z0F8C0E4002020AD5911234570001381126",
    "Z0E8402020711CD02020E8703A0000200",
    "Z0E2C8A0102020AD59112345700013808",
    "Z0F1E8B000460070BC30000000038002400",
    "Z0A0E3C02020AD59112345700",
]
KNOWN = {0x123456, 0x123457, 0x0AD591, 0x0E8703, 0x070BC3, 0x07404F, 0x058345}
INTACT = [
    "Z0CC6044205834507404F0018C12A",
    "Z0EC6020207404F058345000138001821",
    "Z0F000460070BC30000000038232A00C22C",
    "Z0F3D04700583450000000018042A00C22A",
    "Z0B3F0630049A37058345001222",
    "Z0B3E0002123456049A37000000",  # auto-ACK of culfw
    "Z110102020E8703A0000200013A0024039B2412",
    "Z0B69044012345602B6DA002A",
]


@pytest.fixture
def wall(coordinator):
    device = KnownDevice(address=WALL, device_type=DEVICE_WALL_THERMOSTAT, name="Wohnzimmer", paired=True)
    coordinator._devices[WALL] = device
    return device


@pytest.mark.parametrize("line", BROKEN)
def test_broken_telegrams_are_recognised(line: str) -> None:
    assert telegram_fault(line) is not None


@pytest.mark.parametrize("line", INTACT)
def test_intact_telegrams_pass(line: str) -> None:
    assert telegram_fault(line) is None


@pytest.mark.parametrize("line", SHIFTED)
def test_shifted_telegrams_are_recognised(line: str) -> None:
    assert telegram_fault(line) is None  # not visible without our addresses
    assert telegram_fault(line, KNOWN) == "address in the wrong place"


@pytest.mark.parametrize(
    "line",
    [
        *INTACT,
        "Z1700000007BCAF123456001801FF4B45513031343432343132",  # an unknown device wants to pair
        "Z0C010442AAAAAA0AD5910024C8",  # a neighbour's central talks to our device
        "Z0B010630BBBBBBCCCCCC0010",  # a neighbour's window contact
    ],
)
def test_unknown_senders_are_not_broken(line: str) -> None:
    assert telegram_fault(line, KNOWN) is None


async def test_shifted_telegram_is_counted(coordinator) -> None:
    coordinator._devices["0AD591"] = KnownDevice(
        address="0AD591", device_type=DEVICE_WALL_THERMOSTAT, name="Küche", paired=True
    )
    await coordinator._handle_line(SHIFTED[0])
    assert coordinator.get_cul_credit_status()["broken_telegrams"] == 1


def test_error_lines_are_not_telegrams() -> None:
    assert telegram_fault("ZERR10D") is None


@pytest.mark.parametrize("line", [GROUP_14, GROUP_2])
async def test_broken_telegram_changes_nothing(coordinator, wall, line: str) -> None:
    await coordinator._handle_line("Z0CC6044202B6DA06434E0024C12A")
    assert wall.last_state["desired_temperature"] == 18.0
    before = (wall.group_id, dict(wall.last_state), wall.last_seen, wall.rssi_last)
    await coordinator._handle_line(line)
    assert (wall.group_id, dict(wall.last_state), wall.last_seen, wall.rssi_last) == before
    assert coordinator.get_cul_credit_status()["broken_telegrams"] == 1


async def test_group_is_never_learned_from_the_radio(coordinator, wall) -> None:
    wall.group_id = 4
    await coordinator._handle_line("Z0CC6044202B6DA06434E0224C12A")  # intact, group 2
    assert wall.group_id == 4


async def test_receiver_is_reset_once_per_burst(coordinator, fake_cul, monkeypatch) -> None:
    start = fake_cul.control.count("Zr")
    await coordinator._handle_line(GROUP_2)
    assert coordinator.get_cul_credit_status()["receiver_resets"] == 0  # one alone: interference
    for _ in range(5):
        await coordinator._handle_line(GROUP_2)
    await wait_for(lambda: fake_cul.control.count("Zr") == start + 1)
    status = coordinator.get_cul_credit_status()
    assert status["receiver_resets"] == 1
    assert status["broken_telegrams"] == 6
    # still broken after the pause: try again
    monkeypatch.setattr(coord_mod, "RECEIVER_RESET_INTERVAL", 0.0)
    await coordinator._handle_line(GROUP_2)
    await wait_for(lambda: fake_cul.control.count("Zr") == start + 2)


async def test_rare_broken_telegrams_do_not_reset(coordinator, monkeypatch) -> None:
    monkeypatch.setattr(coord_mod, "RECEIVER_FAULT_WINDOW", -1.0)
    for _ in range(4):
        await coordinator._handle_line(GROUP_2)
    assert coordinator.get_cul_credit_status()["receiver_resets"] == 0


async def sent_header(coordinator, fake_cul, address: str) -> tuple[str, str]:
    """(flags, group) of the SetTemperature sent to a device."""
    await coordinator.async_set_temperature(address, 21.0, mode=MODE_AUTO)
    raw = [p for p in fake_cul.on_air_to(address) if p.msg_type == MSG_SET_TEMPERATURE][-1].raw
    return raw[4:6], raw[20:22]


async def test_group_nobody_shares_is_not_sent(coordinator, fake_cul) -> None:
    """A wrong group stored by an older version must not reach another room."""
    coordinator.get_device(KITCHEN).group_id = 2
    # a (virtual) window contact in the same group does not count
    coordinator._devices["A00000"] = KnownDevice(
        address="A00000", name="Virtuell", device_type=DEVICE_SHUTTER_CONTACT, group_id=2, is_virtual=True
    )
    assert await sent_header(coordinator, fake_cul, KITCHEN) == ("00", "00")


async def test_shared_group_is_still_sent(coordinator, fake_cul) -> None:
    coordinator.get_device(BATH).group_id = 4
    coordinator.get_device(KIDS).group_id = 4
    assert await sent_header(coordinator, fake_cul, BATH) == ("04", "04")
