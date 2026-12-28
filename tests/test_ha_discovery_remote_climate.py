from __future__ import annotations

import json

from apscheduler.schedulers.blocking import BlockingScheduler
import pytest
from saic_ismart_client_ng.api.vehicle.schema import VinInfo

from configuration import Configuration
from integrations.home_assistant.discovery import HomeAssistantDiscovery
from tests.common_mocks import VIN
from tests.mocks import MessageCapturingConsolePublisher
from vehicle import RefreshMode, VehicleState
from vehicle_info import VehicleInfo


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("vehicle_climate_max_cooling", "maxcool"),
        ("vehicle_climate_max_heating", "maxheat"),
    ],
)
def test_max_modes_are_published_as_switches(name: str, payload: str) -> None:
    config = Configuration()
    config.anonymized_publishing = False
    config.ha_discovery_prefix = "homeassistant"
    publisher = MessageCapturingConsolePublisher(config)
    vin_info = VinInfo()
    vin_info.vin = VIN
    vin_info.series = "EH32 S"
    vin_info.modelName = "MG4 Electric"
    vehicle_info = VehicleInfo(vin_info, None)
    vehicle_state = VehicleState(
        publisher, BlockingScheduler(), f"/vehicles/{VIN}", vehicle_info
    )
    # Discovery is only published once the vehicle state is complete
    vehicle_state.refresh_period_active = 30
    vehicle_state.refresh_period_inactive = 120
    vehicle_state.refresh_period_after_shutdown = 60
    vehicle_state.refresh_period_inactive_grace = 600
    vehicle_state.refresh_mode = RefreshMode.PERIODIC

    HomeAssistantDiscovery(
        vehicle_state, vehicle_info, config
    ).publish_ha_discovery_messages()

    switch = json.loads(
        publisher.map[f"homeassistant/switch/{VIN}_mg/{VIN}_{name}/config"]
    )
    assert switch["payload_on"] == payload
    assert switch["payload_off"] == "off"
    assert payload in switch["value_template"]
