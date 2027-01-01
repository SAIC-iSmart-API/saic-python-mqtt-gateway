from __future__ import annotations

import datetime
from enum import Enum, unique
import logging
import math
from typing import TYPE_CHECKING, Final

from apscheduler.triggers.cron import CronTrigger
from saic_ismart_client_ng.api.vehicle_charging import (
    ChargeCurrentLimitCode,
    ChrgMgmtDataResp,
    ScheduledBatteryHeatingResp,
    ScheduledChargingMode,
    TargetBatteryCode,
)

from configuration import StatusTimeDriftAction
from extractors import extract_electric_range, extract_soc, extract_soc_kwh
import mqtt_topics
from publisher.core import Publishable
from status_publisher.charge.chrg_mgmt_data_resp import (
    ChrgMgmtDataRespProcessingResult,
    ChrgMgmtDataRespPublisher,
)
from status_publisher.message import MessagePublisher
from status_publisher.vehicle.cached_status import (
    CachedStatusState,
    VehicleStatusCachePublisher,
    check_cached_status,
)
from status_publisher.vehicle.vehicle_status_resp import (
    VehicleStatusRespProcessingResult,
    VehicleStatusRespPublisher,
)
from utils import DEFAULT_MESSAGE_TIMEZONE

if TYPE_CHECKING:
    from collections.abc import Callable
    from zoneinfo import ZoneInfo

    from apscheduler.job import Job
    from apscheduler.schedulers.base import BaseScheduler
    from saic_ismart_client_ng.api.message.schema import MessageEntity
    from saic_ismart_client_ng.api.vehicle import (
        VehicleStatusCacheResp,
        VehicleStatusResp,
    )

    from publisher.core import Publisher
    from vehicle_info import VehicleInfo

DEFAULT_AC_TEMP = 22
PRESSURE_TO_BAR_FACTOR = 0.04
# Consecutive failed polls before the vehicle is marked offline
VEHICLE_FAILURES_BEFORE_OFFLINE = 3
# Consecutive charge data failures before charging entities are marked unavailable
CHARGE_DATA_FAILURES_BEFORE_UNAVAILABLE = 3

LOG = logging.getLogger(__name__)


@unique
class RefreshMode(Enum):
    FORCE = "force"
    CHARGING_DETECTION = "charging_detection"
    OFF = "off"
    PERIODIC = "periodic"

    @staticmethod
    def get(mode: str) -> RefreshMode:
        return RefreshMode[mode.upper()]


#: One-shot refresh modes that trigger a single refresh and revert to the previous mode.
ONE_SHOT_REFRESH_MODES: Final[frozenset[RefreshMode]] = frozenset(
    {RefreshMode.FORCE, RefreshMode.CHARGING_DETECTION}
)

#: Refresh modes that are not valid at startup and must be replaced with PERIODIC.
#: Only one-shot modes are coerced; OFF is a legitimate persistent user choice
#: (restored from retained `/set` on reconnect) and must be preserved.
INVALID_STARTUP_REFRESH_MODES: Final[frozenset[RefreshMode]] = frozenset(
    {RefreshMode.FORCE, RefreshMode.CHARGING_DETECTION}
)


@unique
class PollingPhase(Enum):
    OFF = "off"
    FORCE = "force"
    CHARGING_DETECTION = "charging_detection"
    ERROR_RECOVERY = "error_recovery"
    CHARGING = "charging"
    ACTIVE = "active"
    AFTER_SHUTDOWN = "after_shutdown"
    INACTIVE = "inactive"


