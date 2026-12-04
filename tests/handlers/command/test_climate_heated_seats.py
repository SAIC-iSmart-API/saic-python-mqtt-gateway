from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, MagicMock

import pytest
from saic_ismart_client_ng.api.vehicle.climate.schema import HeatedSeat

from exceptions import MqttGatewayException
from handlers.command.base import RESULT_REFRESH_AND_CLEAR
from handlers.command.climate.climate_heated_seats_level import (
    ClimateHeatedSeatsFrontLeftLevelCommand,
    ClimateHeatedSeatsFrontRightLevelCommand,
)


def _make_vehicle_state() -> MagicMock:
    vehicle_state = MagicMock()
    vehicle_state.vin = "vin_test_000000000"
    vehicle_state.update_heated_seats_front_left_level.return_value = True
    vehicle_state.update_heated_seats_front_right_level.return_value = True
    return vehicle_state


class TestHeatedSeatCommands(unittest.IsolatedAsyncioTestCase):
    async def test_left_sends_only_the_left_seat(self) -> None:
        vehicle_state = _make_vehicle_state()
        saic_api = AsyncMock()
        handler = ClimateHeatedSeatsFrontLeftLevelCommand(saic_api, vehicle_state)

        result = await handler.handle("3")

        assert result == RESULT_REFRESH_AND_CLEAR
        saic_api.control_heated_seat.assert_awaited_once_with(
            vehicle_state.vin, seat=HeatedSeat.FRONT_LEFT, level=3
        )
        saic_api.control_heated_seats.assert_not_called()

    async def test_right_sends_only_the_right_seat(self) -> None:
        vehicle_state = _make_vehicle_state()
        saic_api = AsyncMock()
        handler = ClimateHeatedSeatsFrontRightLevelCommand(saic_api, vehicle_state)

        result = await handler.handle("2")

        assert result == RESULT_REFRESH_AND_CLEAR
        saic_api.control_heated_seat.assert_awaited_once_with(
            vehicle_state.vin, seat=HeatedSeat.FRONT_RIGHT, level=2
        )
        saic_api.control_heated_seats.assert_not_called()

    async def test_zero_is_sent_as_off(self) -> None:
        vehicle_state = _make_vehicle_state()
        saic_api = AsyncMock()
        handler = ClimateHeatedSeatsFrontLeftLevelCommand(saic_api, vehicle_state)

        await handler.handle("0")

        saic_api.control_heated_seat.assert_awaited_once_with(
            vehicle_state.vin, seat=HeatedSeat.FRONT_LEFT, level=0
        )

    async def test_unchanged_level_sends_nothing(self) -> None:
        vehicle_state = _make_vehicle_state()
        vehicle_state.update_heated_seats_front_left_level.return_value = False
        saic_api = AsyncMock()
        handler = ClimateHeatedSeatsFrontLeftLevelCommand(saic_api, vehicle_state)

        result = await handler.handle("3")

        assert result == RESULT_REFRESH_AND_CLEAR
        saic_api.control_heated_seat.assert_not_called()
        saic_api.control_heated_seats.assert_not_called()

    async def test_command_failure_is_wrapped(self) -> None:
        vehicle_state = _make_vehicle_state()
        saic_api = AsyncMock()
        saic_api.control_heated_seat.side_effect = RuntimeError("boom")
        handler = ClimateHeatedSeatsFrontLeftLevelCommand(saic_api, vehicle_state)

        with pytest.raises(MqttGatewayException, match="Error setting heated seats"):
            await handler.handle("3")
