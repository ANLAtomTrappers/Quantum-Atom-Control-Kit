# Software

The software compiles sequence tables for the XEM7310-A200 firmware and provides an RPyC server and a Qt sequence editor/visualizer. The default configuration is 32 digital channels, 12 DAC channels, and 6 FPGA segments.

| File | Purpose and settings |
| --- | --- |
| `fpga_server.py` | Hardware RPC service |
| `registry.py` | Registry |
| `sequence_config.py` | Shared channel counts, table widths, 200 MHz clock, 1 MHz ramp rate, and board voltage range |
| `convert.py` | Offline compiler and 16-byte command builders |
| `sequence_format.py` | Validation, DAC quantization, and JSON import/export |
| `fpga_seq.py` | Offline editor/visualizer |

## Install

Use Python 3.10 or newer. The retained server uses the FrontPanel 5.x API. Install a compatible 5.x SDK from [Opal Kelly Pins](https://pins.opalkelly.com/downloads), selecting the package for your OS, Python version, and CPU architecture. SDK access requires an approved registered customer account. Install its USB drivers and follow its platform setup instructions. Check the [5.x platform support table](https://docs.opalkelly.com/fpsdk/fp5-release-notes/).

For a local installation, find the Python binding directory in the official SDK. Copy `ok.py` and the matching native module together into `Quantum-Atom-Control-Kit/software/`:

| Platform | Local Python files |
| --- | --- |
| Windows | `software/ok.py` and `software/_ok.pyd` |
| Linux | `software/ok.py` and `software/_ok.so` |
| macOS | `software/ok.py` and the SDK's matching `software/_ok.so` |

## Quick Start and Registry

Start the registry:

```sh
python software/registry.py
```

Start the FPGA server in the second terminal after installing the FrontPanel bindings and connecting the FPGA:

```sh
python software/fpga_server.py
```

The registry defaults to `localhost:18861`. The FPGA server defaults to `localhost:18862`. These scripts use settings defined in their files. Starting the FPGA server opens the device but does not program it. Configure `BITSTREAM_PATH` and call `upload_binary()` explicitly when FPGA programming is required. A return value of `0` indicates success.

The FPGA server registers automatically once its RPC listener is active. It registers an example manager named `sequence-controller-manager` and a device named `sequence-controller`. The manager record identifies this process by hostname. The device record contains its model and hostname together with its RPC port and manager name.

The registry provides address discovery and lease tracking. Heartbeats do not upload FPGA operating status. Clients query the registry and then connect directly to the FPGA server:

```python
import json

import rpyc

with rpyc.connect("localhost", 18861) as connection:
    devices = json.loads(connection.root.list_devices())
    managers = json.loads(connection.root.list_device_managers())
    device = devices["sequence-controller"]
```

## Sequence visualizer

Each segment has an independent tab and JSON file. The visible rows are channels. The visible columns are sequence points. Internally, the DataFrame retains the server's orientation: row 0 contains `Time`, `D1`–`D32`, or `A1`–`A12`, and each later row contains a hold time and channel values. Channel display names can be edited separately from these hardware channel identifiers. New channels start with `UND` and must be assigned an available hardware channel before saving.

- Digital cells contain `0` or `1`.
- Analog cells contain voltages within the configured DAC range. Arrow-key increments in the analog editor move by one DAC code.
- "Ramp" marks a starting voltage with `>` and requires a later numeric endpoint. "Bypass" stores a bare `>` and extends the preceding ramp through that point. A red dot identifies both forms in the table.
- Removing a ramp replaces its following bypass cells with the start voltage. Save validation checks that each remaining ramp has an endpoint.
- The `+` tab creates another segment. It does not allocate or upload FPGA memory.