class VehicleState:
    def __init__(
        self,
        publisher: Publisher,
        scheduler: BaseScheduler,
        account_prefix: str,
        vin_info: VehicleInfo,
        charge_polling_min_percent: float = 1.0,
        user_timezone: ZoneInfo | None = None,
        default_refresh_period_cached_status: int = 0,
        status_time_drift_action: StatusTimeDriftAction = StatusTimeDriftAction.REJECT,
        message_timezone: ZoneInfo = DEFAULT_MESSAGE_TIMEZONE,
    ) -> None:
        self.publisher = publisher
        self.__message_publisher = MessagePublisher(
            vin_info, publisher, account_prefix, message_timezone
        )
        self.__vehicle_response_publisher = VehicleStatusRespPublisher(
            vin_info,
            publisher,
            account_prefix,
            status_time_drift_action=status_time_drift_action,
        )
        self.__charge_response_publisher = ChrgMgmtDataRespPublisher(
            vin_info, publisher, account_prefix
        )
        self.__cached_status_publisher = VehicleStatusCachePublisher(
            vin_info, publisher, account_prefix
        )
        self.vehicle: Final[VehicleInfo] = vin_info
        self.mqtt_vin_prefix = account_prefix
        self.last_car_activity: datetime.datetime = datetime.datetime.min.replace(
            tzinfo=datetime.UTC
        )
        self.last_successful_refresh: datetime.datetime = datetime.datetime.min.replace(
            tzinfo=datetime.UTC
        )
        self.__last_failed_refresh: datetime.datetime | None = None
        self.__failed_refresh_counter = 0
        self.__consecutive_failed_refreshes = 0
        self.__failed_charge_data_counter = 0
        self.__charge_data_available: bool | None = None
        self.__refresh_period_error = 30
        self.last_car_shutdown: datetime.datetime = datetime.datetime.now(
            tz=datetime.UTC
        )
        self.last_car_vehicle_message: datetime.datetime = (
            datetime.datetime.min.replace(tzinfo=datetime.UTC)
        )
        # treat high voltage battery as active, if we don't have any other information
        self.__hv_battery_active = True
        self.__hv_battery_active_from_car = True
        self.__is_charging = False
        self._had_significant_charging_power = False
        self.refresh_period_active = -1
        self.refresh_period_inactive = -1
        self.refresh_period_after_shutdown = -1
        self.refresh_period_inactive_grace = -1
        # 0 disables reading the cached status, -1 means not configured yet
        self.refresh_period_cached_status = -1
        self.__default_refresh_period_cached_status = (
            default_refresh_period_cached_status
        )
        self.last_cached_status_poll: datetime.datetime = datetime.datetime.min.replace(
            tzinfo=datetime.UTC
        )
        self.last_live_status_time: int | None = None
        self.__last_published_status_time: int | None = None
        self.last_cached_status_time: int | None = None
        self.last_known_mileage: int | None = None
        self.target_soc: TargetBatteryCode | None = None
        self.charge_current_limit: ChargeCurrentLimitCode | None = None
        self.refresh_period_charging = 0
        self.charge_polling_min_percent = charge_polling_min_percent
        self.refresh_mode = RefreshMode.PERIODIC
        self.previous_refresh_mode = RefreshMode.PERIODIC
        self.__retained_refresh_mode_replaced = False
        self.__polling_phase: PollingPhase | None = None
        self.__remote_ac_temp: int | None = None
        self.__remote_ac_running: bool = False
        self.__remote_heated_seats_front_left_level: int = 0
        self.__remote_heated_seats_front_right_level: int = 0
        self.__scheduler = scheduler
        self.__scheduled_battery_heating_enabled = False
        self.__scheduled_battery_heating_start: datetime.time | None = None
        self.__user_timezone: ZoneInfo | None = user_timezone

    def set_refresh_period_active(self, seconds: int) -> None:
        if seconds != self.refresh_period_active:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_ACTIVE), seconds
            )
            human_readable_period = str(datetime.timedelta(seconds=seconds))
            LOG.info(
                f"Setting active query interval in vehicle handler for VIN {self.vin} to {human_readable_period}"
            )
            self.refresh_period_active = seconds
            # Recompute charging refresh period, if active refresh period is changed
            self.set_refresh_period_charging(self.refresh_period_charging)

    def set_refresh_period_inactive(self, seconds: int) -> None:
        if seconds != self.refresh_period_inactive:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_INACTIVE), seconds
            )
            human_readable_period = str(datetime.timedelta(seconds=seconds))
            LOG.info(
                f"Setting inactive query interval in vehicle handler for VIN {self.vin} to {human_readable_period}"
            )
            self.refresh_period_inactive = seconds
            # Recompute charging refresh period, if inactive refresh period is changed
            self.set_refresh_period_charging(self.refresh_period_charging)

    def set_refresh_period_charging(self, seconds: float) -> None:
        # Do not refresh more than the active period and less than the inactive one
        seconds = round(seconds)
        seconds = (
            min(max(seconds, self.refresh_period_active), self.refresh_period_inactive)
            if seconds > 0
            else 0
        )
        if seconds != self.refresh_period_charging:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_CHARGING), seconds
            )
            human_readable_period = str(datetime.timedelta(seconds=seconds))
            LOG.info(
                f"Setting charging query interval in vehicle handler for VIN {self.vin} to {human_readable_period}"
            )
            self.refresh_period_charging = seconds

    def set_refresh_period_after_shutdown(self, seconds: int) -> None:
        if seconds != self.refresh_period_after_shutdown:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_AFTER_SHUTDOWN), seconds
            )
            human_readable_period = str(datetime.timedelta(seconds=seconds))
            LOG.info(
                f"Setting after shutdown query interval in vehicle handler for VIN {self.vin} to {human_readable_period}"
            )
            self.refresh_period_after_shutdown = seconds

    def set_refresh_period_inactive_grace(
        self, refresh_period_inactive_grace: int
    ) -> None:
        if (
            self.refresh_period_inactive_grace == -1
            or self.refresh_period_inactive_grace != refresh_period_inactive_grace
        ):
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_INACTIVE_GRACE),
                refresh_period_inactive_grace,
            )
            self.refresh_period_inactive_grace = refresh_period_inactive_grace

    def set_refresh_period_cached_status(self, seconds: int) -> None:
        if seconds != self.refresh_period_cached_status:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_CACHED_STATUS), seconds
            )
            LOG.info(
                f"Setting cached status query interval in vehicle handler for VIN {self.vin} to "
                f"{'disabled' if seconds <= 0 else str(datetime.timedelta(seconds=seconds))}"
            )
            self.refresh_period_cached_status = seconds

    def update_target_soc(self, target_soc: TargetBatteryCode) -> None:
        if self.target_soc != target_soc and target_soc is not None:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.DRIVETRAIN_SOC_TARGET), target_soc.percentage
            )
            self.target_soc = target_soc

    def update_charge_current_limit(
        self, charge_current_limit: ChargeCurrentLimitCode
    ) -> None:
        if (
            self.charge_current_limit != charge_current_limit
            and charge_current_limit is not None
        ):
            try:
                self.publisher.publish_str(
                    self.get_topic(mqtt_topics.DRIVETRAIN_CHARGECURRENT_LIMIT),
                    charge_current_limit.limit,
                )
                self.charge_current_limit = charge_current_limit
            except ValueError:
                LOG.exception(f"Unhandled charge current limit {charge_current_limit}")

    def update_scheduled_charging(
        self, start_time: datetime.time, mode: ScheduledChargingMode
    ) -> None:
        scheduled_charging_job_id = f"{self.vin}_scheduled_charging"
        existing_job: Job | None = self.__scheduler.get_job(scheduled_charging_job_id)
        if mode in [
            ScheduledChargingMode.UNTIL_CONFIGURED_TIME,
            ScheduledChargingMode.UNTIL_CONFIGURED_SOC,
        ]:
            tz = self.__user_timezone
            if self.refresh_period_inactive_grace > 0:
                # Add a grace period to the start time, so that the car is not woken up too early
                now = (
                    datetime.datetime.now(tz=tz)
                    if tz
                    else datetime.datetime.now().astimezone()
                )
                dt = now.replace(
                    hour=start_time.hour,
                    minute=start_time.minute,
                    second=0,
                    microsecond=0,
                ) + datetime.timedelta(seconds=self.refresh_period_inactive_grace)
                start_time = dt.time()
            trigger = CronTrigger.from_crontab(
                f"{start_time.minute} {start_time.hour} * * *",
                timezone=tz,
            )
            tz_label = f" ({tz})" if tz else ""
            if existing_job is not None:
                existing_job.reschedule(trigger=trigger)
                LOG.info(
                    f"Rescheduled check for charging start for VIN {self.vin} at {start_time}{tz_label}"
                )
            else:
                self.__scheduler.add_job(
                    func=self.__force_refresh_for_scheduled_charging,
                    trigger=trigger,
                    name=scheduled_charging_job_id,
                    id=scheduled_charging_job_id,
                    replace_existing=True,
                )
                LOG.info(
                    f"Scheduled check for charging start for VIN {self.vin} at {start_time}{tz_label}"
                )
        elif existing_job is not None:
            existing_job.remove()
            LOG.info(f"Removed scheduled check for charging start for VIN {self.vin}")

    def is_complete(self) -> bool:
        return (
            self.refresh_period_active != -1
            and self.refresh_period_inactive != -1
            and self.refresh_period_after_shutdown != -1
            and self.refresh_period_inactive_grace != -1
            and self.refresh_mode is not None
        )

    @property
    def is_charging(self) -> bool:
        return self.__is_charging

    @is_charging.setter
    def is_charging(self, new_state: bool) -> None:
        old_state = self.__is_charging
        if old_state and not new_state and self._had_significant_charging_power:
            self.last_car_shutdown = datetime.datetime.now(tz=datetime.UTC)
            LOG.info(
                "Charging stopped for vehicle %s, resetting last_car_shutdown to %s",
                self.vin,
                self.last_car_shutdown,
            )
        if not new_state:
            self._had_significant_charging_power = False
        self.__is_charging = new_state

    def set_is_charging(self, is_charging: bool) -> None:
        self.is_charging = is_charging
        self.hv_battery_active = self.is_charging
        self.publisher.publish_bool(
            self.get_topic(mqtt_topics.DRIVETRAIN_CHARGING), self.is_charging
        )

    def update_charging_cable_lock(self, *, locked: bool) -> None:
        self.publisher.publish_bool(
            self.get_topic(mqtt_topics.DRIVETRAIN_CHARGING_CABLE_LOCK), locked
        )

    def handle_vehicle_status(
        self, vehicle_status: VehicleStatusResp
    ) -> VehicleStatusRespProcessingResult:
        processing_result = self.__vehicle_response_publisher.publish(vehicle_status)
        self.hv_battery_active_from_car = processing_result.hv_battery_active_from_car
        self.__remote_ac_running = processing_result.remote_ac_running
        if processing_result.remote_heated_seats_front_left_level is not None:
            self.__remote_heated_seats_front_left_level = (
                processing_result.remote_heated_seats_front_left_level
            )
        if processing_result.remote_heated_seats_front_right_level is not None:
            self.__remote_heated_seats_front_right_level = (
                processing_result.remote_heated_seats_front_right_level
            )
        if processing_result.raw_mileage is not None:
            self.__charge_response_publisher.update_total_mileage(
                processing_result.raw_mileage
            )
            self.last_known_mileage = max(
                processing_result.raw_mileage, self.last_known_mileage or 0
            )
        # A drifted status time is not trustworthy: recording it would make the
        # cached status checks reject every status until the clock catches up.
        if not processing_result.status_time_drifted:
            self.last_live_status_time = vehicle_status.statusTime
            if vehicle_status.statusTime is not None:
                self.__publish_status_time(vehicle_status.statusTime)
        return processing_result

    def __publish_status_time(self, status_time: int) -> None:
        """Publish when SAIC last heard from the car, never moving backwards."""
        last = self.__last_published_status_time
        if last is not None and status_time <= last:
            return
        self.__last_published_status_time = status_time
        self.__publish(
            topic=mqtt_topics.REFRESH_LAST_STATUS_TIME,
            value=datetime.datetime.fromtimestamp(status_time, tz=datetime.UTC),
        )

    def should_refresh_cached_status(self, *, ignore_vehicle_state: bool) -> bool:
        """Whether it is time to read the status SAIC has cached.

        The read does not wake the car, so it is normally done only while the
        car is inactive. `ignore_vehicle_state` is a debug aid that also reads
        while driving, charging or with the refresh mode OFF.
        """
        period = self.refresh_period_cached_status
        if period <= 0:
            return False
        now = datetime.datetime.now(tz=datetime.UTC)
        if now - self.last_cached_status_poll < datetime.timedelta(seconds=period):
            return False
        if ignore_vehicle_state:
            return True
        return (
            self.refresh_mode != RefreshMode.OFF
            and not self.is_charging
            and not self.hv_battery_active
            and self.last_car_shutdown
            + datetime.timedelta(seconds=max(self.refresh_period_inactive_grace, 0))
            <= now
        )

    def mark_cached_status_poll(self) -> None:
        self.last_cached_status_poll = datetime.datetime.now(tz=datetime.UTC)

    def handle_cached_status(self, cached: VehicleStatusCacheResp) -> bool:
        """Publish the cached status if it is plausible and newer than what we have.

        Returns True if something was published.
        """
        basic = cached.basicVehicleStatus
        LOG.info(
            f"Cached status for VIN {self.vin}: statusTime={cached.statusTime}, "
            f"mileage={basic.mileage if basic else None}, "
            f"soc={basic.extendedData1 if basic else None}, "
            f"charging={basic.extendedData2 if basic else None}, "
            f"engineStatus={basic.engineStatus if basic else None}"
        )
        rejection = check_cached_status(
            cached,
            CachedStatusState(
                last_live_status_time=self.last_live_status_time,
                last_cached_status_time=self.last_cached_status_time,
                last_known_mileage=self.last_known_mileage,
            ),
        )
        if rejection is not None:
            LOG.info(f"Ignoring cached status for VIN {self.vin}: {rejection}")
            return False

        processed = self.__cached_status_publisher.publish(cached)
        self.last_cached_status_time = processed.status_time
        self.__publish_status_time(processed.status_time)
        if processed.result.raw_mileage is not None:
            self.last_known_mileage = max(
                processed.result.raw_mileage, self.last_known_mileage or 0
            )

        # The cache only holds vehicle status values, so no BMS values here
        if (
            electric_range := extract_electric_range(processed.result, None)
        ) is not None:
            self.__publish(topic=mqtt_topics.DRIVETRAIN_RANGE, value=electric_range)
        if (soc := extract_soc(processed.result, None)) is not None:
            self.__publish(topic=mqtt_topics.DRIVETRAIN_SOC, value=soc)
        return True

    @property
    def hv_battery_active(self) -> bool:
        return self.__hv_battery_active

    @hv_battery_active.setter
    def hv_battery_active(self, new_state: bool) -> None:
        self.__hv_battery_active = new_state
        self.__publish(
            topic=mqtt_topics.DRIVETRAIN_HV_BATTERY_ACTIVE,
            value=new_state,
        )
        if new_state:
            self.notify_car_activity()

    @property
    def hv_battery_active_from_car(self) -> bool:
        return self.__hv_battery_active_from_car

    @hv_battery_active_from_car.setter
    def hv_battery_active_from_car(self, new_state: bool) -> None:
        old_state = self.__hv_battery_active_from_car
        if old_state and not new_state:
            self.last_car_shutdown = datetime.datetime.now(tz=datetime.UTC)
            LOG.info(
                f"Detected vehicle {self.vin} shutdown at {self.last_car_shutdown}"
            )
        self.__hv_battery_active_from_car = new_state

    def notify_car_activity(self) -> None:
        self.last_car_activity = datetime.datetime.now(tz=datetime.UTC)
        self.__publish(
            topic=mqtt_topics.REFRESH_LAST_ACTIVITY,
            value=self.last_car_activity,
        )

    def notify_message(self, message: MessageEntity) -> None:
        result = self.__message_publisher.publish(message)
        if result.processed:
            self.notify_car_activity()

    def should_refresh(self) -> bool:
        match self.refresh_mode:
            case RefreshMode.OFF:
                LOG.debug(f"Refresh mode is OFF, skipping vehicle {self.vin} refresh")
                self.__publish_polling_phase(PollingPhase.OFF)
                return False
            case RefreshMode.FORCE:
                LOG.debug(f"Refresh mode is FORCE, forcing vehicle {self.vin} refresh")
                self.__publish_polling_phase(PollingPhase.FORCE)
                self.__restore_previous_refresh_mode(RefreshMode.FORCE)
                return True
            case RefreshMode.CHARGING_DETECTION:
                LOG.debug(
                    f"Refresh mode is CHARGING_DETECTION, resetting last_car_shutdown "
                    f"and forcing vehicle {self.vin} refresh"
                )
                self.__publish_polling_phase(PollingPhase.CHARGING_DETECTION)
                self.last_car_shutdown = datetime.datetime.now(tz=datetime.UTC)
                self.__restore_previous_refresh_mode(RefreshMode.CHARGING_DETECTION)
                return True
            # RefreshMode.PERIODIC is treated like default
            case other:
                LOG.debug(
                    f"Refresh mode is {other}, checking for other vehicle {self.vin} conditions"
                )
                return self.__should_do_periodic_refresh()

    def __should_do_periodic_refresh(self) -> bool:
        last_actual_poll = self.last_successful_refresh
        if self.last_failed_refresh is not None:
            last_actual_poll = max(last_actual_poll, self.last_failed_refresh)
        # Try refreshing even if we last failed as long as the last_car_activity is newer
        if self.last_car_activity > last_actual_poll:
            LOG.debug(
                f"Polling vehicle {self.vin} as last_car_activity is newer than last_actual_poll."
                f" {self.last_car_activity} > {last_actual_poll}"
            )
            self.__publish_polling_phase(PollingPhase.ACTIVE)
            return True
        if self.last_failed_refresh is not None:
            threshold = datetime.datetime.now(tz=datetime.UTC) - datetime.timedelta(
                seconds=float(self.refresh_period_error)
            )
            result: bool = self.last_failed_refresh < threshold
            LOG.debug(f"Gateway failed refresh previously. Should refresh: {result}")
            self.__publish_polling_phase(PollingPhase.ERROR_RECOVERY)
            return result
        if self.is_charging and self.refresh_period_charging > 0:
            result = self.last_successful_refresh < datetime.datetime.now(
                tz=datetime.UTC
            ) - datetime.timedelta(seconds=float(self.refresh_period_charging))
            LOG.debug(f"HV battery is charging. Should refresh: {result}")
            self.__publish_polling_phase(PollingPhase.CHARGING)
            return result
        if self.hv_battery_active:
            result = self.last_successful_refresh < datetime.datetime.now(
                tz=datetime.UTC
            ) - datetime.timedelta(seconds=float(self.refresh_period_active))
            LOG.debug(f"HV battery is active. Should refresh: {result}")
            self.__publish_polling_phase(PollingPhase.ACTIVE)
            return result
        last_shutdown_plus_refresh = self.last_car_shutdown + datetime.timedelta(
            seconds=float(self.refresh_period_inactive_grace)
        )
        if last_shutdown_plus_refresh > datetime.datetime.now(tz=datetime.UTC):
            result = self.last_successful_refresh < datetime.datetime.now(
                tz=datetime.UTC
            ) - datetime.timedelta(seconds=float(self.refresh_period_after_shutdown))
            LOG.debug(
                f"Refresh grace period after shutdown has not passed. Should refresh: {result}"
            )
            self.__publish_polling_phase(PollingPhase.AFTER_SHUTDOWN)
            return result
        result = self.last_successful_refresh < datetime.datetime.now(
            tz=datetime.UTC
        ) - datetime.timedelta(seconds=float(self.refresh_period_inactive))
        LOG.debug(
            f"HV battery is inactive and refresh period after shutdown is over. Should refresh: {result}"
        )
        self.__publish_polling_phase(PollingPhase.INACTIVE)
        return result

    def mark_successful_refresh(self) -> None:
        self.last_successful_refresh = datetime.datetime.now(tz=datetime.UTC)
        self.last_failed_refresh = None
        self.__consecutive_failed_refreshes = 0
        self.publisher.publish_str(self.get_topic(mqtt_topics.AVAILABLE), "online")

    def mark_charge_data_received(self) -> None:
        self.__failed_charge_data_counter = 0
        self.__publish_charge_data_available(available=True)

    def mark_charge_data_failed(self) -> None:
        self.__failed_charge_data_counter += 1
        if self.__failed_charge_data_counter >= CHARGE_DATA_FAILURES_BEFORE_UNAVAILABLE:
            self.__publish_charge_data_available(available=False)
            # The vehicle status keeps answering but the BMS data does not, so
            # we can no longer tell the car is charging. Keeping the last
            # charging interval would wake the car on that cadence until the
            # BMS answers again, which drains the 12V battery (issue #510).
            if self.is_charging or self.refresh_period_charging > 0:
                LOG.warning(
                    "VIN %s: no charge data for %d consecutive polls, "
                    "assuming charging has stopped",
                    self.vin,
                    self.__failed_charge_data_counter,
                )
                self.is_charging = False
                # Not set_is_charging(): that would also publish the HV battery
                # as inactive while the car may still be driving
                self.publisher.publish_bool(
                    self.get_topic(mqtt_topics.DRIVETRAIN_CHARGING), False
                )
                self.set_refresh_period_charging(0)

    def __publish_charge_data_available(self, *, available: bool) -> None:
        if self.__charge_data_available == available:
            return
        self.__charge_data_available = available
        self.publisher.publish_str(
            self.get_topic(mqtt_topics.DRIVETRAIN_CHARGING_DATA_AVAILABLE),
            "online" if available else "offline",
        )

    def mark_failed_refresh(self, *, force_offline: bool = False) -> None:
        self.last_failed_refresh = datetime.datetime.now(tz=datetime.UTC)
        self.__consecutive_failed_refreshes += 1
        # Tolerate a few intermittent failures before flipping entities to unavailable
        if (
            force_offline
            or self.__consecutive_failed_refreshes >= VEHICLE_FAILURES_BEFORE_OFFLINE
        ):
            self.publisher.publish_str(self.get_topic(mqtt_topics.AVAILABLE), "offline")

    @property
    def refresh_period_error(self) -> int:
        return self.__refresh_period_error

    @property
    def last_failed_refresh(self) -> datetime.datetime | None:
        return self.__last_failed_refresh

    @last_failed_refresh.setter
    def last_failed_refresh(self, value: datetime.datetime | None) -> None:
        self.__last_failed_refresh = value
        if value is None:
            self.__failed_refresh_counter = 0
            self.__refresh_period_error = self.refresh_period_active
        elif self.__refresh_period_error < self.refresh_period_inactive:
            self.__refresh_period_error = round(
                min(
                    self.refresh_period_active * (2**self.__failed_refresh_counter),
                    self.refresh_period_inactive,
                )
            )
            self.__failed_refresh_counter = self.__failed_refresh_counter + 1
            self.publisher.publish_datetime(
                self.get_topic(mqtt_topics.REFRESH_LAST_ERROR), value
            )
        self.publisher.publish_int(
            self.get_topic(mqtt_topics.REFRESH_PERIOD_ERROR),
            self.__refresh_period_error,
        )

    def configure_missing(self) -> None:
        if self.refresh_period_active == -1:
            self.set_refresh_period_active(30)
        if self.refresh_period_after_shutdown == -1:
            self.set_refresh_period_after_shutdown(120)
        if self.refresh_period_inactive == -1:
            # in seconds (Once a day to protect your 12V battery)
            self.set_refresh_period_inactive(86400)
        if self.refresh_period_inactive_grace == -1:
            self.set_refresh_period_inactive_grace(600)
        if self.refresh_period_cached_status == -1:
            self.set_refresh_period_cached_status(
                self.__default_refresh_period_cached_status
            )
        if self.__remote_ac_temp is None:
            self.set_ac_temperature(DEFAULT_AC_TEMP)
        # Make sure the only refresh mode that is not supported at start is RefreshMode.PERIODIC
        if self.refresh_mode in INVALID_STARTUP_REFRESH_MODES:
            self.set_refresh_mode(
                RefreshMode.PERIODIC,
                f"initial gateway startup from an invalid state {self.refresh_mode}",
            )

    def republish_command_states(self) -> None:
        """Unconditionally publish all command entity values to MQTT.

        This bypasses change detection so that retained messages are restored
        after a broker or Home Assistant restart.
        """
        if self.refresh_period_active != -1:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_ACTIVE),
                self.refresh_period_active,
            )
        if self.refresh_period_inactive != -1:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_INACTIVE),
                self.refresh_period_inactive,
            )
        if self.refresh_period_after_shutdown != -1:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_AFTER_SHUTDOWN),
                self.refresh_period_after_shutdown,
            )
        if self.refresh_period_inactive_grace != -1:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_INACTIVE_GRACE),
                self.refresh_period_inactive_grace,
            )
        if self.refresh_period_cached_status != -1:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_CACHED_STATUS),
                self.refresh_period_cached_status,
            )
        if self.refresh_period_charging > 0:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.REFRESH_PERIOD_CHARGING),
                self.refresh_period_charging,
            )
        if self.refresh_mode is not None:
            self.publisher.publish_str(
                self.get_topic(mqtt_topics.REFRESH_MODE),
                self.refresh_mode.value,
            )
        if self.__remote_ac_temp is not None:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.CLIMATE_REMOTE_TEMPERATURE),
                self.__remote_ac_temp,
            )
        if self.target_soc is not None:
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.DRIVETRAIN_SOC_TARGET),
                self.target_soc.percentage,
            )
        if self.charge_current_limit is not None:
            self.publisher.publish_str(
                self.get_topic(mqtt_topics.DRIVETRAIN_CHARGECURRENT_LIMIT),
                self.charge_current_limit.limit,
            )

    def handle_charge_status(
        self, charge_info_resp: ChrgMgmtDataResp
    ) -> ChrgMgmtDataRespProcessingResult:
        result = self.__charge_response_publisher.publish(charge_info_resp)

        if result.scheduled_charging is not None:
            self.update_scheduled_charging(
                result.scheduled_charging.start_time, result.scheduled_charging.mode
            )

        if result.charge_current_limit is not None:
            self.update_charge_current_limit(result.charge_current_limit)

        if result.target_soc is not None:
            self.update_target_soc(result.target_soc)

        # We are charging if the BMS tells us so
        self.is_charging = result.is_charging or False

        if self.is_charging and result.power is not None and result.power < -1:
            # Mark that we've seen significant charging power (> 1kW)
            self._had_significant_charging_power = True
            # Only compute a dynamic refresh period if we have detected at least 1kW of power during charging
            time_for_1pct = (
                36.0 * result.real_total_battery_capacity / abs(result.power)
            )
            time_for_min_pct = math.ceil(
                self.charge_polling_min_percent * time_for_1pct
            )
            # It doesn't make sense to refresh less often than the estimated time for completion
            if (
                result.remaining_charging_time is not None
                and result.remaining_charging_time > 0
            ):
                computed_refresh_period = float(
                    min(result.remaining_charging_time, time_for_min_pct)
                )
            else:
                computed_refresh_period = time_for_1pct
            self.set_refresh_period_charging(computed_refresh_period)
        elif not self.is_charging:
            # Reset the charging refresh period if we detected we are no longer charging
            self.set_refresh_period_charging(0)
        elif self.refresh_period_charging < self.refresh_period_after_shutdown:
            # Charging with insignificant power (< 1kW, e.g. OBC trickle/maintenance).
            # Use at least the after-shutdown period to avoid polling at the active rate (30s)
            # indefinitely, which wastes API quota and can drain the 12V battery.
            self.set_refresh_period_charging(self.refresh_period_after_shutdown)

        return result

    def update_data_conflicting_in_vehicle_and_bms(
        self,
        vehicle_status: VehicleStatusRespProcessingResult,
        charge_status: ChrgMgmtDataRespProcessingResult | None,
    ) -> None:
        # Deduce if the car is awake or not
        hv_battery_active = self.is_charging or self.hv_battery_active_from_car
        LOG.debug(
            f"Vehicle {self.vin} hv_battery_active={hv_battery_active}. "
            f"is_charging={self.is_charging} "
            f"hv_battery_active_from_car={self.hv_battery_active_from_car}"
        )
        self.hv_battery_active = hv_battery_active

        # We can read those from either the BMS or the Vehicle Info
        electric_range = extract_electric_range(vehicle_status, charge_status)
        if electric_range is not None:
            self.__publish(
                topic=mqtt_topics.DRIVETRAIN_RANGE,
                value=electric_range,
            )

        soc = extract_soc(vehicle_status, charge_status)
        if soc is not None:
            self.__publish(
                topic=mqtt_topics.DRIVETRAIN_SOC,
                value=soc,
            )

        soc_kwh = extract_soc_kwh(charge_status, soc)
        if soc_kwh is not None:
            self.__publish(
                topic=mqtt_topics.DRIVETRAIN_SOC_KWH,
                value=soc_kwh,
            )

    @property
    def user_timezone(self) -> ZoneInfo | None:
        return self.__user_timezone

    def update_user_timezone(self, tz: ZoneInfo) -> None:
        self.__user_timezone = tz

    def handle_scheduled_battery_heating_status(
        self, scheduled_battery_heating_status: ScheduledBatteryHeatingResp | None
    ) -> None:
        if scheduled_battery_heating_status:
            is_enabled = scheduled_battery_heating_status.is_enabled
            if is_enabled:
                start_time = scheduled_battery_heating_status.decode_start_time(
                    self.__user_timezone
                )
            else:
                start_time = self.__scheduled_battery_heating_start
        else:
            start_time = self.__scheduled_battery_heating_start
            is_enabled = False

        self.update_scheduled_battery_heating(start_time, is_enabled)

    def update_scheduled_battery_heating(
        self, start_time: datetime.time | None, enabled: bool
    ) -> bool:
        changed = False
        if self.__scheduled_battery_heating_start != start_time:
            self.__scheduled_battery_heating_start = start_time
            changed = True
        if self.__scheduled_battery_heating_enabled != enabled:
            self.__scheduled_battery_heating_enabled = enabled
            changed = True

        computed_mode = (
            "on"
            if start_time is not None and self.__scheduled_battery_heating_enabled
            else "off"
        )
        computed_start_time = (
            start_time.strftime("%H:%M") if start_time is not None else "00:00"
        )
        self.publisher.publish_json(
            self.get_topic(mqtt_topics.DRIVETRAIN_BATTERY_HEATING_SCHEDULE),
            {"mode": computed_mode, "startTime": computed_start_time},
        )
        return changed

    def get_topic(self, sub_topic: str) -> str:
        return f"{self.mqtt_vin_prefix}/{sub_topic}"

    def __publish_polling_phase(self, phase: PollingPhase) -> None:
        if self.__polling_phase == phase:
            return
        self.__polling_phase = phase
        self.publisher.publish_str(
            self.get_topic(mqtt_topics.REFRESH_POLLING_PHASE), phase.value
        )

    async def __force_refresh_for_scheduled_charging(self) -> None:
        # Must be a coroutine: AsyncIOScheduler runs sync jobs in a worker thread,
        # where we can't touch the MQTT publisher or the polling state safely.
        self.set_refresh_mode(RefreshMode.FORCE, "check for scheduled charging start")

    def set_refresh_mode(
        self, mode: RefreshMode, cause: str, *, from_command: bool = False
    ) -> None:
        if from_command:
            self.__retained_refresh_mode_replaced = mode in ONE_SHOT_REFRESH_MODES
        if mode is not None and (
            self.refresh_mode is None or self.refresh_mode != mode
        ):
            new_mode_value = mode.value
            LOG.info("Setting refresh mode to %s due to %s", new_mode_value, cause)
            self.publisher.publish_str(
                self.get_topic(mqtt_topics.REFRESH_MODE), new_mode_value
            )
            # Make sure we never store one-shot modes as previous refresh mode
            if self.refresh_mode not in ONE_SHOT_REFRESH_MODES:
                self.previous_refresh_mode = self.refresh_mode
            self.refresh_mode = mode
            LOG.debug("Refresh mode set to %s due to %s", self.refresh_mode, cause)

    def __restore_previous_refresh_mode(self, one_shot_mode: RefreshMode) -> None:
        self.set_refresh_mode(
            self.previous_refresh_mode,
            f"restoring of previous refresh mode after a {one_shot_mode.name} execution",
        )
        if self.__retained_refresh_mode_replaced:
            # Home Assistant retains the `/set` command, so the one-shot replaced the
            # persistent mode on the broker. Put it back, or it is lost on restart.
            # Only now: we receive our own message, which would cancel the one-shot.
            self.__retained_refresh_mode_replaced = False
            self.publisher.publish_str(
                self.get_topic(mqtt_topics.REFRESH_MODE_SET), self.refresh_mode.value
            )

    @property
    def is_heated_seats_running(self) -> bool:
        return (
            self.__remote_heated_seats_front_right_level
            + self.__remote_heated_seats_front_left_level
        ) > 0

    @property
    def remote_heated_seats_front_left_level(self) -> int:
        return self.__remote_heated_seats_front_left_level

    def update_heated_seats_front_left_level(self, level: int) -> bool:
        if not self.__check_heated_seats_level(level):
            return False
        changed = self.__remote_heated_seats_front_left_level != level
        self.__remote_heated_seats_front_left_level = level
        return changed

    @property
    def remote_heated_seats_front_right_level(self) -> int:
        return self.__remote_heated_seats_front_right_level

    def update_heated_seats_front_right_level(self, level: int) -> bool:
        if not self.__check_heated_seats_level(level):
            return False
        changed = self.__remote_heated_seats_front_right_level != level
        self.__remote_heated_seats_front_right_level = level
        return changed

    def __check_heated_seats_level(self, level: int) -> bool:
        if not self.vehicle.has_heated_seats:
            return False
        if self.vehicle.has_level_heated_seats and not (0 <= level <= 3):
            msg = f"Invalid heated seat level {level}. Range must be from 0 to 3 inclusive"
            raise ValueError(msg)
        if self.vehicle.has_on_off_heated_seats and not (0 <= level <= 1):
            msg = f"Invalid heated seat level {level}. Range must be from 0 to 1 inclusive"
            raise ValueError(msg)
        return True

    def get_remote_ac_temperature(self) -> int:
        return self.__remote_ac_temp or DEFAULT_AC_TEMP

    def set_ac_temperature(self, temp: int) -> bool:
        temp = max(
            self.vehicle.min_ac_temperature,
            min(self.vehicle.max_ac_temperature, temp),
        )
        if self.__remote_ac_temp != temp:
            self.__remote_ac_temp = temp
            LOG.info("Updating remote AC temperature to %d", temp)
            self.publisher.publish_int(
                self.get_topic(mqtt_topics.CLIMATE_REMOTE_TEMPERATURE), temp
            )
            return True
        return False

    def get_ac_temperature_idx(self) -> int:
        return self.vehicle.get_ac_temperature_idx(self.get_remote_ac_temperature())

    def update_battery_capacity(self, new_capacity: float) -> None:
        self.vehicle.custom_battery_capacity = new_capacity

    @property
    def is_remote_ac_running(self) -> bool:
        return self.__remote_ac_running

    def __publish[V: Publishable](
        self,
        *,
        topic: str,
        value: V | None,
        validator: Callable[[V], bool] = lambda _: True,
        no_prefix: bool = False,
    ) -> tuple[bool, V | None]:
        if value is None or not validator(value):
            return False, None
        actual_topic = topic if no_prefix else self.get_topic(topic)
        self.publisher.publish(actual_topic, value)
        return True, value

    @property
    def vin(self) -> str:
        return self.vehicle.vin
