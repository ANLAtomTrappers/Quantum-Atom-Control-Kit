# Firmware

The sequence controller schedules TTL output states and DAC codes for experiments requiring repeatable timing. Commands arrive through FrontPanel PipeIn 0x80. WireOut 0x20 reports whether a TTL sequence is running.

| Setting | Current configuration |
| --- | --- |
| FPGA board | Opal Kelly XEM7310-A200 |
| FPGA part | xc7a200tfbg484-1 |
| Top module | sequence_controller_top |
| System clock | 200 MHz |
| Digital outputs | 32, on connector groups J6 and J7 |
| DAC outputs | 12 AD5542 interfaces, on J1, J2, and part of J3 |
| Sequence segments | 6, indexed 0 through 5 |
| TTL storage | 512 entries per segment |
| DAC storage | 1,024 words per channel per segment |
| Ramp update interval | 200 system-clock cycles |
| Initial TTL output offset | 144 system-clock cycles |

## Files

All implementation paths below are relative to `firmware/sequence_controller/`:

- `sequence_controller.tcl`: Vivado project creation.
- `boards/`: XEM7310-A200 board definition, pin map, and presets.
- `src/hdl/`: synthesizable SystemVerilog modules.
- `src/ip/`: FrontPanel, command FIFO, and sequence RAM configurations (`.xci`).
- `constrs/quack.xdc`: pin assignments and timing constraints.
- `ip_repo/opal_kelly/`: locally installed FrontPanel IP; ignored by Git.
- `build/`: generated Vivado project and build products.

## Configuration

`NDigital`, `NDac`, and `NSegment` parameterize the top module. The checked-in IP configurations and constraints support the defaults shown above. Changing these parameters also requires matching the memory geometry, port constraints, and host command packing.

Both TTL and DAC output ports are exposed. LDAC is unconnected at the top module and must be tied low in the circuit. Reset clears TTL outputs and requests DAC mid-scale code 0x8000. Its voltage depends on the external analog circuit.

A stop command finishes the current loop iteration and holds the outputs. It does not reset the DACs. See the protocol for the distinction between stop and reset and for command sequencing requirements.

The XDC defines each DAC driver's 50 MHz clock as a generated clock derived from the 200 MHz system clock. All twelve remain synchronous with the system clock. The FrontPanel clock family is asynchronous to that group.

## Build requirements

Use **Vivado 2025.1** with Artix-7 device support. The generated project is named `sequence_controller`, with top module `sequence_controller_top`.

| Dependency | Configuration |
| --- | --- |
| FrontPanel Subsystem | `FrontPanel-Subsystem-v1.0.5` |
| Board files | `opalkelly.com:xem7310-a200:part0:1.0` |
| Block Memory Generator | 8.4, revision 11 |
| FIFO Generator | 13.2, revision 13 |

### Install the FrontPanel IP

