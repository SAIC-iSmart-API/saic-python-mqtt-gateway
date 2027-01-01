from __future__ import annotations

import pytest
from saic_ismart_client_ng.api.vehicle import BasicVehicleStatus
from saic_ismart_client_ng.api.vehicle.schema import VinInfo

from configuration import Configuration
import mqtt_topics
from status_publisher.vehicle.basic_vehicle_status import BasicVehicleStatusPublisher
from tests.common_mocks import VIN
from tests.mocks import MessageCapturingConsolePublisher
from vehicle_info import VehicleInfo

VEHICLE_PREFIX = f"vehicles/{VIN}"
TOPIC = f"{VEHICLE_PREFIX}/{mqtt_topics.DRIVETRAIN_AUXILIARY_BATTERY_VOLTAGE}"


def _published_voltage(series: str, raw: int | None) -> float | None:
    config = Configuration()
    config.anonymized_publishing = False
    capturing_publisher = MessageCapturingConsolePublisher(config)
    vehicle_info = VehicleInfo(VinInfo(vin=VIN, series=series), None)
    BasicVehicleStatusPublisher(
        vehicle_info, capturing_publisher, VEHICLE_PREFIX
    ).publish(BasicVehicleStatus(batteryVoltage=raw))
    return capturing_publisher.map.get(TOPIC)


@pytest.mark.parametrize("series", ["AH4EM L", "AH4EM S"])
@pytest.mark.parametrize(
    ("raw", "monitor"),
    [
        # Parked
        (94, 12.57),
        (95, 12.68),
        (97, 12.79),
        # DC charging
        (104, 13.38),
        # Driving
        (106, 13.47),
        (108, 13.63),
        (118, 14.61),
    ],
)
def test_mg4_urban_matches_battery_monitor(
    series: str, raw: int, monitor: float
) -> None:
    # Readings of a battery monitor on the 12V battery of an MG4 Urban:
    # https://github.com/townsmcp/mg-saic-ha/issues/407
    assert _published_voltage(series, raw) == pytest.approx(monitor, abs=0.15)


@pytest.mark.parametrize("series", ["EH32 S", "MZS3E S", "ZS EV S", ""])
def test_other_series_are_not_corrected(series: str) -> None:
    assert _published_voltage(series, 124) == 12.4


@pytest.mark.parametrize("raw", [None, 0, -128])
def test_invalid_voltage_is_not_published(raw: int | None) -> None:
    assert _published_voltage("AH4EM S", raw) is None
