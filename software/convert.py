"""Compile Sequence Controller tables into the firmware's 128-bit commands."""

import decimal

import sequence_config
import sequence_format

# Command layout; must match sequence_controller_top.sv.
OP_START = 1
OP_TTL_TABLE = 2
OP_TTL_STATIC = 3
OP_DAC_TIMED_BASE = 4
OP_DAC_STATIC_BASE = OP_DAC_TIMED_BASE + sequence_config.NDAC
OP_RESET = OP_DAC_STATIC_BASE + sequence_config.NDAC
OP_STOP = OP_RESET + 1
COMMAND_BYTES = 16
OPCODE_LSB = 120
RAMP_FLAG = 1 << (sequence_config.DAC_TABLEW - 1)
TTL_TIME_LSB = 0
TTL_TTL_LSB = sequence_config.TIMEW
TTL_VD_LSB = TTL_TTL_LSB + sequence_config.NDIGITAL
TTL_MARKER_LSB = TTL_VD_LSB + sequence_config.NDAC
FIELDW = TTL_MARKER_LSB + sequence_config.MARKERW
TTL_ADDR_LSB = FIELDW
MARKER_STEP = 1
MARKER_STOP = 0
MARKER_LOOP = 2
END_MARKERS = {"stop": MARKER_STOP, "loop": MARKER_LOOP}


def _mask(width):
    return (1 << width) - 1


def _cmd(opcode, payload):
    """Assemble one 128-bit pipe-in command in big-endian byte order."""
    word = ((opcode & 0xFF) << OPCODE_LSB) | (payload & _mask(OPCODE_LSB))
    return word.to_bytes(COMMAND_BYTES, "big")


def time_string_to_cycles(time_str):
    """Convert a positive duration to exact system-clock ticks.

    Raises:
        ValueError: The duration is not an integral number of FPGA clock ticks.
    """
    value, unit = sequence_format.normalize_time_cell(time_str).split()
    ticks = (decimal.Decimal(value) * sequence_format.TIME_UNITS_NS[unit] /
             sequence_config.CLOCK_PERIOD_NS)
    if ticks != ticks.to_integral_value():
        raise ValueError(f"Duration {time_str!r} is not a multiple of "
                         f"{sequence_config.CLOCK_PERIOD_NS} ns")
    return int(ticks)


def parse_analog_cell(cell):
    """Classify one analog cell and return its kind and value.

    The kind is "num" for an immediate voltage or "ramp" for an "x>" start.
    A bare ">" has kind "cont". Numeric and ramp cells include a float value.
    """
    kind, value = sequence_format.classify_analog_cell(cell)
    if kind == "value":
        return ("num", value)
    if kind == "ramp":
        return ("ramp", value)
    if kind == "bypass":
        return ("cont", None)
    raise ValueError(f"invalid analog cell {cell!r}")


def parse_digital_cell(cell):
    """Parse one digital ("D#") cell to a single bit (0/1).

    DataFrame cells may contain strings or numeric values equal to zero or one.
    The source cell is read without changing its value or type.
    """
    return int(sequence_format.normalize_digital_cell(cell))


def ramp_steps_for_cycles(window_cycles):
    """Return the number of 1 MHz updates that fit before the endpoint trigger.

    Args:
        window_cycles: Time between a ramp trigger and its endpoint trigger.

    Returns:
        The number of updates including both endpoints. N updates span N-1
        intervals; the existing digital tail margin is reserved separately.

    Raises:
        ValueError: The window cannot fit two points plus the margin.
            The firmware update-count field must also have enough capacity.
    """
    usable = window_cycles - sequence_config.RAMP_SETTLE_CYCLES
    if usable < sequence_config.RAMP_STEP_CYCLES:
        minimum = (sequence_config.RAMP_SETTLE_CYCLES +
                   sequence_config.RAMP_STEP_CYCLES)
        raise ValueError(f"Ramp needs at least {minimum} "
                         "clock cycles including the endpoint margin")
    steps = usable // sequence_config.RAMP_STEP_CYCLES + 1
    if steps > sequence_config.RAMP_STEPS_MAX:
        raise ValueError("Ramp update count exceeds the firmware field width")
    return steps


