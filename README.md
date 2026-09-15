# Quantum-Atom-Control-Kit (QuACK)

Quantum-Atom-Control-Kit is a modular FPGA-based controller for atomic physics experiments. It combines KiCad hardware designs, a SystemVerilog sequence controller, and Python software for compiling, editing, and serving timed digital and analog output sequences through [Opal Kelly FrontPanel](https://www.opalkelly.com/products/frontpanel/).

## Repository layout

| Directory | Contents and documentation |
| --- | --- |
| [hardware](hardware/README.md) | Four KiCad board projects, local libraries, and schematic PDFs |
| [firmware](firmware/README.md) | Sequence-controller HDL |
| [software](software/README.md) | Python compiler, RPyC server/registry, and offline sequence editor/visualizer |

## Related Work

This repository accompanies the manuscript **“A low-cost modular FPGA-based control system for neutral atom tweezer arrays”**.

## License
This work is released under the [CERN-OHL-P-2.0](https://cern-ohl.web.cern.ch/) or the included LICENSE file for more information.

The FPGA build depends on AMD/Xilinx Vivado IP and the Opal Kelly FrontPanel SDK. These third-party components are not included in this repository and remain subject to their respective vendor license terms.