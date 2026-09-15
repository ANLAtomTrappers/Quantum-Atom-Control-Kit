"""Validate, quantize, and save Sequence Controller tables as version-2 JSON."""

import decimal
import json
import math
import numbers
import pathlib
import re

import pandas as pd

import sequence_config

# Public display constants used by the GUI; hardware values have one source.
V_REF = sequence_config.V_REF
DAC_LSB_VOLTS = sequence_config.DAC_LSB_VOLTS
MIN_ANALOG_VOLTS = sequence_config.MIN_ANALOG_VOLTS
MAX_ANALOG_VOLTS = sequence_config.MAX_ANALOG_VOLTS
ANALOG_DISPLAY_DECIMALS = sequence_config.ANALOG_DISPLAY_DECIMALS
TIME_UNITS_NS = {"ns": 1, "us": 1000, "ms": 1_000_000, "s": 1_000_000_000}


class SequenceFormatError(ValueError):
    """A sequence value or document does not meet the public format contract."""


def voltage_to_code(value):
    """Return the nearest DAC code for a finite board-level voltage.

    Args:
        value: Voltage in the configured half-open output range.

    Returns:
        An unsigned DAC code. Half-code ties follow Python's round-to-even rule.

    Raises:
        SequenceFormatError: Voltage is nonnumeric, nonfinite, or out of range.
    """
    try:
        voltage = float(value)
    except (TypeError, ValueError) as exc:
        raise SequenceFormatError(f"Invalid analog voltage: {value!r}") from exc
    if not math.isfinite(voltage) or not -V_REF <= voltage < V_REF:
        raise SequenceFormatError(
            f"Analog voltage must satisfy {-V_REF:g} <= V < {V_REF:g}")
    maximum = (1 << sequence_config.DAC_CODEW) - 1
    return min(maximum, max(0, round((voltage + V_REF) / DAC_LSB_VOLTS)))


def code_to_voltage(code):
    """Return the board voltage represented by an unsigned DAC code."""
    if (not isinstance(code, numbers.Integral) or isinstance(code, bool) or
            not 0 <= code < (1 << sequence_config.DAC_CODEW)):
        raise SequenceFormatError(f"Invalid DAC code: {code!r}")
    return int(code) * DAC_LSB_VOLTS - V_REF


def quantize_voltage(value):
    """Round a voltage to the nearest representable DAC output level."""
    return code_to_voltage(voltage_to_code(value))


def format_voltage(value, display=False):
    """Return voltage text, optionally shortened for table display.

    The default precision round-trips to the same DAC code. Display precision
    is intended for labels only; saved values always use full precision.
    """
    decimals = (sequence_config.ANALOG_TABLE_DECIMALS
                if display else ANALOG_DISPLAY_DECIMALS)
    return (f"{quantize_voltage(value):.{decimals}f}".rstrip("0").rstrip(".")
           ) or "0"


def normalize_digital_cell(value):
    """Return '0' or '1', rejecting other digital values."""
    if isinstance(value, str):
        text = value.strip()
        if text in ("0", "1"):
            return text
    elif isinstance(value, numbers.Real) and value in (0, 1):
        return str(int(value))
    raise SequenceFormatError(
        f"Digital value must be integer 0 or 1: {value!r}")


def normalize_time_cell(value):
    """Return a positive '<value> <unit>' string; units are ns, us, ms, or s."""
    parts = str(value).split()
    try:
        if len(parts) != 2 or parts[1] not in TIME_UNITS_NS:
            raise ValueError("Expected value and unit")
        duration = decimal.Decimal(parts[0])
        if not duration.is_finite() or duration <= 0:
            raise ValueError("Expected a finite positive duration")
    except (ValueError, decimal.InvalidOperation) as exc:
        raise SequenceFormatError(
            f"Invalid positive hold time: {value!r}") from exc
    return " ".join(parts)


def classify_analog_cell(value):
    """Return (kind, voltage), where kind is value, ramp, or bypass.

    The bypass marker has voltage None. Structure across multiple cells is
    checked by normalize_sequence_dataframe, not by this single-cell parser.
    """
    text = str(value).strip()
    if text == ">":
        return "bypass", None
    ramp = text.endswith(">")
    text = text[:-1].strip() if ramp else text
    try:
        voltage = float(text)
    except ValueError as exc:
        raise SequenceFormatError(f"Invalid analog cell: {value!r}") from exc
    voltage_to_code(voltage)
    return ("ramp" if ramp else "value"), voltage


def normalize_analog_cell(value):
    """Return canonical analog text, preserving continuation markers."""
    kind, voltage = classify_analog_cell(value)
    if kind == "bypass":
        return ">"
    return format_voltage(voltage) + (">" if kind == "ramp" else "")


