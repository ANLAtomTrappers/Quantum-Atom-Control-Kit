# Hardware

This directory contains the circuit design sources and schematic exports for
Quantum-Atom-Control-Kit. Use **KiCad 10.0**.

## Board projects

| Project | Function |
| --- | --- |
| [quack_main](KiCAD/quack_main/quack_main.kicad_pro) | FPGA carrier and daughterboard connectors |
| [quack_analog](KiCAD/quack_analog/quack_analog.kicad_pro) | 5 populated analog output channels plus 1 optional channel circuit |
| [quack_din](KiCAD/quack_din/quack_din.kicad_pro) | 8 digital inputs |
| [quack_dout](KiCAD/quack_dout/quack_dout.kicad_pro) | 16 digital outputs |

## Schematic PDFs

The [schematics](schematics/) directory contains exports dated April 2026 for
PCB version 3.0:

- [Main board](schematics/quack_main.pdf)
- [Analog outputs](schematics/quack_analog.pdf)
- [Digital inputs](schematics/quack_din.pdf)
- [Digital outputs](schematics/quack_dout.pdf)