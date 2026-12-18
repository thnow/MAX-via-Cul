"""Configuration number entities for MAX! thermostat parameters."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .errors import ha_error
from . import CulMaxConfigEntry
from .const import (
    CLIMATE_DEVICE_TYPES,
    DEVICE_WALL_THERMOSTAT,
    DOMAIN,
)
from .coordinator import CulMaxCoordinator, KnownDevice
from .protocol import MaxMessage


@dataclass(frozen=True, kw_only=True)
class CulMaxNumberDescription(NumberEntityDescription):
    """Describes one MAX! config number entity."""

    # valve settings: only radiator thermostats have a valve
    radiator_only: bool = False


# Devices cannot report these values: an entity shows "unknown" until the
# value was written by this integration or entered here.
NUMBER_TYPES: tuple[CulMaxNumberDescription, ...] = (
    CulMaxNumberDescription(
        key="comfort_temperature",
        translation_key="comfort_temperature",
        native_min_value=4.5,
        native_max_value=30.5,
        native_step=0.5,
        mode=NumberMode.BOX,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=NumberDeviceClass.TEMPERATURE,
    ),
    CulMaxNumberDescription(
        key="eco_temperature",
        translation_key="eco_temperature",
        native_min_value=4.5,
        native_max_value=30.5,
        native_step=0.5,
        mode=NumberMode.BOX,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=NumberDeviceClass.TEMPERATURE,
    ),
    CulMaxNumberDescription(
        key="window_open_temperature",
        translation_key="window_open_temperature",
        native_min_value=4.5,
        native_max_value=30.5,
        native_step=0.5,
        mode=NumberMode.BOX,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=NumberDeviceClass.TEMPERATURE,
    ),
    CulMaxNumberDescription(
        key="window_open_duration",
        translation_key="window_open_duration",
        native_min_value=0,
        native_max_value=60,
        native_step=5,
        mode=NumberMode.BOX,
        native_unit_of_measurement="min",
    ),
    CulMaxNumberDescription(
        key="minimum_temperature",
        translation_key="minimum_temperature",
        native_min_value=4.5,
        native_max_value=30.5,
        native_step=0.5,
        mode=NumberMode.BOX,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=NumberDeviceClass.TEMPERATURE,
    ),
    CulMaxNumberDescription(
        key="maximum_temperature",
        translation_key="maximum_temperature",
        native_min_value=4.5,
        native_max_value=30.5,
        native_step=0.5,
        mode=NumberMode.BOX,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=NumberDeviceClass.TEMPERATURE,
    ),
    # A difference, not a temperature: no temperature device class, which
    # would convert it to Fahrenheit like an absolute value (+1 °C -> 33.8 °F).
    CulMaxNumberDescription(
        key="measurement_offset",
        translation_key="measurement_offset",
        icon="mdi:thermometer-plus",
        native_min_value=-3.5,
        native_max_value=3.5,
        native_step=0.5,
        mode=NumberMode.BOX,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    CulMaxNumberDescription(
        key="boost_valve_position",
        translation_key="boost_valve_position",
        icon="mdi:valve-open",
        native_min_value=0,
        native_max_value=100,
        native_step=5,
        mode=NumberMode.BOX,
        native_unit_of_measurement=PERCENTAGE,
    ),
    CulMaxNumberDescription(
        key="max_valve_setting",
        translation_key="max_valve_setting",
        icon="mdi:valve",
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.BOX,
        native_unit_of_measurement=PERCENTAGE,
        radiator_only=True,
    ),
    CulMaxNumberDescription(
        key="valve_offset",
        translation_key="valve_offset",
        icon="mdi:valve",
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.BOX,
        native_unit_of_measurement=PERCENTAGE,
        radiator_only=True,
    ),
    CulMaxNumberDescription(
        key="decalcification_hour",
        translation_key="decalcification_hour",
        icon="mdi:clock-outline",
        native_min_value=0,
        native_max_value=23,
        native_step=1,
        mode=NumberMode.BOX,
        native_unit_of_measurement=UnitOfTime.HOURS,
        radiator_only=True,
    ),
)


def _descriptions(device: KnownDevice) -> tuple[CulMaxNumberDescription, ...]:
    is_wall = device.device_type == DEVICE_WALL_THERMOSTAT
    return tuple(d for d in NUMBER_TYPES if not (is_wall and d.radiator_only))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CulMaxConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up MAX! config number entities for all known thermostat devices."""
    coordinator: CulMaxCoordinator = entry.runtime_data
    entities: list[NumberEntity] = []
    known_ids: set[str] = set()

    for device in coordinator.get_all_devices():
        if device.device_type not in CLIMATE_DEVICE_TYPES:
            continue
        for description in _descriptions(device):
            entity = CulMaxConfigNumber(coordinator, device, description)
            entities.append(entity)
            known_ids.add(entity.unique_id)

    @callback
    def on_new_device(msg: MaxMessage, decoded: object) -> None:
        device = coordinator.get_device(msg.src_hex)
        if device is None or device.device_type not in CLIMATE_DEVICE_TYPES:
            return
        new_entities: list[NumberEntity] = []
        for description in _descriptions(device):
            entity = CulMaxConfigNumber(coordinator, device, description)
            if entity.unique_id in known_ids:
                continue
            known_ids.add(entity.unique_id)
            new_entities.append(entity)
        if new_entities:
            async_add_entities(new_entities)

    entry.async_on_unload(coordinator.add_global_listener(on_new_device))
    entities.extend(
        CulMaxVacationNumber(coordinator, key) for key in ("vacation_temperature", "vacation_preheat")
    )
    async_add_entities(entities)


