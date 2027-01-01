from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, override
import unittest
from unittest.mock import AsyncMock

from apscheduler.schedulers.blocking import BlockingScheduler
from saic_ismart_client_ng.api.vehicle.schema import VinInfo

from configuration import Configuration
from handlers.vehicle_command import VehicleCommandHandler
import mqtt_topics
from publisher.log_publisher import ConsolePublisher
from tests.common_mocks import VIN
from vehicle import RefreshMode, VehicleState
from vehicle_info import VehicleInfo

if TYPE_CHECKING:
    from publisher.core import WirePayload

MQTT_TOPIC = "saic"
VEHICLE_PREFIX = f"vehicles/{VIN}"
SET_TOPIC = f"{VEHICLE_PREFIX}/{mqtt_topics.REFRESH_MODE_SET}"


class _Broker:
    """Keeps the retained `/set` message across gateway restarts."""

    def __init__(self) -> None:
        self.retained_set: str | None = None
        self.undelivered: list[str] = []

    def publish_set(self, payload: str, *, retain: bool) -> None:
        if retain:
            self.retained_set = payload
        self.undelivered.append(payload)


class _BrokerPublisher(ConsolePublisher):
    def __init__(self, broker: _Broker) -> None:
        super().__init__(Configuration())
        self.__broker = broker

    @override
    def internal_publish(
        self, key: str, value: WirePayload | None, *, retain: bool = True
    ) -> None:
        if key == SET_TOPIC:
            self.__broker.publish_set(str(value), retain=retain)


class _Gateway:
    def __init__(self, broker: _Broker) -> None:
        self.broker = broker
        self.state = VehicleState(
            _BrokerPublisher(broker),
            BlockingScheduler(),
            VEHICLE_PREFIX,
            VehicleInfo(VinInfo(vin=VIN), None),
        )
        self.__handler = VehicleCommandHandler(
            vehicle_state=self.state,
            saic_api=AsyncMock(),
            relogin_handler=AsyncMock(),
            mqtt_topic=MQTT_TOPIC,
            vehicle_prefix=VEHICLE_PREFIX,
        )

    @classmethod
    async def start(cls, broker: _Broker) -> _Gateway:
        gateway = cls(broker)
        broker.undelivered.clear()
        if broker.retained_set is not None:
            await gateway.__receive(broker.retained_set, retained=True)
        gateway.state.configure_missing()
        return gateway

    async def __receive(self, payload: str, *, retained: bool) -> None:
        await self.__handler.handle_mqtt_command(
            topic=f"{MQTT_TOPIC}/{SET_TOPIC}", payload=payload, retained=retained
        )

    async def deliver(self) -> None:
        while self.broker.undelivered:
            await self.__receive(self.broker.undelivered.pop(0), retained=False)

    async def command(self, payload: str, *, retain: bool = True) -> None:
        self.broker.publish_set(payload, retain=retain)
        await self.deliver()


class TestRefreshModePersistence(unittest.IsolatedAsyncioTestCase):
    async def test_persistent_mode_survives_restart_after_one_shot(self) -> None:
        for persistent, one_shot in itertools.product(
            ("off", "periodic"), ("force", "charging_detection")
        ):
            with self.subTest(persistent=persistent, one_shot=one_shot):
                broker = _Broker()
                gateway = await _Gateway.start(broker)
                await gateway.command(persistent)
                await gateway.command(one_shot)

                assert gateway.state.should_refresh()
                await gateway.deliver()
                assert gateway.state.refresh_mode.value == persistent

                restarted = await _Gateway.start(broker)
                assert restarted.state.refresh_mode.value == persistent

    async def test_one_shot_is_not_cancelled_before_it_runs(self) -> None:
        gateway = await _Gateway.start(_Broker())
        await gateway.command("off")
        await gateway.command("force")

        assert gateway.state.refresh_mode is RefreshMode.FORCE
        assert gateway.state.should_refresh()
        await gateway.deliver()
        assert not gateway.state.should_refresh()

    async def test_mode_set_before_the_one_shot_runs_wins(self) -> None:
        broker = _Broker()
        gateway = await _Gateway.start(broker)
        await gateway.command("force")
        await gateway.command("off")

        assert not gateway.state.should_refresh()
        assert broker.retained_set == "off"

    async def test_internal_force_does_not_publish_a_command(self) -> None:
        broker = _Broker()
        gateway = await _Gateway.start(broker)
        gateway.state.set_refresh_mode(RefreshMode.FORCE, "internal")

        assert gateway.state.should_refresh()
        assert broker.undelivered == []
        assert broker.retained_set is None
