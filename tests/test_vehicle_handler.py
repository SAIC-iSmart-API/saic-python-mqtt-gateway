from __future__ import annotations

import datetime
import json
import time
from typing import Any
import unittest
from unittest.mock import patch

from apscheduler.schedulers.blocking import BlockingScheduler
import httpx
import pytest
from saic_ismart_client_ng import SaicApi
from saic_ismart_client_ng.api.vehicle import (
    BasicVehicleStatus,
    VehicleStatusCacheResp,
    VehicleStatusResp,
)
from saic_ismart_client_ng.api.vehicle.schema import (
    VehicleModelConfiguration,
    VinInfo,
)
from saic_ismart_client_ng.model import SaicApiConfiguration

from configuration import Configuration, StatusTimeDriftAction
from handlers.relogin import ReloginHandler
from handlers.vehicle import VehicleHandler
from integrations.abrp.api import AbrpApi
from integrations.osmand.api import OsmAndApi
import mqtt_topics
from vehicle import VehicleState
from vehicle_info import VehicleInfo

from .common_mocks import (
    BMS_CHARGE_STATUS,
    CLIMATE_EXTERIOR_TEMPERATURE,
    CLIMATE_INTERIOR_TEMPERATURE,
    DOORS_BONNET,
    DOORS_BOOT,
    DOORS_DRIVER,
    DOORS_LOCKED,
    DOORS_PASSENGER,
    DOORS_REAR_LEFT,
    DOORS_REAR_RIGHT,
    DRIVETRAIN_AUXILIARY_BATTERY_VOLTAGE,
    DRIVETRAIN_CHARGER_CONNECTED,
    DRIVETRAIN_CHARGING,
    DRIVETRAIN_CHARGING_CABLE_LOCK,
    DRIVETRAIN_CHARGING_TYPE,
    DRIVETRAIN_CURRENT,
    DRIVETRAIN_HYBRID_ELECTRICAL_RANGE,
    DRIVETRAIN_LAST_CHARGE_ENDING_POWER,
    DRIVETRAIN_MILEAGE,
    DRIVETRAIN_MILEAGE_OF_DAY,
    DRIVETRAIN_MILEAGE_SINCE_LAST_CHARGE,
    DRIVETRAIN_POWER,
    DRIVETRAIN_REMAINING_CHARGING_TIME,
    DRIVETRAIN_RUNNING,
    DRIVETRAIN_SOC_BMS,
    DRIVETRAIN_SOC_KWH,
    DRIVETRAIN_SOC_VEHICLE,
    DRIVETRAIN_VOLTAGE,
    LIGHTS_DIPPED_BEAM,
    LIGHTS_MAIN_BEAM,
    LIGHTS_SIDE,
    LOCATION_ELEVATION,
    LOCATION_HEADING,
    LOCATION_LATITUDE,
    LOCATION_LONGITUDE,
    LOCATION_SPEED,
    REAL_TOTAL_BATTERY_CAPACITY,
    TYRES_FRONT_LEFT_PRESSURE,
    TYRES_FRONT_RIGHT_PRESSURE,
    TYRES_REAR_LEFT_PRESSURE,
    TYRES_REAR_RIGHT_PRESSURE,
    VIN,
    WINDOWS_DRIVER,
    WINDOWS_PASSENGER,
    WINDOWS_REAR_LEFT,
    WINDOWS_REAR_RIGHT,
    WINDOWS_SUN_ROOF,
    get_mock_charge_management_data_resp,
    get_mock_vehicle_status_resp,
)
from .mocks import MessageCapturingConsolePublisher