def chunk_durations(total_cycles):
    """Split a duration into valid TTL chunks with matching ramp boundaries.

    Args:
        total_cycles: Hold duration in system-clock ticks.

    Returns:
        Full MAX_HOLD_CYCLES chunks and a remainder. A short remainder borrows
        ticks from the preceding chunk so it meets MIN_INTERVAL_CYCLES.
    """
    if total_cycles <= sequence_config.MAX_HOLD_CYCLES:
        return [total_cycles]
    chunks = []
    remaining = total_cycles
    while remaining > sequence_config.MAX_HOLD_CYCLES:
        chunks.append(sequence_config.MAX_HOLD_CYCLES)
        remaining -= sequence_config.MAX_HOLD_CYCLES
    if remaining > 0:
        if remaining < sequence_config.MIN_INTERVAL_CYCLES:
            borrow = sequence_config.MIN_INTERVAL_CYCLES - remaining
            chunks[-1] -= borrow  # The preceding one-second chunk has room.
            remaining = sequence_config.MIN_INTERVAL_CYCLES
        chunks.append(remaining)
    return chunks


def ramp_increment(start_code, target_code, steps):
    """Return quotient and remainder over the N-1 intervals between N points.

    The HDL uses the same divisor. Intermediate points distribute the remainder
    with less than one DAC-code error; the last point is exactly the target.
    """
    delta = abs(target_code - start_code)
    if steps < 2:
        raise ValueError("A ramp requires at least two updates")
    return delta // (steps - 1), delta % (steps - 1)


def ramp_words(node_codes, windows):
    """Encode a chain of linear ramps using shared boundary words.

    Args:
        node_codes: DAC codes for the start and successive endpoints.
        windows: Duration in clock ticks for each adjacent pair of nodes.

    Returns:
        A list of 1 + 3k words for k ramps. Each nonfinal target retains bit 31
        so the next trigger re-reads it as another ramp's start. The final
        target is an immediate word.
    """
    k = len(node_codes) - 1
    words = [RAMP_FLAG | (node_codes[0] & _mask(sequence_config.DAC_CODEW))]
    for j in range(k):
        steps = ramp_steps_for_cycles(windows[j])
        slope, rem = ramp_increment(node_codes[j], node_codes[j + 1], steps)
        words.append(steps & _mask(sequence_config.RAMP_STEPS_W))
        words.append(((rem & 0xFFFF) << 16) | (slope & 0xFFFF))
        flag = 0 if j == k - 1 else RAMP_FLAG
        words.append(flag |
                     (node_codes[j + 1] & _mask(sequence_config.DAC_CODEW)))
    return words


def compile_dac_channel(cells, durations):
    """Compile one analog channel and identify its required TTL triggers.

    Args:
        cells: One analog value or ramp marker per time point.
        durations: Corresponding hold durations in clock ticks.

    Returns:
        The table_words list and the trig_chunks list. Each trigger count gives
        the number of leading chunks that trigger this channel at that point.

    Single-point ramps longer than MAX_HOLD_CYCLES are split into chained
    ramps. Their endpoints follow the full ramp's linear interpolation.
    Multi-point windows with '>' continuations remain autonomous ramps.
    """
    n = len(cells)
    words = []
    trig_chunks = [0] * n
    prev_code = None
    p = 0
    while p < n:
        kind, val = parse_analog_cell(cells[p])
        if kind == "cont":
            raise ValueError("stray '>' continuation with no ramp in progress")
        if kind == "num":
            code = sequence_format.voltage_to_code(val)
            if p == 0 or code != prev_code:
                words.append(code)  # immediate word (bit31 = 0)
                trig_chunks[p] = 1
                prev_code = code
            p += 1
            continue
        # kind == "ramp": gather a chained run until a terminal static value.
        node_vals = [val]  # interpolated voltage nodes
        node_windows = []  # cycle window per sub-ramp
        cur = p
        while True:
            w = durations[cur]
            nxt = cur + 1
            while nxt < n and parse_analog_cell(cells[nxt])[0] == "cont":
                w += durations[nxt]
                nxt += 1
            if nxt >= n:
                raise ValueError("ramp must terminate with a static value")
            nkind, nval = parse_analog_cell(cells[nxt])
            a = node_vals[-1]  # this segment's start voltage
            if nxt == cur + 1 and w > sequence_config.MAX_HOLD_CYCLES:
                # single-column long segment -> split into <= 1 s sub-ramps.
                chunks = chunk_durations(w)
                cum = 0
                for cd in chunks:
                    cum += cd
                    node_vals.append(a + (nval - a) * (cum / w))
                    node_windows.append(cd)
                node_vals[-1] = nval  # force exact endpoint (no float drift)
                trig_chunks[cur] = len(chunks)
            else:
                node_vals.append(nval)
                node_windows.append(w)
                trig_chunks[cur] = 1
            if nkind == "num":
                break
            cur = nxt  # chained: next ramp starts here
        trig_chunks[nxt] = 1  # terminal static: re-read trigger
        words.extend(
            ramp_words([sequence_format.voltage_to_code(v) for v in node_vals],
                       node_windows))
        prev_code = sequence_format.voltage_to_code(node_vals[-1])
        p = nxt + 1  # resume after the terminal static
    return words, trig_chunks


