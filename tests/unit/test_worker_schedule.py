"""Run the worker with a controlled clock and no physical equipment."""
import asyncio
from datetime import datetime, time as datetime_time, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from powermon.runtime import runner
from powermon.config import PowermonConfig
from powermon.domain import Device, TaskConfig
from powermon.domain.task import Task
from powermon.domain.triggers import Trigger


def sample(trigger):
    config = TaskConfig(command="QPIGS", trigger=trigger)
    return Task(config.command, Trigger.from_config(config.trigger), [Mock()], config)


def device(*tasks):
    port = AsyncMock()
    return Device("inverter", None, None, None, port=port, tasks=list(tasks))


def run(devices, *, ticks=1, force=False, once=False, cost=0, start=100.0):
    clock = [start]
    delays = []
    state = runner.RuntimeState()

    async def wait(delay):
        delays.append(delay)
        clock[0] += delay
        if len(delays) == ticks:
            state.stop()

    async def read(task):
        clock[0] += cost
        return task.get_command()

    for dev in devices:
        dev.port.execute_task.side_effect = read

    with (patch.object(Device, "from_configs", return_value=devices),
          patch.object(runner, "RuntimeState", return_value=state),
          patch.object(runner, "asyncio", SimpleNamespace(sleep=wait)),
          patch("time.time", side_effect=lambda: clock[0])):
        asyncio.run(runner.run_worker(PowermonConfig(devices=[]), once=once, force_tasks=force))
    for dev in devices:
        dev.port.disconnect.assert_awaited_once()
    return delays


def test_once_delivers_to_each_output():
    task = sample({"seconds": 10})
    task.outputs.append(Mock())
    dev = device(task)
    assert run([dev], once=True) == []
    for output in task.outputs:
        output.process.assert_called_once_with(command=task, result="QPIGS", device=dev)


def test_nearest_deadline_across_devices():
    a, b = sample({"seconds": 2}), sample({"seconds": 3})
    assert run([device(a), device(b)], ticks=4) == [2, 1, 1, 2]
    assert a.outputs[0].process.call_count == 3
    assert b.outputs[0].process.call_count == 2


def test_force_only_first_pass_never_disabled():
    slow, off = sample({"seconds": 60}), sample("disabled")
    slow.trigger.last_run = 95
    slow.trigger.next_run = 155
    assert run([device(slow, off)], ticks=3, force=True) == [5, 5, 5]
    slow.outputs[0].process.assert_called_once()
    off.outputs[0].process.assert_not_called()


def test_once_trigger_expires():
    task = sample("once")
    assert run([device(task)], ticks=3) == [5, 5, 5]
    task.outputs[0].process.assert_called_once()


@pytest.mark.parametrize("cost, delay", [(0.75, 1.25), (1.875, 0.125)])
def test_io_time_counts_towards_interval(cost, delay):
    task = sample({"seconds": 2})
    assert run([device(task)], cost=cost) == [delay]


def test_empty_device_sleeps():
    assert run([device()]) == [5]


def test_daily_trigger_waits_for_its_deadline():
    start = datetime(2026, 1, 12, 11, 59, 58)
    noon = start.replace(hour=12, minute=0, second=0)
    with patch("powermon.domain.triggers.trigger_at.datetime") as dates:
        dates.time = datetime_time
        dates.timedelta = timedelta
        dates.datetime.now.side_effect = [start, noon]
        task = sample({"at": "12:00:00"})
        assert run([device(task)], ticks=2, start=start.timestamp()) == [2, 5]
    task.outputs[0].process.assert_called_once()
    assert task.trigger.next_run == (noon + timedelta(days=1)).timestamp()


def test_other_device_becomes_due_during_io():
    first, second = sample({"seconds": 2}), sample({"seconds": 10})
    first.trigger.last_run = 98.5
    first.trigger.next_run = 100.5
    assert run([device(first), device(second)], ticks=2, cost=0.75) == [0, 1.25]
    first.outputs[0].process.assert_called_once()


def test_continuous_overrun_backs_off_instead_of_spinning():
    task = sample({"seconds": 2})
    assert run([device(task)], ticks=2, cost=3) == [0, 0.2]


def test_device_logging_lists_configured_tasks():
    dev = device(sample({"seconds": 5}))
    assert "QPIGS" in str(dev)
    assert "tasks=" in repr(dev)