class TestVehicleHandler(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        config = Configuration()
        config.anonymized_publishing = False
        self.saicapi = SaicApi(
            configuration=SaicApiConfiguration(
                username="aaa@nowhere.org",
                password="xxxxxxxxx",  # noqa: S106
            ),
            listener=None,
        )
        self.publisher = MessageCapturingConsolePublisher(config)
        vin_info = VinInfo()
        vin_info.vin = VIN
        vin_info.series = "EH32 S"
        vin_info.modelName = "MG4 Electric"
        vin_info.modelYear = "2022"
        vin_info.vehicleModelConfiguration = [
            VehicleModelConfiguration("BATTERY", "BATTERY", "1"),
            VehicleModelConfiguration("BType", "Battery", "1"),
        ]
        vehicle_info = VehicleInfo(vin_info, None)
        account_prefix = f"/vehicles/{VIN}"
        scheduler = BlockingScheduler()
        self.vehicle_state = VehicleState(
            self.publisher, scheduler, account_prefix, vehicle_info
        )
        mock_relogin_handler = ReloginHandler(
            relogin_relay=30, api=self.saicapi, scheduler=scheduler
        )
        self.vehicle_handler = VehicleHandler(
            config,
            mock_relogin_handler,
            self.saicapi,
            self.publisher,
            vehicle_info,
            self.vehicle_state,
        )

    async def __update_status(
        self, *, drift_seconds: int, action: StatusTimeDriftAction
    ) -> tuple[VehicleStatusResp, VehicleStatusResp, Any]:
        self.vehicle_handler.vehicle_state = VehicleState(
            self.publisher,
            BlockingScheduler(),
            f"/vehicles/{VIN}",
            self.vehicle_state.vehicle,
            status_time_drift_action=action,
        )
        original = get_mock_vehicle_status_resp()
        original.statusTime = int(time.time()) + drift_seconds
        with patch.object(self.saicapi, "get_vehicle_status", return_value=original):
            response, result = await self.vehicle_handler.update_vehicle_status()
        return original, response, result

    @staticmethod
    async def __integration_payloads(
        response: VehicleStatusResp,
    ) -> list[dict[str, Any]]:
        """Send the response to ABRP and OsmAnd and return what they would upload."""
        requests: list[httpx.Request] = []

        def capture(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, text="OK")

        abrp = AbrpApi(abrp_api_key="test", abrp_user_token="test")  # noqa: S106
        osmand = OsmAndApi(
            server_uri="https://example.test/osmand",
            device_id="test",
            use_knots=False,
        )
        try:
            for api in (abrp, osmand):
                await api.client.aclose()
                api.client = httpx.AsyncClient(transport=httpx.MockTransport(capture))
            charge = get_mock_charge_management_data_resp()
            assert (await abrp.update_abrp(response, charge))[0]
            assert (await osmand.update_osmand(response, charge))[0]
        finally:
            await abrp.close()
            await osmand.close()

        assert len(requests) == 2
        return [
            json.loads(requests[0].url.params["tlm"]),
            dict(requests[1].url.params),
        ]

    async def test_gps_kept_for_in_sync_status(self) -> None:
        for action in StatusTimeDriftAction:
            with self.subTest(action=action):
                original, response, result = await self.__update_status(
                    drift_seconds=0, action=action
                )

                assert response.gpsPosition is original.gpsPosition
                assert result.gps_position is original.gpsPosition
                assert result.raw_soc == DRIVETRAIN_SOC_VEHICLE

    async def test_gps_dropped_for_drifted_status_when_accepted(self) -> None:
        for drift_seconds in (-3600, 3600):
            with self.subTest(drift_seconds=drift_seconds):
                original, response, result = await self.__update_status(
                    drift_seconds=drift_seconds, action=StatusTimeDriftAction.DROP_GPS
                )

                # The mock response from the API must not be mutated
                assert original.gpsPosition is not None
                assert response.gpsPosition is None
                assert result.gps_position is None
                assert response.basicVehicleStatus is original.basicVehicleStatus
                assert result.raw_soc == DRIVETRAIN_SOC_VEHICLE

    async def test_integrations_receive_gps_for_in_sync_status(self) -> None:
        _, response, _ = await self.__update_status(
            drift_seconds=0, action=StatusTimeDriftAction.REJECT
        )

        for payload in await self.__integration_payloads(response):
            assert float(payload["soc"]) == DRIVETRAIN_SOC_BMS
            assert float(payload["lat"]) == LOCATION_LATITUDE
            assert float(payload["lon"]) == LOCATION_LONGITUDE
            assert float(payload["heading"]) == LOCATION_HEADING
            assert float(payload["speed"]) == 2.0

    async def test_integrations_do_not_receive_gps_for_drifted_status(self) -> None:
        gps_keys = {
            "lat",
            "lon",
            "heading",
            "elevation",
            "altitude",
            "speed",
            "hdop",
        }
        _, response, _ = await self.__update_status(
            drift_seconds=3600, action=StatusTimeDriftAction.DROP_GPS
        )

        for payload in await self.__integration_payloads(response):
            assert float(payload["soc"]) == DRIVETRAIN_SOC_BMS
            assert "odometer" in payload
            assert "ext_temp" in payload
            assert not gps_keys & payload.keys()

    async def test_update_vehicle_status(self) -> None:
        with patch.object(
            self.saicapi, "get_vehicle_status"
        ) as mock_get_vehicle_status:
            mock_get_vehicle_status.return_value = get_mock_vehicle_status_resp()
            await self.vehicle_handler.update_vehicle_status()

        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_RUNNING),
            DRIVETRAIN_RUNNING,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(
                mqtt_topics.DRIVETRAIN_AUXILIARY_BATTERY_VOLTAGE
            ),
            DRIVETRAIN_AUXILIARY_BATTERY_VOLTAGE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_MILEAGE),
            DRIVETRAIN_MILEAGE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.CLIMATE_INTERIOR_TEMPERATURE),
            CLIMATE_INTERIOR_TEMPERATURE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.CLIMATE_EXTERIOR_TEMPERATURE),
            CLIMATE_EXTERIOR_TEMPERATURE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.CLIMATE_REMOTE_CLIMATE_STATE), "on"
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.CLIMATE_BACK_WINDOW_HEAT), "on"
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.LOCATION_SPEED), LOCATION_SPEED
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.LOCATION_HEADING), LOCATION_HEADING
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.LOCATION_LATITUDE),
            LOCATION_LATITUDE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.LOCATION_LONGITUDE),
            LOCATION_LONGITUDE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.LOCATION_ELEVATION),
            LOCATION_ELEVATION,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.WINDOWS_DRIVER), WINDOWS_DRIVER
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.WINDOWS_PASSENGER),
            WINDOWS_PASSENGER,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.WINDOWS_REAR_LEFT),
            WINDOWS_REAR_LEFT,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.WINDOWS_REAR_RIGHT),
            WINDOWS_REAR_RIGHT,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.WINDOWS_SUN_ROOF), WINDOWS_SUN_ROOF
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DOORS_LOCKED), DOORS_LOCKED
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DOORS_DRIVER), DOORS_DRIVER
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DOORS_PASSENGER), DOORS_PASSENGER
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DOORS_REAR_LEFT), DOORS_REAR_LEFT
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DOORS_REAR_RIGHT), DOORS_REAR_RIGHT
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DOORS_BONNET), DOORS_BONNET
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DOORS_BOOT), DOORS_BOOT
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.TYRES_FRONT_LEFT_PRESSURE),
            TYRES_FRONT_LEFT_PRESSURE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.TYRES_FRONT_RIGHT_PRESSURE),
            TYRES_FRONT_RIGHT_PRESSURE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.TYRES_REAR_LEFT_PRESSURE),
            TYRES_REAR_LEFT_PRESSURE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.TYRES_REAR_RIGHT_PRESSURE),
            TYRES_REAR_RIGHT_PRESSURE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.LIGHTS_MAIN_BEAM), LIGHTS_MAIN_BEAM
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.LIGHTS_DIPPED_BEAM),
            LIGHTS_DIPPED_BEAM,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.LIGHTS_SIDE), LIGHTS_SIDE
        )
        expected_topics = {
            "/vehicles/vin10000000000000/drivetrain/running",
            "/vehicles/vin10000000000000/climate/interiorTemperature",
            "/vehicles/vin10000000000000/climate/exteriorTemperature",
            "/vehicles/vin10000000000000/drivetrain/auxiliaryBatteryVoltage",
            "/vehicles/vin10000000000000/location/heading",
            "/vehicles/vin10000000000000/location/latitude",
            "/vehicles/vin10000000000000/location/longitude",
            "/vehicles/vin10000000000000/location/elevation",
            "/vehicles/vin10000000000000/location/position",
            "/vehicles/vin10000000000000/location/speed",
            "/vehicles/vin10000000000000/windows/driver",
            "/vehicles/vin10000000000000/windows/passenger",
            "/vehicles/vin10000000000000/windows/rearLeft",
            "/vehicles/vin10000000000000/windows/rearRight",
            "/vehicles/vin10000000000000/windows/sunRoof",
            "/vehicles/vin10000000000000/doors/locked",
            "/vehicles/vin10000000000000/doors/driver",
            "/vehicles/vin10000000000000/doors/passenger",
            "/vehicles/vin10000000000000/doors/rearLeft",
            "/vehicles/vin10000000000000/doors/rearRight",
            "/vehicles/vin10000000000000/doors/bonnet",
            "/vehicles/vin10000000000000/doors/boot",
            "/vehicles/vin10000000000000/tyres/frontLeftPressure",
            "/vehicles/vin10000000000000/tyres/frontRightPressure",
            "/vehicles/vin10000000000000/tyres/rearLeftPressure",
            "/vehicles/vin10000000000000/tyres/rearRightPressure",
            "/vehicles/vin10000000000000/lights/mainBeam",
            "/vehicles/vin10000000000000/lights/dippedBeam",
            "/vehicles/vin10000000000000/lights/side",
            "/vehicles/vin10000000000000/climate/remoteClimateState",
            "/vehicles/vin10000000000000/climate/rearWindowDefrosterHeating",
            "/vehicles/vin10000000000000/climate/heatedSeatsFrontLeftLevel",
            "/vehicles/vin10000000000000/climate/heatedSeatsFrontRightLevel",
            "/vehicles/vin10000000000000/drivetrain/mileage",
            "/vehicles/vin10000000000000/refresh/lastVehicleState",
            "/vehicles/vin10000000000000/refresh/lastStatusTime",
        }
        assert expected_topics == set(self.publisher.map.keys())

    async def test_update_charge_status(self) -> None:
        with patch.object(
            self.saicapi, "get_vehicle_charging_management_data"
        ) as mock_get_vehicle_charging_management_data:
            mock_get_vehicle_charging_management_data.return_value = (
                get_mock_charge_management_data_resp()
            )
            await self.vehicle_handler.update_charge_status()

        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_CHARGING),
            DRIVETRAIN_CHARGING,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_CURRENT),
            DRIVETRAIN_CURRENT,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_VOLTAGE),
            DRIVETRAIN_VOLTAGE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_POWER), DRIVETRAIN_POWER
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(
                mqtt_topics.DRIVETRAIN_HYBRID_ELECTRICAL_RANGE
            ),
            DRIVETRAIN_HYBRID_ELECTRICAL_RANGE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_MILEAGE_OF_DAY),
            DRIVETRAIN_MILEAGE_OF_DAY,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(
                mqtt_topics.DRIVETRAIN_MILEAGE_SINCE_LAST_CHARGE
            ),
            DRIVETRAIN_MILEAGE_SINCE_LAST_CHARGE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_CHARGING_TYPE),
            DRIVETRAIN_CHARGING_TYPE,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_CHARGER_CONNECTED),
            DRIVETRAIN_CHARGER_CONNECTED,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(
                mqtt_topics.DRIVETRAIN_REMAINING_CHARGING_TIME
            ),
            DRIVETRAIN_REMAINING_CHARGING_TIME,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(
                mqtt_topics.DRIVETRAIN_LAST_CHARGE_ENDING_POWER
            ),
            DRIVETRAIN_LAST_CHARGE_ENDING_POWER,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_TOTAL_BATTERY_CAPACITY),
            REAL_TOTAL_BATTERY_CAPACITY,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_CHARGING_CABLE_LOCK),
            DRIVETRAIN_CHARGING_CABLE_LOCK,
        )
        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.BMS_CHARGE_STATUS),
            BMS_CHARGE_STATUS,
        )
        expected_topics = {
            "/vehicles/vin10000000000000/drivetrain/charging",
            "/vehicles/vin10000000000000/drivetrain/current",
            "/vehicles/vin10000000000000/drivetrain/voltage",
            "/vehicles/vin10000000000000/drivetrain/power",
            "/vehicles/vin10000000000000/obc/current",
            "/vehicles/vin10000000000000/obc/voltage",
            "/vehicles/vin10000000000000/drivetrain/hybrid_electrical_range",
            "/vehicles/vin10000000000000/drivetrain/mileageOfTheDay",
            "/vehicles/vin10000000000000/drivetrain/mileageSinceLastCharge",
            "/vehicles/vin10000000000000/drivetrain/chargingType",
            "/vehicles/vin10000000000000/drivetrain/chargerConnected",
            "/vehicles/vin10000000000000/drivetrain/remainingChargingTime",
            "/vehicles/vin10000000000000/refresh/lastChargeState",
            "/vehicles/vin10000000000000/drivetrain/totalBatteryCapacity",
            "/vehicles/vin10000000000000/drivetrain/lastChargeEndingPower",
            "/vehicles/vin10000000000000/drivetrain/batteryHeating",
            "/vehicles/vin10000000000000/drivetrain/chargingCableLock",
            "/vehicles/vin10000000000000/bms/chargeStatus",
            "/vehicles/vin10000000000000/refresh/period/charging",
        }
        assert expected_topics == set(self.publisher.map.keys())

    # Note: The closer the decorator is to the function definition, the earlier it is in the parameter list
    async def test_should_not_publish_same_data_twice(self) -> None:
        with patch.object(
            self.saicapi, "get_vehicle_charging_management_data"
        ) as mock_get_vehicle_charging_management_data:
            mock_get_vehicle_charging_management_data.return_value = (
                get_mock_charge_management_data_resp()
            )
            with patch.object(
                self.saicapi, "get_vehicle_status"
            ) as mock_get_vehicle_status:
                mock_get_vehicle_status.return_value = get_mock_vehicle_status_resp()

                await self.vehicle_handler.update_vehicle_status()
                vehicle_mqtt_map = dict(self.publisher.map.items())
                self.publisher.map.clear()

                await self.vehicle_handler.update_charge_status()
                charge_data_mqtt_map = dict(self.publisher.map.items())
                self.publisher.map.clear()

        common_data = set(vehicle_mqtt_map.keys()).intersection(
            set(charge_data_mqtt_map.keys())
        )

        assert len(common_data) == 0, (
            f"Some topics have been published from both car state and BMS state: {common_data!s}"
        )

    async def test_soc_kwh_published_after_full_cycle(self) -> None:
        with (
            patch.object(self.saicapi, "get_vehicle_status") as mock_get_vehicle_status,
            patch.object(
                self.saicapi, "get_vehicle_charging_management_data"
            ) as mock_get_charge,
        ):
            mock_get_vehicle_status.return_value = get_mock_vehicle_status_resp()
            mock_get_charge.return_value = get_mock_charge_management_data_resp()

            _, vehicle_result = await self.vehicle_handler.update_vehicle_status()
            _, charge_result = await self.vehicle_handler.update_charge_status()

        self.publisher.map.clear()
        self.vehicle_state.update_data_conflicting_in_vehicle_and_bms(
            vehicle_result, charge_result
        )

        self.assert_mqtt_topic(
            TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_SOC_KWH),
            DRIVETRAIN_SOC_KWH,
        )

    async def test_soc_kwh_fallback_when_realtime_power_missing(self) -> None:
        charge_resp = get_mock_charge_management_data_resp()
        charge_resp.rvsChargeStatus.realtimePower = None  # type: ignore[union-attr]

        with (
            patch.object(self.saicapi, "get_vehicle_status") as mock_get_vehicle_status,
            patch.object(
                self.saicapi, "get_vehicle_charging_management_data"
            ) as mock_get_charge,
        ):
            mock_get_vehicle_status.return_value = get_mock_vehicle_status_resp()
            mock_get_charge.return_value = charge_resp

            _, vehicle_result = await self.vehicle_handler.update_vehicle_status()
            _, charge_result = await self.vehicle_handler.update_charge_status()

        self.publisher.map.clear()
        self.vehicle_state.update_data_conflicting_in_vehicle_and_bms(
            vehicle_result, charge_result
        )

        soc_kwh_topic = TestVehicleHandler.get_topic(mqtt_topics.DRIVETRAIN_SOC_KWH)
        assert soc_kwh_topic in self.publisher.map
        # Fallback: DRIVETRAIN_SOC_BMS (96.3%) * 64.0 kWh ≈ 61.6 kWh
        assert self.publisher.map[soc_kwh_topic] == pytest.approx(61.6, abs=0.1)

    def assert_mqtt_topic(self, topic: str, value: Any) -> None:
        mqtt_map = self.publisher.map
        if topic in mqtt_map:
            if isinstance(value, float) or isinstance(mqtt_map[topic], float):
                assert value == pytest.approx(mqtt_map[topic], abs=0.1)
            else:
                assert value == mqtt_map[topic]
        else:
            self.fail(f"MQTT map does not contain topic {topic}")

    @staticmethod
    def get_topic(sub_topic: str) -> str:
        return f"/vehicles/{VIN}/{sub_topic}"

    async def test_cached_status_polling_publishes_without_live_poll(self) -> None:
        cached = VehicleStatusCacheResp(
            statusTime=int(time.time()),
            basicVehicleStatus=BasicVehicleStatus(
                mileage=1234500, extendedData1=70, fuelRangeElec=2800
            ),
        )
        with (
            patch.object(
                self.saicapi, "get_vehicle_status_cached", return_value=cached
            ) as mock_cached,
            patch.object(self.saicapi, "get_vehicle_status") as mock_live,
        ):
            await self.vehicle_handler.poll_cached_status()
        mock_cached.assert_called_once_with(VIN)
        mock_live.assert_not_called()
        assert (
            self.publisher.map[f"/vehicles/{VIN}/{mqtt_topics.DRIVETRAIN_SOC}"] == 70.0
        )
        assert (
            self.vehicle_state.last_cached_status_poll
            > datetime.datetime.min.replace(tzinfo=datetime.UTC)
        )

    async def test_cached_status_polling_survives_api_errors(self) -> None:
        with patch.object(
            self.saicapi,
            "get_vehicle_status_cached",
            side_effect=RuntimeError("boom"),
        ):
            await self.vehicle_handler.poll_cached_status()
        assert (
            self.vehicle_state.last_cached_status_poll
            > datetime.datetime.min.replace(tzinfo=datetime.UTC)
        )