def dataframe_is_all_strings(frame):
    """Report whether every DataFrame cell is a string."""
    return isinstance(frame, pd.DataFrame) and all(
        isinstance(value, str)
        for row in frame.itertuples(index=False, name=None)
        for value in row)


def normalize_sequence_dataframe(frame):
    """Return a validated copy with string cells and quantized analog voltages.

    Args:
        frame: DataFrame with a channel-label row and at least one timed point.

    Returns:
        A new DataFrame preserving the original axes as strings.

    Raises:
        SequenceFormatError: A label, cell, or ramp chain is invalid.
    """
    if not isinstance(frame, pd.DataFrame) or len(frame) < 2 or not len(
            frame.columns):
        raise SequenceFormatError(
            "Sequence needs channel labels and at least one point")
    result = frame.copy().astype(object)
    result.columns = [str(value) for value in frame.columns]
    result.index = [str(value) for value in frame.index]
    labels = [str(value).strip() for value in frame.iloc[0]]
    if labels[0] != "Time":
        raise SequenceFormatError("First channel label must be Time")
    if len(labels) != len(set(labels)):
        raise SequenceFormatError("Duplicate channel labels")
    result.iloc[0] = labels
    for column, label in enumerate(labels):
        if column == 0:
            for row in range(1, len(frame)):
                result.iloc[row,
                            column] = normalize_time_cell(frame.iloc[row,
                                                                     column])
            continue
        match = re.fullmatch(r"([DA])([1-9][0-9]*)", label)
        limit = sequence_config.NDIGITAL if label.startswith(
            "D") else sequence_config.NDAC
        if not match or int(match[2]) > limit:
            raise SequenceFormatError(f"Invalid channel label: {label}")
        in_ramp = False
        for row in range(1, len(frame)):
            value = frame.iloc[row, column]
            if match[1] == "D":
                result.iloc[row, column] = normalize_digital_cell(value)
                continue
            kind, _ = classify_analog_cell(value)
            if kind == "bypass":
                if not in_ramp:
                    raise SequenceFormatError(
                        "Bypass requires a preceding ramp start")
            else:
                in_ramp = kind == "ramp"
            result.iloc[row, column] = normalize_analog_cell(value)
        if in_ramp:
            raise SequenceFormatError("A ramp must end with a numeric endpoint")
    return result


def dumps_sequence_json(frame):
    """Serialize a validated sequence using the neutral version-2 name."""
    frame = normalize_sequence_dataframe(frame)
    return json.dumps(
        {
            "format": sequence_config.SEQUENCE_FORMAT,
            "version": sequence_config.SEQUENCE_VERSION,
            "columns": list(frame.columns),
            "index": list(frame.index),
            "data": frame.values.tolist(),
        },
        allow_nan=False,
        indent=2)


def loads_sequence_json(data):
    """Parse canonical or legacy-named version-2 JSON without executing code."""
    try:
        document = json.loads(data)
    except (TypeError, ValueError, UnicodeDecodeError) as exc:
        raise SequenceFormatError("Invalid sequence JSON") from exc
    accepted = (sequence_config.SEQUENCE_FORMAT,
               ) + sequence_config.LEGACY_SEQUENCE_FORMATS
    if (not isinstance(document, dict) or
            document.get("format") not in accepted or
            document.get("version") != sequence_config.SEQUENCE_VERSION):
        raise SequenceFormatError(
            "Expected a version-2 sequence-controller JSON document")
    try:
        columns, index, rows = (
            document[key] for key in ("columns", "index", "data"))
        if (not all(
                isinstance(value, list) for value in (columns, index, rows)) or
                not all(isinstance(value, str) for value in columns + index) or
                not all(
                    isinstance(row, list) and len(row) == len(columns) and all(
                        isinstance(value, str)
                        for value in row)
                    for row in rows)):
            raise SequenceFormatError(
                "Version-2 table entries must all be strings")
        frame = pd.DataFrame(rows, columns=columns, index=index)
    except (KeyError, TypeError, ValueError) as exc:
        raise SequenceFormatError("Invalid sequence table") from exc
    return normalize_sequence_dataframe(frame)


def load_sequence_json(path):
    """Read a UTF-8 sequence file and return its validated DataFrame."""
    return loads_sequence_json(pathlib.Path(path).read_text(encoding="utf-8"))


def save_sequence_json(path, frame):
    """Write a DataFrame to a UTF-8 JSON file with the canonical format name."""
    pathlib.Path(path).write_text(dumps_sequence_json(frame) + "\n",
                                  encoding="utf-8")
