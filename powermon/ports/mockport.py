"""Replay PI30 protocol fixtures without physical equipment."""
import logging

from powermon.commands.reading import Reading
from powermon.commands.reading_definition import ReadingDefinition
from powermon.commands.result import Result
from powermon.domain.task import Task
from powermon.protocols.decoding import decode_all, extract_raw
from powermon.protocols.pi30.fixtures import FIXTURES

from ._types import PortType
from .port import Port

log = logging.getLogger("mock")


class MockPort(Port):
    """ mock port object - responds with test data (if configured in the protocol) """
    def __init__(self, response_number, protocol):
        self.port_type = PortType.MOCK
        super().__init__(protocol=protocol)

        self.response_number = response_number
        self.connected = False

    def __str__(self) -> str:
        return f"{self.__class__.__name__}: {self.response_number=}"

    def __repr__(self) -> str:
        """ Returns representation of the port that allows eval(port.__repr__()) to rebuild object"""
        return f"MockPort(response_number='{self.response_number}', protocol='{self.protocol.protocol_id}')"

    @classmethod
    async def from_config(cls, config, protocol, serial_number) -> "MockPort":
        log.debug("building mock port. config:%s", config)
        return cls(response_number=config.response_number, protocol=protocol)

    def is_connected(self) -> bool:
        log.debug("Mock port is connected")
        return True

    async def connect(self) -> bool:
        log.debug("Mock port connected")
        self.connected = True
        return True


    async def disconnect(self) -> None:
        log.debug("Mock port disconnected")
        self.connected = False

    async def get_response(self, task: Task) -> bytes:
        samples = FIXTURES.get(task.command_definition.command_id, ())
        index = self.response_number if self.response_number is not None else 0
        if not 0 <= index < len(samples):
            raise ValueError(f"No fixture {index} for {task.command_definition.command_id}")
        return samples[index].raw_response

    async def execute_task(self, task: Task) -> Result:
        """Replay a read-only PI30 response through the registry decoder."""
        command = task.command_definition
        if command.side_effects or command.parameters:
            raise ValueError("Only read-only fixture queries are supported")
        frame = self.protocol.framing
        task.full_command = command.request.build(crc_func=frame.crc_func)
        raw = await self.get_response(task)
        frame.validate(raw)
        frame.verify_crc(raw)
        parsed = command.response.parse(frame.strip(raw))
        values = decode_all(parsed, command.readings)
        readings = []
        for key, value in values.items():
            spec = command.readings[key]
            definition = ReadingDefinition(
                index=spec.index, description=spec.label, unit=spec.unit,
                response_type=None, device_class=None, state_class=None, icon=None,
            )
            readings.append(Reading(extract_raw(parsed, spec), value, definition))
        return Result(task, raw, [], decoded_readings=readings)