class TestDebugChargeStatusForNonEv(unittest.IsolatedAsyncioTestCase):
    def __create_handler(self, *, debug: bool) -> tuple[VehicleHandler, SaicApi]:
        config = Configuration()
        config.anonymized_publishing = False
        config.debug_charge_status_for_non_ev = debug
        saic_api = SaicApi(
            configuration=SaicApiConfiguration(
                username="aaa@nowhere.org",
                password="xxxxxxxxx",  # noqa: S106
            ),
            listener=None,
        )
        publisher = MessageCapturingConsolePublisher(config)
        vin_info = VinInfo()
        vin_info.vin = VIN
        vin_info.series = "ZS32 EU"
        vin_info.modelName = "ZS Hybrid+"
        vin_info.modelYear = "2024"
        vin_info.vehicleModelConfiguration = [
            VehicleModelConfiguration("BType", "Battery", "0"),
        ]
        vehicle_info = VehicleInfo(vin_info, None)
        scheduler = BlockingScheduler()
        vehicle_state = VehicleState(
            publisher, scheduler, f"/vehicles/{VIN}", vehicle_info
        )
        handler = VehicleHandler(
            config,
            ReloginHandler(relogin_relay=30, api=saic_api, scheduler=scheduler),
            saic_api,
            publisher,
            vehicle_info,
            vehicle_state,
        )
        assert not vehicle_info.is_ev
        return handler, saic_api

    async def __poll(self, *, debug: bool, charge_error: Exception | None) -> Any:
        handler, saic_api = self.__create_handler(debug=debug)
        with (
            patch.object(
                saic_api,
                "get_vehicle_status",
                return_value=get_mock_vehicle_status_resp(),
            ),
            patch.object(
                saic_api,
                "get_vehicle_charging_management_data",
                return_value=get_mock_charge_management_data_resp(),
                side_effect=charge_error,
            ) as mock_charge,
        ):
            await handler._VehicleHandler__polling()  # type: ignore[attr-defined]
        return mock_charge

    async def test_charge_status_not_requested_by_default(self) -> None:
        mock_charge = await self.__poll(debug=False, charge_error=None)

        mock_charge.assert_not_called()

    async def test_charge_status_requested_for_non_ev_when_enabled(self) -> None:
        mock_charge = await self.__poll(debug=True, charge_error=None)

        mock_charge.assert_called_once_with(VIN)

    async def test_charge_status_error_does_not_fail_the_poll(self) -> None:
        mock_charge = await self.__poll(debug=True, charge_error=RuntimeError("boom"))

        mock_charge.assert_called_once_with(VIN)
