"""Diagnostic sensors of a MAX! device.

(Named so that it is collected before test_protocol.py, which replaces
homeassistant.const with a stub while it is imported.)
"""

from __future__ import annotations

from custom_components.cul_max.sensor import (
    CulMaxCommunicationStatusSensor,
    CulMaxSignalStrengthSensor,
    _build_diagnostic_entities,
)

from .conftest import KIDS


async def test_signal_strength_sensor(coordinator) -> None:
    device = coordinator.get_device(KIDS)
    sensor = CulMaxSignalStrengthSensor(coordinator, device)
    assert sensor.native_value is None  # nothing received yet

    await coordinator._handle_line("Z0E0402020A00031234560001380526F0")  # -82 dBm
    assert sensor.native_value == -82.0
    assert sensor.extra_state_attributes == {"last_telegram": -82.0}
    assert sensor.native_unit_of_measurement == "dBm"


async def test_virtual_devices_have_no_signal_sensor(coordinator) -> None:
    device = coordinator.get_device(KIDS)
    assert any(isinstance(e, CulMaxSignalStrengthSensor) for e in _build_diagnostic_entities(coordinator, device))
    device.is_virtual = True
    assert not any(isinstance(e, CulMaxSignalStrengthSensor) for e in _build_diagnostic_entities(coordinator, device))


async def test_communication_sensor_shows_a_braked_device(coordinator, fake_cul, monkeypatch) -> None:
    from custom_components.cul_max import coordinator as coord_mod

    monkeypatch.setattr(coord_mod, "TIME_INFORMATION_ACK_TIMEOUT", 0.1)
    fake_cul.credit = 99_999
    device = coordinator.get_device(KIDS)
    sensor = CulMaxCommunicationStatusSensor(coordinator, device)
    assert "unreachable" in sensor.options
    fake_cul.devices[KIDS].silent = True
    for _ in range(coord_mod.UNREACHABLE_AFTER_FAILURES):
        try:
            await coordinator.async_send_time_information(KIDS, background=True)
        except ConnectionError:
            pass
    sensor._sync_from_device()
    assert sensor.native_value == "unreachable"
    assert sensor.extra_state_attributes["unreachable_since"]

    await coordinator._handle_line("Z0E0402020A00031234560001380526F0")  # heard again
    sensor._sync_from_device()
    assert sensor.native_value != "unreachable"
    assert sensor.extra_state_attributes["unreachable_since"] is None
