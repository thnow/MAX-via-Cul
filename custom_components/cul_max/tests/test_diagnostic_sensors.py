"""Diagnostic sensors of a MAX! device.

(Named so that it is collected before test_protocol.py, which replaces
homeassistant.const with a stub while it is imported.)
"""

from __future__ import annotations

from custom_components.cul_max.sensor import CulMaxSignalStrengthSensor, _build_diagnostic_entities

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
