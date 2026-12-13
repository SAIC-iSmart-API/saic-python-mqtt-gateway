from __future__ import annotations

from dataclasses import dataclass
import datetime
import logging
from typing import TYPE_CHECKING, Final, override

from saic_ismart_client_ng.api.vehicle import VehicleStatusResp

from configuration import StatusTimeDriftAction
from exceptions import MqttGatewayException, VehicleStatusDriftException
import mqtt_topics
from status_publisher import VehicleDataPublisher
from status_publisher.vehicle.basic_vehicle_status import (
    BasicVehicleStatusProcessingResult,
    BasicVehicleStatusPublisher,
)
from status_publisher.vehicle.gps_position import (
    GpsPositionProcessingResult,
    GpsPositionPublisher,
)

if TYPE_CHECKING:
    from saic_ismart_client_ng.api.schema import GpsPosition
    from saic_ismart_client_ng.api.vehicle import BasicVehicleStatus

    from publisher.core import Publisher
    from vehicle_info import VehicleInfo


_INVALID_TIMESTAMPS: Final = frozenset({0, 2147483647})
LOG = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True)
class VehicleStatusRespProcessingResult:
    hv_battery_active_from_car: bool
    remote_ac_running: bool
    remote_heated_seats_front_right_level: int | None
    remote_heated_seats_front_left_level: int | None
    fuel_range_elec: int | None
    raw_soc: int | None
    raw_mileage: int | None
    gps_position: GpsPosition | None
    # True when the status time was too far from now and could not be trusted
    status_time_drifted: bool = False


class VehicleStatusRespPublisher(
    VehicleDataPublisher[VehicleStatusResp, VehicleStatusRespProcessingResult]
):
    def __init__(
        self,
        vin: VehicleInfo,
        publisher: Publisher,
        mqtt_vehicle_prefix: str,
        status_time_drift_action: StatusTimeDriftAction = StatusTimeDriftAction.REJECT,
    ) -> None:
        super().__init__(vin, publisher, mqtt_vehicle_prefix)
        self.__status_time_drift_action: Final = status_time_drift_action
        self.__gps_position_publisher: Final[GpsPositionPublisher] = (
            GpsPositionPublisher(vin, publisher, mqtt_vehicle_prefix)
        )
        self.__basic_vehicle_status_publisher: Final[BasicVehicleStatusPublisher] = (
            BasicVehicleStatusPublisher(vin, publisher, mqtt_vehicle_prefix)
        )

    @override
    def publish(
        self, vehicle_status: VehicleStatusResp
    ) -> VehicleStatusRespProcessingResult:
        status_time = vehicle_status.statusTime
        if status_time is None or status_time in _INVALID_TIMESTAMPS:
            msg = f"Vehicle status has invalid timestamp: {status_time}"
            raise VehicleStatusDriftException(msg)

        vehicle_status_time = datetime.datetime.fromtimestamp(
            status_time, tz=datetime.UTC
        )
        now_time = datetime.datetime.now(tz=datetime.UTC)
        vehicle_status_drift = abs(now_time - vehicle_status_time)
        gps_position = vehicle_status.gpsPosition
        status_time_drifted = False

        if vehicle_status_drift > datetime.timedelta(minutes=15):
            msg = f"Vehicle status time drifted more than 15 minutes from current time: {vehicle_status_drift}. Server reported {vehicle_status_time}"
            if self.__status_time_drift_action is StatusTimeDriftAction.REJECT:
                raise VehicleStatusDriftException(msg)
            LOG.warning("%s. Keeping basic vehicle status but dropping GPS data", msg)
            gps_position = None
            status_time_drifted = True

        basic_vehicle_status = vehicle_status.basicVehicleStatus
        if basic_vehicle_status:
            return self.__on_basic_vehicle_status(
                basic_vehicle_status,
                gps_position,
                status_time_drifted=status_time_drifted,
            )
        msg = f"Missing basic vehicle status data: {basic_vehicle_status}. We'll mark this poll as failed"
        raise MqttGatewayException(msg)

    def __on_basic_vehicle_status(
        self,
        basic_vehicle_status: BasicVehicleStatus,
        gps_position: GpsPosition | None,
        *,
        status_time_drifted: bool,
    ) -> VehicleStatusRespProcessingResult:
        basic_vehicle_status_result = self.__basic_vehicle_status_publisher.publish(
            basic_vehicle_status
        )

        if gps_position:
            self.__on_gps_position(basic_vehicle_status_result, gps_position)

        self._publish(
            topic=mqtt_topics.REFRESH_LAST_VEHICLE_STATE,
            value=datetime.datetime.now(tz=datetime.UTC),
        )

        return VehicleStatusRespProcessingResult(
            hv_battery_active_from_car=basic_vehicle_status_result.hv_battery_active_from_car,
            remote_ac_running=basic_vehicle_status_result.remote_ac_running,
            remote_heated_seats_front_left_level=basic_vehicle_status_result.remote_heated_seats_front_left_level,
            remote_heated_seats_front_right_level=basic_vehicle_status_result.remote_heated_seats_front_right_level,
            raw_soc=basic_vehicle_status_result.raw_soc,
            fuel_range_elec=basic_vehicle_status_result.fuel_rage_elec,
            raw_mileage=basic_vehicle_status_result.raw_mileage,
            gps_position=gps_position,
            status_time_drifted=status_time_drifted,
        )

    def __on_gps_position(
        self,
        basic_vehicle_status_result: BasicVehicleStatusProcessingResult,
        gps_position: GpsPosition,
    ) -> None:
        gps_position_result = self.__gps_position_publisher.publish(gps_position)
        self.__fuse_data(basic_vehicle_status_result, gps_position_result)

    def __fuse_data(
        self,
        basic_vehicle_status_result: BasicVehicleStatusProcessingResult,
        gps_position_result: GpsPositionProcessingResult,
    ) -> None:
        gps_speed = gps_position_result.speed
        is_parked = basic_vehicle_status_result.is_parked
        if gps_speed is not None and is_parked:
            gps_speed = 0.0

        self._publish(topic=mqtt_topics.LOCATION_SPEED, value=gps_speed)