def cmd_start(segment=0):
    return _cmd(OP_START, segment & _mask(sequence_config.SEGW))


def cmd_ttl_static(ttl_int):
    return _cmd(OP_TTL_STATIC, ttl_int & _mask(sequence_config.NDIGITAL))


def cmd_ttl_timed(segment, addr, marker, vd_int, ttl_int, time_int):
    payload = (((segment & _mask(sequence_config.SEGW)) <<
                (TTL_ADDR_LSB + sequence_config.TTL_ADDRW)) |
               ((addr & _mask(sequence_config.TTL_ADDRW)) << TTL_ADDR_LSB) |
               ((marker & _mask(sequence_config.MARKERW)) << TTL_MARKER_LSB) |
               ((vd_int & _mask(sequence_config.NDAC)) << TTL_VD_LSB) |
               ((ttl_int & _mask(sequence_config.NDIGITAL)) << TTL_TTL_LSB) |
               (time_int & _mask(sequence_config.TIMEW)))
    return _cmd(OP_TTL_TABLE, payload)


def cmd_dac_timed(channel, segment, addr, word):
    """Write one 32-bit dac_table word (immediate code or ramp descriptor)."""
    payload = (((segment & _mask(sequence_config.SEGW)) <<
                (sequence_config.DAC_TABLEW + sequence_config.DAC_ADDRW)) |
               ((addr & _mask(sequence_config.DAC_ADDRW)) <<
                sequence_config.DAC_TABLEW) |
               (word & _mask(sequence_config.DAC_TABLEW)))
    return _cmd(OP_DAC_TIMED_BASE + channel, payload)


def cmd_dac_static(channel, code):
    return _cmd(OP_DAC_STATIC_BASE + channel,
                code & _mask(sequence_config.DAC_CODEW))


def cmd_reset():
    """Reset TTL playback and request the configured DAC mid-scale code."""
    return _cmd(OP_RESET, 0)


def cmd_stop():
    """Request a stop at the next loop terminator and preserve TTL outputs.

    This does not abort a timed entry or an active DAC ramp. The stop takes
    effect only when the TTL sequencer reaches marker 10.
    """
    return _cmd(OP_STOP, 0)


