"""Config number entities (imports HA modules: must run before test_protocol.py stubs them)."""

from __future__ import annotations

from custom_components.cul_max.const import DEVICE_WALL_THERMOSTAT
from custom_components.cul_max.coordinator import KnownDevice
from custom_components.cul_max.number import NUMBER_TYPES, _descriptions

from .conftest import KIDS


def test_measurement_offset_is_a_difference_for_all_thermostats() -> None:
    description = next(d for d in NUMBER_TYPES if d.key == "measurement_offset")
    # No temperature device class: HA would convert the difference like an
    # absolute value (+1 °C -> 33.8 °F).
    assert description.device_class is None
    assert (description.native_min_value, description.native_max_value, description.native_step) == (-3.5, 3.5, 0.5)
    wall = KnownDevice(address=KIDS, device_type=DEVICE_WALL_THERMOSTAT, name="Wand")
    assert description in _descriptions(wall)
