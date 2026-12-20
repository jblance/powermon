""" device.py """
# import gettext
import logging
from typing import List, Optional

from powermon.ports import Port

from ..mqttbroker import MqttBroker
from . import DeviceConfig
from .task import Task

# Set-up logger
log = logging.getLogger("Device")


class Device:
    """
    The device object has information about the device - the name, model and serial number of the device
    The object also defines the port and protocol that is used to communicate with the device
    Each task has its own trigger and outputs.
    """
    # def __init__(self, name: str, serial_number: str = "", model: str = "", manufacturer: str = "", port: Port = None):
    @classmethod 
    async def from_configs(cls, configs: List[DeviceConfig], mqtt_broker: Optional[MqttBroker] = None) -> List['Device']:
        """Builds a list of Device objects from a list of DeviceConfig objects"""
        devices: List[Device] = []
        for config in configs:
            device: Device = await cls.from_config(config)
            device.mqtt_broker = mqtt_broker
            # add Tasks to device Task list
            for task_config in config.tasks:
                log.info("Adding task, config: %s", task_config)
                # print('Task_config', Task_config)
                device.add_task(Task.from_config(task_config))
            devices.append(device)
        return devices

    @classmethod
    async def from_config(cls, config: DeviceConfig):
        _device: Device = cls(name=config.name, serial_number=config.serial_number, model=config.model, manufacturer=config.manufacturer)
        _device.config = config
        _device.port = await Port.from_device_config(config=config)
        return _device


    def __init__(self, name: str, serial_number: Optional[str], model: Optional[str], manufacturer: Optional[str], port: Optional[Port] = None, tasks: Optional[List[Task]] = None, mqtt_broker: Optional[MqttBroker] = None):
        self.config: Optional[DeviceConfig] = None
        self.name: str = name
        self.serial_number: Optional[str] = serial_number
        self.model: Optional[str] = model
        self.manufacturer: Optional[str] = manufacturer
        self.port: Optional[Port] = port
        self.tasks: list[Task] = [] if tasks is None else tasks
        self.mqtt_broker: Optional[MqttBroker] = mqtt_broker
        self.adhoc_commands: list = []

    def __str__(self):
        commands = [task.command_str for task in self.tasks]
        return f"Device: {self.name=}, {self.model=}, tasks={commands}"

    def __repr__(self):
        return (f"Device(name={self.name!r}, serial_number={self.serial_number!r}, "
                f"model={self.model!r}, manufacturer={self.manufacturer!r}, "
                f"port={self.port!r}, tasks={self.tasks!r})")

    @property
    def mqtt_broker(self) -> MqttBroker:
        """ the mqtt_broker object """
        return self._mqtt_broker


    @mqtt_broker.setter
    def mqtt_broker(self, mqtt_broker):
        log.debug("Setting mqtt_broker to: %s", mqtt_broker)
        self._mqtt_broker = mqtt_broker
        # If we are setting an actual broker object also set callback for adhoc commands
        if isinstance(mqtt_broker, MqttBroker) and mqtt_broker.adhoc_topic is not None:
            log.info("Subscribing to adhoc_topic: %s", mqtt_broker.adhoc_topic)
            mqtt_broker.subscribe(topic=mqtt_broker.adhoc_topic, callback=self.adhoc_command_cb)


    # def adhoc_command_cb(self, client, userdata, msg):
    #     """ callback for adhoc command messages """
    #     log.debug("received message on %s, with payload: %s", msg.topic, msg.payload)
    #     # build command object
    #     command_code = msg.payload.decode()
    #     adhoc_command = Command.from_code(command_code)
    #     adhoc_command.command_definition = self.port.protocol.get_command_definition(command_code)
    #     # add to adhoc queue
    #     log.info("adding adhoc command: %s", adhoc_command)
    #     self.adhoc_commands.append(adhoc_command)


    def add_task(self, task: Task) -> None:
        """ add task to list of tasks """
        if task is None:
            return
        # do Task processing - eg find definition
        #
        task.command_definition = self.port.protocol.commands[task.get_command()]
        self.tasks.append(task)


    # def add_command(self, command: 'Command') -> None:
    #     """add a command to the devices' list of commands

    #     Args:
    #         command (Command): Command object to add to list
    #     """
    #     if command is None:
    #         return
    #     # get command definition from protocol
    #     try:
    #         command.command_definition = self.port.protocol.get_command_definition(command.code)
    #     except CommandDefinitionMissing as ex:
    #         log.warning("Could not find a definition for command: %s", command.code)
    #         log.debug("Exception was %r", ex)
    #         return

    #     # append to commands list
    #     self.commands.append(command)
    #     log.debug("added command (%s), command list length: %i", command, len(self.commands))


    async def initialize(self):
        """Device initialization activities"""
        log.info("initializing device")


    async def finalize(self):
        """Device finalization activities"""
        log.info("finalizing device: %s", self.name)
        # close connection on port
        await self.port.disconnect()

    # async def run_adhoc_commands(self):
    #     """ check for any adhoc commands in the queue and run them """
    #     # check for any adhoc commands
    #     while len(self.adhoc_commands) > 0:
    #         # get the oldest adhoc command
    #         adhoc_command = self.adhoc_commands.pop(0)
    #         # run command
    #         log.info("Running adhoc command: %s", adhoc_command)
    #         try:
    #             # run command
    #             result: Result = await self.port.run_command(adhoc_command)
    #             log.info("Got result: %s", result)
    #         except Exception as exception:  # pylint: disable=W0718
    #             # specific errors need to incorporated into Result as part of the processing
    #             # so any exceptions at this stage will be truely unexpected
    #             log.error("Error decoding result: %s", exception)
    #             raise exception
    #         # process result
    #         # Currently using JSON format, one message per parameter
    #         #   eg:  powermon/adhoc_commands QPI
    #         #        powermon/adhoc_results {"data_name": "protocol_id", "data_value": "PI30", "data_unit": ""}
    #         _formatter = get_formatter(FormatterType.JSON)({})
    #         # publish result
    #         payload = _formatter.format(command=None, result=result, device_info=None)
    #         log.debug("Payload: %s", payload)
    #         for item in payload:
    #             self.mqtt_broker.post_adhoc_result(item)


    def next_due_timestamp(self) -> Optional[float]:
        """Find the earliest active deadline without advancing the triggers."""
        deadlines = (task.trigger.next_run for task in self.tasks)
        return min((ts for ts in deadlines if ts is not None), default=None)

    async def run_tasks(self, force=False):
        """Dispatch enabled tasks in order, scheduling from the start of I/O."""
        for task in self.tasks:
            trigger = task.trigger
            if not trigger.enabled or not (force or trigger.is_due()):
                continue
            log.info("Processing task: %s", task)
            trigger.touch()
            result = await self.port.execute_task(task)
            for output in task.outputs:
                output.process(command=task, result=result, device=self)
