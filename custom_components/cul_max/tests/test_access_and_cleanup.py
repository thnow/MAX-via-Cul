"""Admin-only actions, safe topology paths, cleanup per gateway, failed setup."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError, Unauthorized
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.cul_max as integration
from custom_components.cul_max import websocket_api as ws
from custom_components.cul_max.const import CONF_HOST, CONF_PORT, DOMAIN
from custom_components.cul_max.coordinator import CulMaxCoordinator
from custom_components.cul_max.errors import CulMaxError


def _entry(hass, title: str = "CUL") -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title=title, data={CONF_HOST: "fake-cul", CONF_PORT: 2323})
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def services(hass, coordinator):
    """The integration's services, bound to the test coordinator."""
    entry = _entry(hass)
    coordinator.config_entry_id = entry.entry_id
    integration._register_services(hass, coordinator, entry.entry_id)
    return entry


# ------------------------------------------------------------ admin only


async def test_admin_services_refuse_normal_users(hass, services, hass_read_only_user) -> None:
    for service in ("export_topology", "import_topology", "cleanup_superseded_devices", "start_pairing"):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                DOMAIN,
                service,
                {},
                blocking=True,
                context=Context(user_id=hass_read_only_user.id),
                return_response=service != "start_pairing",
            )


async def test_admin_services_run_for_admins_and_automations(hass, services, hass_admin_user) -> None:
    for context in (Context(user_id=hass_admin_user.id), Context()):
        result = await hass.services.async_call(
            DOMAIN,
            "cleanup_superseded_devices",
            {"dry_run": True},
            blocking=True,
            context=context,
            return_response=True,
        )
        assert result["dry_run"] is True


def test_every_admin_service_exists() -> None:
    assert set(integration.SERVICE_NAMES) >= integration.ADMIN_SERVICES


@pytest.mark.parametrize(
    "handler",
    [ws.ws_pairing_start, ws.ws_pairing_stop, ws.ws_pairing_save, ws.ws_queue_cancel, ws.ws_queue_clear_device],
)
def test_websocket_commands_that_change_things_need_an_admin(hass, handler) -> None:
    connection = MagicMock()
    connection.user.is_admin = False
    with pytest.raises(Unauthorized):
        handler(hass, connection, {"id": 1, "type": "x"})


# ------------------------------------------------------- topology paths


@pytest.mark.parametrize(
    "path",
    [
        "configuration.yaml",
        "../outside.json",
        "/etc/cul_max.json",
        ".storage/core.config_entries.json",
        "sub/../../outside.json",
    ],
)
async def test_topology_export_refuses_paths_outside_the_config_dir(hass, coordinator, tmp_path, path) -> None:
    hass.config.config_dir = str(tmp_path / "config")
    (tmp_path / "config").mkdir()
    with pytest.raises(CulMaxError) as err:
        await coordinator.async_export_topology_to_file(path)
    assert err.value.key == "topology_path_not_allowed"
    with pytest.raises(CulMaxError):
        await coordinator.async_load_topology_from_file(path)
    assert not (tmp_path / "outside.json").exists()


async def test_topology_export_and_import_inside_the_config_dir(hass, coordinator, tmp_path) -> None:
    config = tmp_path / "config"
    config.mkdir()
    hass.config.config_dir = str(config)
    written = await coordinator.async_export_topology_to_file("backup/max.json")
    assert written == str(config / "backup" / "max.json")
    assert json.loads((config / "backup" / "max.json").read_text())["device_count"] == 3
    loaded = await coordinator.async_load_topology_from_file("backup/max.json")
    assert loaded["device_count"] == 3


async def test_import_reports_a_refused_path(hass, services) -> None:
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN, "import_topology", {"path": "secrets.yaml"}, blocking=True, return_response=True
        )
    assert err.value.translation_key == "topology_path_not_allowed"


# ------------------------------------------------------ cleanup per gateway


async def test_cleanup_keeps_the_devices_of_other_gateways(hass, coordinator, services) -> None:
    other = _entry(hass, "Second CUL")
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    for entry, address in ((other, "0F0F0F"), (services, "0E0E0E")):
        device_registry.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, address)})
        entity_registry.async_get_or_create(
            "sensor", DOMAIN, f"{DOMAIN}_{address}_battery", config_entry=entry
        )

    result = await hass.services.async_call(
        DOMAIN,
        "cleanup_superseded_devices",
        {"dry_run": False},
        blocking=True,
        return_response=True,
    )
    assert result["orphaned_addresses"] == ["0E0E0E"]  # this gateway's leftover only
    assert device_registry.async_get_device({(DOMAIN, "0F0F0F")}) is not None
    assert entity_registry.async_get_entity_id("sensor", DOMAIN, f"{DOMAIN}_0F0F0F_battery")
    assert entity_registry.async_get_entity_id("sensor", DOMAIN, f"{DOMAIN}_0E0E0E_battery") is None


# ------------------------------------------------------------ failed setup


async def test_failed_setup_stops_everything_it_started(hass, fake_cul, monkeypatch) -> None:
    fake_cul.refuse_connections = True
    created: list[CulMaxCoordinator] = []

    class Recording(CulMaxCoordinator):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            created.append(self)

    monkeypatch.setattr(integration, "CulMaxCoordinator", Recording)
    entry = _entry(hass)
    with pytest.raises(ConfigEntryNotReady):
        await integration.async_setup_entry(hass, entry)

    (coordinator,) = created
    assert coordinator._command_worker_task is None
    for task in (coordinator._polling_task, coordinator._pending_queue_task, coordinator._liveness_task):
        assert task is None or task.done()
