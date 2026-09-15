"""RPyC server for the Sequence Controller FPGA."""

import importlib
import logging
import pathlib
import pickle
import threading

import pandas as pd
import rpyc
from rpyc.core.stream import SocketStream
from rpyc.utils.server import ThreadedServer

import convert
import sequence_config
import sequence_format

# Server settings. Edit these values before running this file.
HOST = "localhost"
PORT = 18862
FPGA_SERIAL = ""  # An empty serial selects the first available device.
BITSTREAM_PATH = (pathlib.Path(__file__).resolve().parents[1] / "firmware" /
                  "sequence_controller" / "build" / "sequence_controller" /
                  "sequence_controller.runs" / "impl_1" /
                  "sequence_controller_top.bit")

# Registry settings. Reserve a unique manager and device name for this server.
REGISTRY_ENABLED = True
REGISTRY_HOST = "localhost"
REGISTRY_PORT = 18861
REGISTRY_HEARTBEAT_INTERVAL_S = 10.0
REGISTRY_RETRY_INTERVAL_S = 5.0
REGISTRY_TIMEOUT_S = 3.0
REGISTRY_STARTUP_POLL_S = 0.05
MANAGER_NAME = "sequence-controller-manager"
DEVICE_NAME = "sequence-controller"
DEVICE_MODEL = "XEM7310-A200"
ADVERTISE_HOST = HOST  # Set a hostname that clients can reach.

# FrontPanel endpoints. These values must match the FPGA firmware.
PIPE_IN_ENDPOINT = 0x80
STATUS_WIRE_OUT_ENDPOINT = 0x20
RUNNING_MASK = 0x1
FRONTPANEL_SUCCESS = 0
LOG_LEVEL = logging.INFO
LOGGER = logging.getLogger(__name__)

# Channel counts and timing are defined in sequence_config.py.
# RAMP_STEP_CYCLES is 200 at a 200 MHz system clock. This gives 1 MHz updates.


@rpyc.service
class FpgaService(rpyc.Service):
    """Serve sequence commands through one shared FrontPanel device.

    Args:
        device: Optional FrontPanel-compatible device for local tests.
            None opens the device selected by FPGA_SERIAL.
    """

    def __init__(self, device=None):
        super().__init__()
        self._device_lock = threading.RLock()
        if device is None:
            frontpanel = importlib.import_module("ok")
            self.device = frontpanel.okCFrontPanel()
            self._connect_device()
        else:
            self.device = device

    def _connect_device(self):
        """Open the configured device without programming the FPGA."""
        result = self.device.OpenBySerial(FPGA_SERIAL)
        if result != FRONTPANEL_SUCCESS:
            raise ConnectionError(
                f"FrontPanel open failed with status {result}")

    def _write(self, buf):
        """Send one command and reject incomplete USB writes."""
        written = self.device.WriteToPipeIn(PIPE_IN_ENDPOINT, bytearray(buf))
        if written != len(buf):
            raise IOError(f"FrontPanel wrote {written} of {len(buf)} bytes")

    @staticmethod
    def _sequence_frame(data):
        """Restore the client's DataFrame without changing its cells or axes."""
        frame = pickle.loads(data)
        if not isinstance(frame, pd.DataFrame):
            raise TypeError("sequence payload must contain a pandas DataFrame")
        return frame

    def _write_sequence_frame(self, frame, segment, end_mode):
        """Compile a segment and send its table commands in order."""
        commands = convert.sequence_commands(frame, segment, end_mode)
        for buf in commands:
            self._write(buf)

    @rpyc.exposed
    def write_static_channels(self, data):
        """Set static outputs from a pickled list.

        Args:
            data: Pickled digital values followed by analog voltages.
                The list must contain NDIGITAL + NDAC entries.
        """
        values = pickle.loads(data)
        expected = sequence_config.NDIGITAL + sequence_config.NDAC
        if not isinstance(values, (list, tuple)) or len(values) != expected:
            raise ValueError(
                f"Static output list must contain {expected} values")
        digital = values[:sequence_config.NDIGITAL]
        analog = values[sequence_config.NDIGITAL:]
        ttl = sum(
            convert.parse_digital_cell(value) << index
            for index, value in enumerate(digital))
        codes = [sequence_format.voltage_to_code(value) for value in analog]
        commands = [convert.cmd_ttl_static(ttl)]
        commands.extend(
            convert.cmd_dac_static(index, code)
            for index, code in enumerate(codes))
        with self._device_lock:
            for command in commands:
                self._write(command)

    @rpyc.exposed
    def write_sequence(self, data, segment=0, end_mode="stop"):
        """Load one sequence segment from the client's pickled DataFrame.

        Args:
            data: Pickled sequence DataFrame.
            segment: Zero-based sequence segment.
            end_mode: Use stop for one pass. Use loop for repeated playback.

        Returns:
            None. This preserves the original write_sequence return value.
        """
        frame = self._sequence_frame(data)
        with self._device_lock:
            self._write_sequence_frame(frame, segment, end_mode)

    @rpyc.exposed
    def run_sequence(self, data, segment=0):
        """Load and start a pickled sequence without interleaved client writes.

        Returns:
            None.
        """
        frame = self._sequence_frame(data)
        with self._device_lock:
            self._write_sequence_frame(frame, segment, "stop")
            self._write(convert.cmd_start(segment))

    @rpyc.exposed
    def start_sequence(self, segment=0):
        """Start a loaded segment while TTL playback is idle."""
        if (not isinstance(segment, int) or isinstance(segment, bool) or
                not 0 <= segment < sequence_config.NSEGMENT):
            raise ValueError("segment must be an integer in "
                             f"0..{sequence_config.NSEGMENT - 1}")
        with self._device_lock:
            self._write(convert.cmd_start(segment))

    @rpyc.exposed
    def reset(self):
        """Clear TTL outputs and request DAC mid-scale. Retain sequence RAM."""
        with self._device_lock:
            self._write(convert.cmd_reset())

    @rpyc.exposed
    def stop_sequence(self):
        """Stop at the next loop terminator and hold the final TTL state."""
        with self._device_lock:
            self._write(convert.cmd_stop())

    @rpyc.exposed
    def read_status(self):
        """Read the status WireOut. Bit zero reports TTL sequencer activity."""
        with self._device_lock:
            self.device.UpdateWireOuts()
            return int(self.device.GetWireOutValue(STATUS_WIRE_OUT_ENDPOINT))

    @rpyc.exposed
    def is_busy(self):
        """Report TTL activity independently of DAC SPI completion."""
        return bool(self.read_status() & RUNNING_MASK)

    @rpyc.exposed
    def upload_binary(self):
        """Program BITSTREAM_PATH only when a client requests it."""
        bitstream = pathlib.Path(BITSTREAM_PATH)
        if not bitstream.is_file():
            raise FileNotFoundError(bitstream)
        with self._device_lock:
            return int(self.device.ConfigureFPGA(str(bitstream)))

    @rpyc.exposed
    def disconnect(self):
        """Close the shared FrontPanel device."""
        with self._device_lock:
            self.device.Close()

    @rpyc.exposed
    def protocol_info(self):
        """Return pickled channel and timing settings for the host compiler.

        These settings describe the expected firmware configuration.
        They are not firmware-version information read from the device.
        """
        return pickle.dumps({
            "wire_format":
                "pickle",
            "digital_channels":
                sequence_config.NDIGITAL,
            "analog_channels":
                sequence_config.NDAC,
            "segments":
                sequence_config.NSEGMENT,
            "analog_range":
                f"{-sequence_config.V_REF:g} <= V < "
                f"{sequence_config.V_REF:g}",
            "analog_lsb_volts":
                sequence_config.DAC_LSB_VOLTS,
            "clock_hz":
                sequence_config.CLOCK_HZ,
            "ramp_step_cycles":
                sequence_config.RAMP_STEP_CYCLES,
            "ramp_update_hz":
                sequence_config.RAMP_UPDATE_HZ,
            "ttl_startup_delay_ns":
                sequence_config.TTL_STARTUP_DELAY_CYCLES *
                sequence_config.CLOCK_PERIOD_NS,
        })