class CulMaxConfigNumber(NumberEntity):
    """One editable MAX! thermostat configuration value."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: CulMaxCoordinator,
        device: KnownDevice,
        description: CulMaxNumberDescription,
    ) -> None:
        self._coordinator = coordinator
        self._device = device
        self.entity_description = description
        self._address = device.address

        self._attr_unique_id = f"{DOMAIN}_{self._address}_{description.key}"
        self._attr_native_min_value = description.native_min_value
        self._attr_native_max_value = description.native_max_value
        self._attr_native_step = description.native_step
        self._attr_mode = description.mode
        self._attr_native_unit_of_measurement = description.native_unit_of_measurement
        self._attr_device_class = description.device_class
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._address)},
            via_device_id=coordinator.controller_device_id,
            name=device.name,
            manufacturer="eQ-3",
            model=coordinator.get_device_registry_model(device),
        )
        self._sync_from_device()

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            self._coordinator.add_diagnostic_listener(self._address, self._on_diagnostics_update)
        )

    def _sync_from_device(self) -> None:
        value = self._coordinator.get_temperature_config_value(
            self._address,
            self.entity_description.key,
        )
        self._attr_native_value = value

    @callback
    def _on_diagnostics_update(self) -> None:
        self._sync_from_device()
        self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        await self._coordinator.async_set_temperature_config_draft(
            self._address,
            self.entity_description.key,
            value,
        )
        self._sync_from_device()
        self.async_write_ha_state()


class CulMaxVacationNumber(NumberEntity):
    """Vacation temperature / preheat time on the CUL controller device."""

    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: CulMaxCoordinator, key: str) -> None:
        self._coordinator = coordinator
        self._key = key
        self._attr_translation_key = key
        self._attr_unique_id = (
            f"{DOMAIN}_{key}_{coordinator.host.replace('.', '_')}_{coordinator.port}"
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.controller_identifier)},
        )
        if key == "vacation_temperature":
            self._attr_native_min_value = 4.5
            self._attr_native_max_value = 30.5
            self._attr_native_step = 0.5
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_device_class = NumberDeviceClass.TEMPERATURE
            self._attr_icon = "mdi:thermometer-low"
        else:
            self._attr_native_min_value = 0
            self._attr_native_max_value = 24
            self._attr_native_step = 0.5
            self._attr_native_unit_of_measurement = "h"
            self._attr_icon = "mdi:radiator"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._coordinator.add_vacation_listener(self._on_update))

    @callback
    def _on_update(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> float:
        status = self._coordinator.get_vacation_status()
        return status["temperature"] if self._key == "vacation_temperature" else status["preheat_hours"]

    async def async_set_native_value(self, value: float) -> None:
        try:
            if self._key == "vacation_temperature":
                await self._coordinator.async_set_vacation_settings(temperature=value)
            else:
                await self._coordinator.async_set_vacation_settings(preheat_hours=value)
        except ValueError as err:
            raise ha_error(err) from err