def convert_dataframe(df):
    """Compile a sequence into synchronized TTL steps and DAC tables.

    Args:
        df: DataFrame with channel labels in row zero and timed points below.

    Returns:
        The main_seq list and the dac_words list. Each main_seq tuple contains
        a hold time followed by the DAC trigger mask and TTL output bits.
        The dac_words list contains one address-ordered word list per DAC.

    Raises:
        ValueError: A cell or duration or ramp window cannot be encoded.

    Both TTL steps and long ramps use the same chunk boundaries. The first
    step carries no DAC mask because the FPGA triggers all DACs at startup.
    """
    sequence_format.validate_sequence_dataframe(df)

    analog_idx = [-1] * sequence_config.NDAC
    digital_idx = [-1] * sequence_config.NDIGITAL

    labels = df.iloc[0, :].tolist()
    for i in range(1, len(labels)):
        label = str(labels[i]).strip()
        if label.startswith("A"):
            analog_idx[int(label[1:]) - 1] = i
        elif label.startswith("D"):
            digital_idx[int(label[1:]) - 1] = i

    npoints = len(df) - 1
    durations = [
        time_string_to_cycles(df.iloc[r, 0]) for r in range(1, len(df))
    ]

    # Enforce the FPGA's minimum line interval.
    for p, d in enumerate(durations):
        if d < sequence_config.MIN_INTERVAL_CYCLES:
            duration_ns = d * sequence_config.CLOCK_PERIOD_NS
            minimum = sequence_config.MIN_INTERVAL_CYCLES
            minimum_ns = minimum * sequence_config.CLOCK_PERIOD_NS
            raise ValueError(
                f"Point {p}: {d} cycles ({duration_ns} ns) is below the "
                f"minimum of {minimum} cycles ({minimum_ns} ns)")

    # Per-channel DAC table words + per-point chunk trigger counts.
    dac_words = [[] for _ in range(sequence_config.NDAC)]
    dac_trigs = [[0] * npoints for _ in range(sequence_config.NDAC)]
    for k in range(sequence_config.NDAC):
        if analog_idx[k] < 0:
            # The forced startup trigger also loads unlisted channels.
            dac_words[k] = [sequence_format.voltage_to_code(0.0)]
        else:
            cells = [df.iloc[r, analog_idx[k]] for r in range(1, len(df))]
            dac_words[k], dac_trigs[k] = compile_dac_channel(cells, durations)

    # TTL steps: split each point into <= 1 s chunks; fire each channel on its
    # first dac_trigs[k][p] chunks at the ramp boundaries.
    main_seq = []
    for p in range(npoints):
        ttl_int = 0
        for k in range(sequence_config.NDIGITAL):
            if digital_idx[k] >= 0:
                ttl_int |= (parse_digital_cell(df.iloc[p + 1, digital_idx[k]]) &
                            1) << k

        for c, chunk in enumerate(chunk_durations(durations[p])):
            vd_int = 0
            if not (p == 0 and
                    c == 0):  # very first step: FPGA forces all-DAC trigger
                for k in range(sequence_config.NDAC):
                    if c < dac_trigs[k][p]:
                        vd_int |= (1 << k)
            main_seq.append((chunk, vd_int, ttl_int))

    return main_seq, dac_words


def sequence_commands(df, segment=0, end_mode="stop"):
    """Return ordered table-write commands for one complete segment.

    Args:
        df: Sequence table with channel labels in row zero.
        segment: Zero-based destination segment number.
        end_mode: 'stop' to run once or 'loop' to repeat the same segment.

    Returns:
        A list of 16-byte commands. TTL entries come first. The terminator
        and DAC tables follow.

    Raises:
        ValueError: Input is invalid or a table exceeds the segment capacity.
    """
    if not isinstance(segment, int) or isinstance(
            segment, bool) or not 0 <= segment < sequence_config.NSEGMENT:
        raise ValueError(
            f"segment must be an integer in 0..{sequence_config.NSEGMENT - 1}")
    if end_mode not in END_MARKERS:
        raise ValueError(f"end_mode must be one of {sorted(END_MARKERS)}")

    main_seq, dac_words = convert_dataframe(df)
    if len(main_seq) + 1 > (1 << sequence_config.TTL_ADDRW):
        raise ValueError(
            f"sequence needs {len(main_seq) + 1} TTL table entries; "
            f"segment capacity is {1 << sequence_config.TTL_ADDRW}")
    for channel, words in enumerate(dac_words, start=1):
        if len(words) > (1 << sequence_config.DAC_ADDRW):
            raise ValueError(
                f"A{channel} needs {len(words)} DAC table words; "
                f"segment capacity is {1 << sequence_config.DAC_ADDRW}")

    end_marker = END_MARKERS[end_mode]

    cmds = []
    for addr, (time_int, vd_int, ttl_int) in enumerate(main_seq):
        cmds.append(
            cmd_ttl_timed(segment, addr, MARKER_STEP, vd_int, ttl_int,
                          time_int))
    cmds.append(cmd_ttl_timed(segment, len(main_seq), end_marker, 0, 0,
                              0))  # terminator

    for channel in range(sequence_config.NDAC):
        for addr, word in enumerate(dac_words[channel]):
            cmds.append(cmd_dac_timed(channel, segment, addr, word))

    return cmds


def convert_dataframe_to_timed_sequence(df):
    """Return current TTL entries and DAC words using the shared compiler.

    This replaces the old 24-digital/8-analog example converter. Trigger and TTL
    fields are integers. Analog lists contain encoded DAC words.
    """
    return convert_dataframe(df)
