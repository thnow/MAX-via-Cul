"""Log noise, remembered send budget, room program for radiators."""

from __future__ import annotations

import logging

from custom_components.cul_max.const import DEVICE_WALL_THERMOSTAT
from custom_components.cul_max.coordinator import (
    CUL_CREDIT_DEFAULT_MAX,
    KnownDevice,
)

from .conftest import KITCHEN

V1 = "V 1.26.08 a-culfw Build: private build (unknown) CUBe (F-Band: 868MHz)"
V2 = "V 1.26.08 a-culfw Build: 2024-01-01 CUBe (F-Band: 868MHz)"


async def test_version_keepalive_logs_once(coordinator, caplog) -> None:
    coordinator._culfw_version = ""
    with caplog.at_level(logging.INFO, logger="custom_components.cul_max.coordinator"):
        for _ in range(3):
            await coordinator._handle_line(V1)
    infos = [r for r in caplog.records if r.levelno == logging.INFO and "CULFW version" in r.getMessage()]
    assert len(infos) == 1


async def test_budget_is_remembered_per_firmware(coordinator) -> None:
    coordinator._culfw_version = V1
    coordinator._handle_credit_report(14000)
    assert coordinator._build_storage_data()["cul_budget"] == {"firmware": V1, "credit_max": 14000}

    # after a restart: same firmware starts with the remembered budget
    coordinator._cul_credit_max = CUL_CREDIT_DEFAULT_MAX
    coordinator._culfw_version = ""
    await coordinator._handle_line(V1)
    assert coordinator._cul_credit_max == 14000
    assert coordinator.send_profile.name == "extended"

    # different firmware (e.g. re-flashed): back to the safe default
    coordinator._cul_credit_max = CUL_CREDIT_DEFAULT_MAX
    await coordinator._handle_line(V2)
    assert coordinator._cul_credit_max == CUL_CREDIT_DEFAULT_MAX


async def test_budget_reported_before_version_is_remembered(coordinator) -> None:
    """On connect the CUL answers 'X' (budget) before 'V' (version)."""
    coordinator._culfw_version = ""
    coordinator._handle_credit_report(13750)
    await coordinator._handle_line(V1)
    assert coordinator._build_storage_data()["cul_budget"] == {"firmware": V1, "credit_max": 13750}


async def test_radiator_follows_wall_thermostat_program(coordinator) -> None:
    wall = "0B0001"
    profile = "4049" * 13 * 7  # any non-empty profile
    coordinator._devices[wall] = KnownDevice(
        address=wall, device_type=DEVICE_WALL_THERMOSTAT, name="Wand", paired=True,
        week_profile=profile, linked_partners=[KITCHEN],
    )
    radiator = coordinator.get_device(KITCHEN)
    radiator.week_profile = ""
    radiator.linked_partners = [wall]

    assert coordinator.get_effective_week_profile(KITCHEN) == profile
    assert coordinator.get_week_profile_validation(KITCHEN)["week_profile_source"] == "linked_partner"