1. Open the official [Opal Kelly downloads page](https://pins.opalkelly.com/downloads).
2. Under FrontPanel Vivado IP Cores' Distribution, download
   **`FrontPanel-Vivado-IP-Dist-v1.0.5.zip`**, matching the checked-in XCI.
3. Extract the archive and copy its complete `FrontPanel-Subsystem-v1.0.5`
   directory, including its supporting files, into the location below.

```text
Quantum-Atom-Control-Kit/
  firmware/
    sequence_controller/
      ip_repo/
        opal_kelly/
          FrontPanel-Subsystem-v1.0.5/
```

See Opal Kelly's [IP installation guide](https://docs.opalkelly.com/fphdl/vivado-ip-core/getting-started/add-ip-cores-distribution-to-vivado/).

### Create the project

From the repository root, using a shell with Vivado on `PATH`:

```sh
cd firmware/sequence_controller
vivado -mode batch -source sequence_controller.tcl
```

Alternatively, run `source /path/to/sequence_controller.tcl` in the Vivado Tcl console. Relative project paths are resolved from the setup script's location. The generated project is:

```text
build/sequence_controller/sequence_controller.xpr
```

The Tcl imports copies of HDL, IP configurations, and constraints into the project. Later edits to `src/hdl/`, `src/ip/`, or `constrs/` do not automatically refresh those copies. Recreate the project in a fresh build directory or refresh the imported sources before rebuilding. Move aside an existing build first.

## Sequence controller protocol

This section describes the implemented RTL protocol for the default `NDigital=32`, `NDac=12`, and `NSegment=6` configuration.

### Transport and status

FrontPanel PipeIn 0x80 receives commands of exactly 16 bytes. Send each 128-bit command most significant byte first. The top module swaps the bytes in each 32-bit FIFO word, and `command_buffer` assembles four words most significant word first.

Bits `[127:120]` contain the opcode. Unused bits should be zero. Commands have no checksum, acknowledgement, or firmware range validation. The input FIFO holds 512 32-bit words and does not expose full/backpressure status to the host. Host software must pace uploads to avoid overflow.

WireOut 0x20, bit 0, is the TTL sequencer's `running` state. Other bits are zero. LED 0 is active low while running. LEDs 1 through 7 remain inactive.

### Commands

| Opcode | Operation | Payload bits |
| --- | --- | --- |
| 1 | Start segment | Segment `[2:0]` |
| 2 | Write TTL table | Entry `[75:0]`, address `[84:76]`, segment `[87:85]` |
| 3 | Set static TTL outputs | Output bits `[31:0]` |
| 4–15 | Write DAC channel 0–11 table | Word `[31:0]`, address `[41:32]`, segment `[44:42]` |
| 16–27 | Set static DAC channel 0–11 code | Code `[15:0]` |
| 28 | Reset sequencers | None |
| 29 | Stop at a loop boundary | None |

Segment indices must be 0–5. TTL addresses are 0–511 within each segment. DAC addresses are 0–1023. Table addresses concatenate the segment and entry indices. All channels start from the same segment number. Unknown opcodes are ignored.

For other channel counts, the timed DAC opcodes begin at 4, static DAC opcodes begin at `4 + NDac`, reset is `4 + 2*NDac`, and stop is `5 + 2*NDac`. TTL entry width is `28 + NDigital + NDac + 4`; the address and segment fields immediately follow the entry. Memory and constraints must also be adapted.

### TTL table

The physical RAM stores 108-bit words. The default payload occupies the low 76 bits and the remaining bits are zero-filled by the decoder.

| Bits | Field |
| --- | --- |
| `[27:0]` | Duration in 200 MHz clock ticks |
| `[59:28]` | 32 TTL output bits |
| `[71:60]` | 12 DAC advance triggers |
| `[75:72]` | Marker |

| Marker low bits | Meaning |
| --- | --- |
| `01` | Normal timed entry |
| `10` | Loop to the beginning of the current segment |
| `00` | Stop and hold outputs |
| `11` | Reserved |

Begin each segment with a normal timed entry. Use durations of at least four ticks: the controller prefetches the next entry when three ticks remain. Zero durations underflow the counter.

A loop terminator rewinds the TTL table and re-arms the DACs, including the startup wait. Consequently, looping includes a restart interval in addition to the timed entry durations. A stop request is latched and prevents the next loop restart.

The reserved marker can be used to handshake with an additional state machine for in-loop decision making.

### DAC table

Each DAC channel has its own 32-bit table. Bit 31 selects the word type.

- Immediate, bit 31 = 0: send the low 16 bits once and advance one word.
- Ramp, bit 31 = 1: read the following four-word descriptor.

| Word offset | Contents |
| --- | --- |
| 0 | Bit 31 = 1; start code in `[15:0]` |
| 1 | Number of DAC updates in `[27:0]` |
| 2 | Remainder in `[31:16]`; unsigned slope magnitude in `[15:0]` |
| 3 | Target code in `[15:0]` (bit 31 may mark the start of a chained ramp) |

Use at least two updates and keep the complete descriptor within the segment. The first update sends the start code, intermediate updates use the slope and remainder accumulator, and the last update is forced to the target code.

The implemented accumulator starts at the remainder. At an intermediate step, if the accumulator is at least the interval count (update count minus one), the increment magnitude is `slope + 1` and the interval count is subtracted. Otherwise, the increment magnitude is `slope`. The remainder is then added for the next step. The increment sign follows the comparison of target and start codes. For N updates, the host uses `divmod(abs(target-start), N-1)` to obtain slope and remainder.

After a ramp, the read address remains on its target word. The next trigger re-sends that target if it is immediate, or begins the next ramp if bit 31 is set. Allow a ramp to complete before issuing another trigger. Triggers arriving while the channel is processing a descriptor or a ramp are not queued.