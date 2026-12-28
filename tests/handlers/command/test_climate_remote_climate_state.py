from __future__ import annotations

from unittest.mock import AsyncMock

from apscheduler.schedulers.blocking import BlockingScheduler
import pytest
from saic_ismart_client_ng.api.vehicle.schema import VinInfo

from configuration import Configuration
from handlers.command.climate.climate_remote_climate_state import (
    ClimateRemoteClimateStateCommand,
)
from tests.common_mocks import VIN
from tests.mocks import MessageCapturingConsolePublisher
from utils import to_remote_climate
from vehicle import VehicleState
from vehicle_info import VehicleInfo


@pytest.fixture
def vehicle_state() -> VehicleState:
    config = Configuration()
    config.anonymized_publishing = False
    vin_info = VinInfo()
    vin_info.vin = VIN
    vin_info.series = "EH32 S"
    vin_info.modelName = "MG4 Electric"
    return VehicleState(
        MessageCapturingConsolePublisher(config),
        BlockingScheduler(),
        f"/vehicles/{VIN}",
        VehicleInfo(vin_info, None),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("payload", "mode"), [("maxcool", 3), ("maxheat", 4)])
async def test_max_modes_send_their_own_value(
    vehicle_state: VehicleState, payload: str, mode: int
) -> None:
    saic_api = AsyncMock()

    await ClimateRemoteClimateStateCommand(saic_api, vehicle_state).handle(payload)

    saic_api.control_climate.assert_awaited_once_with(
        VIN, fan_speed=mode, ac_on=None, temperature_idx=8
    )


@pytest.mark.asyncio
async def test_on_is_still_the_normal_start(vehicle_state: VehicleState) -> None:
    saic_api = AsyncMock()

    await ClimateRemoteClimateStateCommand(saic_api, vehicle_state).handle("on")

    saic_api.start_ac.assert_awaited_once_with(VIN, temperature_idx=8)
    saic_api.control_climate.assert_not_awaited()


@pytest.mark.parametrize(
    ("reported", "state"),
    [
        (0, "off"),
        (1, "blowingonly"),
        (2, "on"),
        (3, "maxcool"),
        (4, "maxheat"),
        (5, "front"),
        (6, "unknown (6)"),
    ],
)
def test_reported_status_uses_the_command_names(reported: int, state: str) -> None:
    assert to_remote_climate(reported) == state


def test_every_reported_state_can_be_sent_back(vehicle_state: VehicleState) -> None:
    options = ClimateRemoteClimateStateCommand(AsyncMock(), vehicle_state).options()

    assert {to_remote_climate(value) for value in range(6)} == set(options)
