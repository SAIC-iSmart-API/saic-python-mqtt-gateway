from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from saic_ismart_client_ng.api.vehicle.schema import VehicleModelConfiguration, VinInfo

from tests.common_mocks import VIN
from vehicle_info import VehicleInfo

if TYPE_CHECKING:
    import pytest


def _make_vehicle_info(
    series: str,
    model: str = "",
    btype: str | None = None,
    custom_battery_capacity: float | None = None,
) -> VehicleInfo:
    vin_info = VinInfo()
    vin_info.vin = VIN
    vin_info.series = series
    vin_info.modelName = model
    if btype is not None:
        vin_info.vehicleModelConfiguration = [
            VehicleModelConfiguration("BType", "Battery", btype),
        ]
    return VehicleInfo(vin_info, custom_battery_capacity)


class TestMg4RealBatteryCapacity:
    def test_mg4_lfp_51kwh(self) -> None:
        assert _make_vehicle_info("EH32 S", btype=None).real_battery_capacity == 51.0

    def test_mg4_nmc_64kwh(self) -> None:
        assert _make_vehicle_info("EH32 S", btype="1").real_battery_capacity == 64.0

    def test_mg4_trophy_extended_range_77kwh(self) -> None:
        assert (
            _make_vehicle_info("EH32 S", model="EH32 X3").real_battery_capacity == 77.0
        )


class TestMgS6RealBatteryCapacity:
    def test_nmc_77kwh(self) -> None:
        assert (
            _make_vehicle_info(
                "MIS3E S", model="MGS6 EV", btype="1"
            ).real_battery_capacity
            == 77.0
        )

    def test_long_series_nmc_77kwh(self) -> None:
        assert (
            _make_vehicle_info(
                "MIS3E L", model="MGS6 EV", btype="1"
            ).real_battery_capacity
            == 77.0
        )

    def test_non_nmc_pack_is_unknown(self) -> None:
        assert (
            _make_vehicle_info(
                "MIS3E S", model="MGS6 EV", btype="2"
            ).real_battery_capacity
            is None
        )

    def test_custom_capacity_overrides_lookup(self) -> None:
        vi = _make_vehicle_info(
            "MIS3E S", model="MGS6 EV", btype="1", custom_battery_capacity=70.0
        )
        assert vi.real_battery_capacity == 70.0


class TestMg4UrbanRealBatteryCapacity:
    def test_standard_range_43kwh(self) -> None:
        assert (
            _make_vehicle_info("AH4EM L", model="MG4 EV URBAN").real_battery_capacity
            == 43.0
        )

    def test_long_range_54kwh(self) -> None:
        # AH4EM S = Long Range (54kWh LFP), confirmed via issue #452
        assert (
            _make_vehicle_info("AH4EM S", model="MG4 EV URBAN").real_battery_capacity
            == 54.0
        )

    def test_custom_capacity_overrides_lookup(self) -> None:
        vi = _make_vehicle_info(
            "AH4EM L", model="MG4 EV URBAN", custom_battery_capacity=54.0
        )
        assert vi.real_battery_capacity == 54.0


class TestPowerTailgate:
    @staticmethod
    def _info(series: str, ctrl_boot: str | None = None) -> VehicleInfo:
        vin_info = VinInfo()
        vin_info.vin = VIN
        vin_info.series = series
        vin_info.modelName = "x"
        vin_info.modelYear = "2025"
        if ctrl_boot is not None:
            vin_info.vehicleModelConfiguration = [
                VehicleModelConfiguration("CTRLBOOT", "CTRLBOOT", ctrl_boot)
            ]
        return VehicleInfo(vin_info, None)

    def test_mg_s6_has_power_tailgate(self) -> None:
        assert self._info("MIS3E S").has_power_tailgate

    def test_other_series_has_no_power_tailgate(self) -> None:
        assert not self._info("EH32 S").has_power_tailgate

    def test_mg_s6_long_variant_has_no_power_tailgate(self) -> None:
        assert not self._info("MIS3E L").has_power_tailgate

    def test_ctrlboot_zero_removes_power_tailgate(self) -> None:
        assert not self._info("EH32 S", "0").has_power_tailgate
        assert not self._info("MIS3E S", "0").has_power_tailgate

    def test_ctrlboot_two_adds_power_tailgate(self) -> None:
        assert self._info("EH32 S", "2").has_power_tailgate
        assert self._info("MIS3E L", "2").has_power_tailgate

    def test_ctrlboot_one_falls_back_to_series(self) -> None:
        assert not self._info("EH32 S", "1").has_power_tailgate
        assert self._info("MIS3E S", "1").has_power_tailgate


class TestMg4UrbanCapacityHint:
    @staticmethod
    def _info(series: str, custom: float | None = None) -> VehicleInfo:
        vin_info = VinInfo()
        vin_info.vin = VIN
        vin_info.series = series
        vin_info.modelName = "MG4 EV URBAN"
        vin_info.modelYear = "2025"
        return VehicleInfo(vin_info, custom)

    def test_hint_logged_once(self, caplog: pytest.LogCaptureFixture) -> None:
        info = self._info("AH4EM S")
        with caplog.at_level(logging.INFO, logger="vehicle_info"):
            assert info.real_battery_capacity == 54.0
            assert info.real_battery_capacity == 54.0
        hints = [r for r in caplog.records if "BATTERY_CAPACITY_MAPPING" in r.message]
        assert len(hints) == 1

    def test_no_hint_with_custom_capacity(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        info = self._info("AH4EM S", 43.0)
        with caplog.at_level(logging.INFO, logger="vehicle_info"):
            assert info.real_battery_capacity == 43.0
        assert not [
            r for r in caplog.records if "BATTERY_CAPACITY_MAPPING" in r.message
        ]


class TestZs32Hybrid:
    @staticmethod
    def _info(series: str) -> VehicleInfo:
        vin_info = VinInfo()
        vin_info.vin = VIN
        vin_info.series = series
        vin_info.modelName = "ZS"
        vin_info.modelYear = "2024"
        return VehicleInfo(vin_info, None)

    def test_zs32_is_not_an_ev(self) -> None:
        assert not self._info("ZS32 EU").is_ev
        assert self._info("ZS32 EU").has_fossil_fuel

    def test_zs32_ac_range_and_index_follow_the_app(self) -> None:
        info = self._info("ZS32 EU")
        assert (info.min_ac_temperature, info.max_ac_temperature) == (17, 33)
        # The app sends temperature - 14
        assert info.get_ac_temperature_idx(22) == 22 - 14
        assert info.get_ac_temperature_idx(33) == 33 - 14

    def test_other_series_ac_values_unchanged(self) -> None:
        for series, low, high in (
            ("EH32 S", 17, 31),
            ("MZS3E", 16, 31),
            ("AH4EM L", 16, 28),
        ):
            info = self._info(series)
            assert (info.min_ac_temperature, info.max_ac_temperature) == (low, high)
            assert info.get_ac_temperature_idx(22) == 22 - 14
