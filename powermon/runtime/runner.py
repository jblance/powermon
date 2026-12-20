import asyncio
import time
import logging
from typing import List

from powermon.daemons import Daemon
from powermon.domain import Device
from powermon.mqttbroker import MqttBroker

log = logging.getLogger(__name__)

MIN_SLEEP_SECONDS = 0.2
MAX_SLEEP_SECONDS = 5.0


class RuntimeState:
    def __init__(self) -> None:
        self.running = True

    def stop(self) -> None:
        self.running = False


async def run_worker(
    config,
    *,
    once: bool = False,
    force_tasks: bool = False,
) -> None:
    """
    Main runtime worker.

    - Runs continuously by default
    - Scheduling is entirely task-based
    - No global loop or cadence
    """

    state = RuntimeState()

    mqtt_broker = MqttBroker.from_config(config.mqttbroker)
    daemon = Daemon.from_config(config=config.daemon)

    devices: List[Device] = await Device.from_configs(
        config.devices,
        mqtt_broker=mqtt_broker,
    )

    daemon.initialize()
    for device in devices:
        await device.initialize()

    rechecking = False
    try:
        while state.running:
            daemon.watchdog()

            # Force only the initial pass, as promised by --force-tasks.
            for device in devices:
                await device.run_tasks(force=force_tasks)
            force_tasks = False

            if once:
                break

            deadlines = (device.next_due_timestamp() for device in devices)
            next_due = min((ts for ts in deadlines if ts is not None), default=None)
            sleep_for = MAX_SLEEP_SECONDS
            if next_due is not None:
                # Another device may have become due during I/O. Yield and
                # recheck once, but throttle a persistently overdue loop.
                sleep_for = max(0.0, min(MAX_SLEEP_SECONDS, next_due - time.time()))
                if rechecking and sleep_for == 0:
                    sleep_for = MIN_SLEEP_SECONDS
            rechecking = sleep_for == 0
            await asyncio.sleep(sleep_for)

    finally:
        log.info("Shutting down runtime")

        for device in devices:
            await device.finalize()

        mqtt_broker.stop()
        daemon.stop()