def _registry_loop(rpc_server, stop_event):
    """Maintain registration through the original registry RPC methods.

    Each FPGA server reserves its own manager name. Device status remains
    available from read_status() and is_busy() on the FPGA endpoint.
    Registry outages are retried without stopping FPGA service requests.
    """
    while not stop_event.is_set() and not rpc_server.active:
        stop_event.wait(REGISTRY_STARTUP_POLL_S)
    while not stop_event.is_set():
        connection = None
        registered = False
        try:
            stream = SocketStream.connect(REGISTRY_HOST,
                                          REGISTRY_PORT,
                                          timeout=REGISTRY_TIMEOUT_S)
            try:
                connection = rpyc.connect_stream(
                    stream, config={"sync_request_timeout": REGISTRY_TIMEOUT_S})
            except Exception:
                stream.close()
                raise
            root = connection.root
            root.register_device_manager(MANAGER_NAME, ADVERTISE_HOST,
                                         REGISTRY_HEARTBEAT_INTERVAL_S)
            root.register_device(DEVICE_NAME, DEVICE_MODEL, MANAGER_NAME,
                                 ADVERTISE_HOST, rpc_server.port,
                                 REGISTRY_HEARTBEAT_INTERVAL_S)
            registered = True
            LOGGER.info("Registered %s through %s", DEVICE_NAME, MANAGER_NAME)
            while not stop_event.is_set():
                root.heartbeat_device_manager(MANAGER_NAME)
                root.heartbeat_device(DEVICE_NAME)
                stop_event.wait(REGISTRY_HEARTBEAT_INTERVAL_S)
        except Exception as exc:
            if not stop_event.is_set():
                LOGGER.warning("Registry connection failed. Retrying: %s", exc)
        finally:
            if connection is not None:
                if stop_event.is_set() and registered:
                    for method, name in (("unregister_device", DEVICE_NAME),
                                         ("unregister_device_manager",
                                          MANAGER_NAME)):
                        try:
                            getattr(connection.root, method)(name)
                        except Exception:
                            LOGGER.debug("Registry entry will expire: %s", name)
                connection.close()
        stop_event.wait(REGISTRY_RETRY_INTERVAL_S)


def main():
    """Start the original ThreadedServer using the constants in this file."""
    logging.basicConfig(level=LOG_LEVEL)
    service = FpgaService()
    rpc_server = None
    registration = None
    stop_event = threading.Event()
    try:
        rpc_server = ThreadedServer(service, hostname=HOST, port=PORT)
        if REGISTRY_ENABLED:
            registration = threading.Thread(target=_registry_loop,
                                            args=(rpc_server, stop_event),
                                            daemon=True)
            registration.start()
        rpc_server.start()
    finally:
        stop_event.set()
        if registration is not None:
            registration.join(timeout=4 * REGISTRY_TIMEOUT_S + 1)
        if rpc_server is not None:
            rpc_server.close()
        service.disconnect()


if __name__ == "__main__":
    main()
