"""Selects: summer mode valve (CUL device), boost duration, display of wall thermostats."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .errors import ha_error
from . import CulMaxConfigEntry
from .const import CLIMATE_DEVICE_TYPES, DEVICE_WALL_THERMOSTAT, DOMAIN
from .coordinator import SUMMER_VALVE_CLOSED, SUMMER_VALVE_OPEN, CulMaxCoordinator, KnownDevice
from .protocol import BOOST_DURATIONS, MaxMessage
from .switch import controller_unique_id


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CulMaxConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: CulMaxCoordinator = entry.runtime_data
    entities: list[SelectEntity] = [CulMaxSummerValveSelect(coordinator)]
    known: set[str] = set()
    for device in coordinator.get_all_devices():
        if device.device_type in CLIMATE_DEVICE_TYPES:
            entities.extend(_thermostat_selects(coordinator, device))
            known.add(device.address)

    @callback
    def on_new_device(msg: MaxMessage, decoded: object) -> None:
        device = coordinator.get_device(msg.src_hex)
        if device is None or device.device_type not in CLIMATE_DEVICE_TYPES:
            return
        if device.address in known:
            return
        known.add(device.address)
        async_add_entities(_thermostat_selects(coordinator, device))

    entry.async_on_unload(coordinator.add_global_listener(on_new_device))
    async_add_entities(entities)


def _thermostat_selects(coordinator: CulMaxCoordinator, device: KnownDevice) -> list[SelectEntity]:
    entities: list[SelectEntity] = [CulMaxBoostDurationSelect(coordinator, device)]
    if device.device_type == DEVICE_WALL_THERMOSTAT:
        entities.append(CulMaxDisplaySelect(coordinator, device))
    else:
        entities.append(CulMaxDecalcificationDaySelect(coordinator, device))
    return entities


class CulMaxSummerValveSelect(SelectEntity):
    """What the thermostats do in summer mode: off (closed) or on (open)."""

    _attr_has_entity_name = True
    _attr_translation_key = "summer_valve"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:valve"
    _attr_options = [SUMMER_VALVE_CLOSED, SUMMER_VALVE_OPEN]

    def __init__(self, coordinator: CulMaxCoordinator) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = controller_unique_id(coordinator, "summer_valve")
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.controller_identifier)},
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._coordinator.add_vacation_listener(self._on_update))

    @callback
    def _on_update(self) -> None:
        self.async_write_ha_state()

    @property
    def current_option(self) -> str:
        return self._coordinator.get_summer_status()["valve"]

    async def async_select_option(self, option: str) -> None:
        try:
            await self._coordinator.async_set_summer_valve(option)
        except ValueError as err:
            raise ha_error(err) from err


class CulMaxBoostDurationSelect(SelectEntity):
    """How long the boost button opens the valve (ConfigValve).

    Unknown until set here: the thermostat cannot report its value. A wall
    thermostat has its own value for its countdown, independent of the
    radiator thermostats in the room.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "boost_duration"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:rocket-launch"
    _attr_options = [str(minutes) for minutes in BOOST_DURATIONS]

    def __init__(self, coordinator: CulMaxCoordinator, device: KnownDevice) -> None:
        self._coordinator = coordinator
        self._address = device.address
        self._attr_unique_id = f"{DOMAIN}_{device.address}_boost_duration"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device.address)})

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            self._coordinator.add_diagnostic_listener(self._address, self._on_update)
        )

    @callback
    def _on_update(self) -> None:
        self.async_write_ha_state()

    @property
    def current_option(self) -> str | None:
        value = self._coordinator.get_temperature_config_value(self._address, "boost_duration")
        return None if value is None else str(int(value))

    async def async_select_option(self, option: str) -> None:
        try:
            await self._coordinator.async_set_temperature_config_draft(
                self._address, "boost_duration", int(option)
            )
        except ValueError as err:
            raise ha_error(err) from err
        self.async_write_ha_state()


# MAX! day index: 0 = Saturday … 6 = Friday
DECALCIFICATION_DAYS = ("saturday", "sunday", "monday", "tuesday", "wednesday", "thursday", "friday")


class CulMaxDecalcificationDaySelect(SelectEntity):
    """Weekday of the weekly valve run against calcification (ConfigValve).

    Unknown until set here: the thermostat cannot report its value.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "decalcification_day"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:calendar-refresh"
    _attr_options = list(DECALCIFICATION_DAYS)

    def __init__(self, coordinator: CulMaxCoordinator, device: KnownDevice) -> None:
        self._coordinator = coordinator
        self._address = device.address
        self._attr_unique_id = f"{DOMAIN}_{device.address}_decalcification_day"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device.address)})

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            self._coordinator.add_diagnostic_listener(self._address, self._on_update)
        )

    @callback
    def _on_update(self) -> None:
        self.async_write_ha_state()

    @property
    def current_option(self) -> str | None:
        value = self._coordinator.get_temperature_config_value(self._address, "decalcification_day")
        return None if value is None else DECALCIFICATION_DAYS[int(value)]

    async def async_select_option(self, option: str) -> None:
        await self._coordinator.async_set_temperature_config_draft(
            self._address, "decalcification_day", DECALCIFICATION_DAYS.index(option)
        )
        self.async_write_ha_state()


DISPLAY_TARGET = "target"
DISPLAY_ACTUAL = "actual"


class CulMaxDisplaySelect(SelectEntity):
    """What a wall thermostat shows: target or actual temperature (it reports this)."""

    _attr_has_entity_name = True
    _attr_translation_key = "display_temperature"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:monitor-dashboard"
    _attr_options = [DISPLAY_TARGET, DISPLAY_ACTUAL]

    def __init__(self, coordinator: CulMaxCoordinator, device: KnownDevice) -> None:
        self._coordinator = coordinator
        self._address = device.address
        self._attr_unique_id = f"{DOMAIN}_{device.address}_display_temperature"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device.address)})

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            self._coordinator.add_diagnostic_listener(self._address, self._on_update)
        )

    @callback
    def _on_update(self) -> None:
        self.async_write_ha_state()

    @property
    def current_option(self) -> str | None:
        device = self._coordinator.get_device(self._address)
        shown = (device.last_state if device else {}).get("display_actual_temperature")
        if shown is None:
            return None
        return DISPLAY_ACTUAL if shown else DISPLAY_TARGET

    async def async_select_option(self, option: str) -> None:
        try:
            await self._coordinator.async_set_display_actual_temperature(
                self._address, option == DISPLAY_ACTUAL
            )
        except (ValueError, ConnectionError) as err:
            raise ha_error(err) from err
