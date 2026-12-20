"""Configured PI30 polling with the built-in mock port, no real I/O."""
import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from powermon.runtime.runner import run_worker
from powermon.config import PowermonConfig
from powermon.domain import Device
from powermon.exceptions import InvalidCRC
from powermon.mqttbroker import MqttBroker
from powermon.ports.mockport import MockPort
from powermon.protocols.pi30.fixtures import QPIGS_FIXTURES


def config(index=0, command="QPIGS"):
    return PowermonConfig.model_validate({
        "devices": [{
            "port": {"type": "mock", "protocol": "pi30", "response_number": index},
            "tasks": [{
                "command": command,
                "outputs": [
                    {"type": "screen", "format": {"type": "simple", "filter": "^battery_voltage$"}},
                    {"type": "mqtt", "topic": "test/pv", "format": {"type": "json", "filter": "^pv_input_power$"}},
                ],
            }],
        }],
    })


@pytest.mark.parametrize("index,power,volts", [(0, 856, 57.5), (1, 879, 54.5)])
def test_distinct_readings_reach_both_outputs(index, power, volts, capsys):
    with patch.object(MqttBroker, "publish") as publish:
        asyncio.run(run_worker(config(index), once=True))
    assert capsys.readouterr().out.strip() == f"battery_voltage={volts}V"
    publish.assert_called_once()
    assert publish.call_args.kwargs["topic"] == "test/pv"
    assert json.loads(publish.call_args.kwargs["payload"]) == {
        "data_name": "pv_input_power", "data_value": power, "data_unit": "W",
    }


@pytest.mark.parametrize("index", [-1, 99])
def test_missing_fixture_does_not_substitute_a_random_reading(index):
    with patch.object(MqttBroker, "publish") as publish:
        with pytest.raises(ValueError, match="No fixture"):
            asyncio.run(run_worker(config(index), once=True))
        publish.assert_not_called()


def test_rejects_corrupt_frame_before_output():
    raw = QPIGS_FIXTURES[0].raw_response.replace(b"00856", b"00857")
    with (patch.object(MockPort, "get_response", AsyncMock(return_value=raw)),
          patch.object(MqttBroker, "publish") as publish):
        with pytest.raises(InvalidCRC):
            asyncio.run(run_worker(config(), once=True))
        publish.assert_not_called()


def test_no_setter_replay():
    with patch.object(MockPort, "get_response") as read:
        with pytest.raises(ValueError, match="read-only"):
            asyncio.run(run_worker(config(command="PBDV"), once=True))
        read.assert_not_called()


def test_next_poll_decodes_fresh_measurement():
    async def poll():
        cfg = config()
        broker = MqttBroker.from_config(cfg.mqttbroker)
        dev, = await Device.from_configs(cfg.devices, mqtt_broker=broker)
        with patch.object(broker, "publish") as publish:
            await dev.run_tasks()
            dev.port.response_number = 1
            await dev.run_tasks(force=True)
        return [json.loads(call.kwargs["payload"])["data_value"]
                for call in publish.call_args_list]

    assert asyncio.run(poll()) == [856, 879]
