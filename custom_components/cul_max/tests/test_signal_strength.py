"""Signal strength: culfw appends an RSSI byte to each telegram after "X21"."""

from __future__ import annotations

import pytest

from custom_components.cul_max import protocol
from custom_components.cul_max.coordinator import SIGNAL_SAMPLES

from .conftest import KIDS, wait_for

# ThermostatState of KIDS to the central (as in a real log, address changed)
STATE = "Z0E0402020A00031234560001380526"


@pytest.mark.parametrize(
    ("raw", "dbm"),
    [(0x20, -58.0), (0x00, -74.0), (0xF0, -82.0), (0xC8, -102.0), (0x80, -138.0)],
)
def test_rssi_byte_to_dbm(raw: int, dbm: float) -> None:
    assert protocol.rssi_to_dbm(raw) == dbm


def test_rssi_byte_is_not_part_of_the_payload() -> None:
    plain = protocol.parse_message(STATE)
    with_rssi = protocol.parse_message(STATE + "F0")
    assert plain.rssi is None
    assert with_rssi.rssi == -82.0
    assert with_rssi.payload == plain.payload == bytes.fromhex("01380526")
    assert protocol.decode_thermostat_state(with_rssi) == protocol.decode_thermostat_state(plain)


def test_short_and_long_telegrams_keep_their_payload() -> None:
    """Only exactly one byte more than the length field counts as RSSI."""
    ack = "Z0E04020207BCAF1234560001380526"
    contact = "Z0B0B06300F14171234560012"  # ShutterContactState, 1 byte payload
    for line in (ack, contact):
        plain = protocol.parse_message(line)
        tagged = protocol.parse_message(line + "1C")
        assert tagged.payload == plain.payload
        assert tagged.rssi == -60.0


@pytest.mark.parametrize(
    ("line", "flags"),
    [("2114400", 0x21), ("0014400", 0x00), ("21  900", 0x21), ("V 1.26", None)],
)
def test_report_flags_of_the_credit_answer(line: str, flags: int | None) -> None:
    assert protocol.parse_report_flags(line) == flags


async def test_connect_switches_rssi_reporting_on(coordinator, fake_cul) -> None:
    assert "X21" in fake_cul.control
    assert fake_cul.control.index("X21") < fake_cul.control.index("Zr")


async def test_device_signal_is_the_mean_of_its_last_telegrams(coordinator) -> None:
    device = coordinator.get_device(KIDS)
    assert device.rssi is None
    await coordinator._handle_line(STATE + "20")  # -58
    await coordinator._handle_line(STATE + "F0")  # -82
    assert (device.rssi, device.rssi_last) == (-70.0, -82.0)
    for _ in range(SIGNAL_SAMPLES):
        await coordinator._handle_line(STATE + "00")  # -74
    assert device.rssi == -74.0  # older values have dropped out


async def test_restarted_cul_gets_its_settings_again(coordinator, fake_cul) -> None:
    """culfw forgets X21/Zr/Za after a restart: the credit query notices it."""
    fake_cul.report_flags = 0x00
    fake_cul.control.clear()
    fake_cul.send_line("0014400")
    await wait_for(lambda: "Zr" in fake_cul.control and any(c.startswith("Zw") for c in fake_cul.control))
    assert fake_cul.control[0] == "X21"
    assert fake_cul.report_flags == 0x21

    # not again and again: at most once a minute
    fake_cul.control.clear()
    fake_cul.send_line("0014400")
    await coordinator._handle_line("0014400")
    assert "X21" not in fake_cul.control


async def test_weak_signal_shows_in_the_topology(hass, coordinator) -> None:
    device = coordinator.get_device(KIDS)
    device.rssi = -94.4
    svg = coordinator.render_topology()
    assert "0A0003 · -94 dBm" in svg
    assert "weak signal (-94 dBm)" in svg


def test_topology_ident_line_fits_node() -> None:
    """Address · serial · dBm is squeezed to the node width, short lines are not."""
    from custom_components.cul_max import topology

    long_node = topology.TopologyNode(
        key="0A0003", room="Bad", kind="thermostat", name="T", ident="0A0003 · KEQ0000003 · -94 dBm"
    )
    short_node = topology.TopologyNode(key="0A0004", room="Bad", kind="thermostat", name="T", ident="0A0004")
    svg = topology.render_topology_svg([long_node, short_node], [], title="T")
    assert svg.count(f'textLength="{topology.IDENT_WIDTH}"') == 1
