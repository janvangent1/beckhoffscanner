"""Beckhoff EtherCAT module library.

The order number follows Beckhoff's tabular product overview: the thousands
digit is the function group, and EL, ED, EP, EPP, EJ, ES, ELM and ELX share
that number. Combined input/output modules, and coupler variants that carry
I/O, are listed here because the thousands digit alone gets them wrong.

Sources: Beckhoff EtherCAT terminal overview, and the EP23xx combi-box manual
for EP2308 (4 inputs + 4 outputs).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_NAME_RE = re.compile(
    r"^(AX|EKM|ELM|ELX|EPP|EQ|ER|EK|ED|EL|EM|EP|ES|EJ|EC|CU|BK)(\d{4})",
    re.IGNORECASE,
)

# EL terminals, ED push-in, EP/EPP/EQ/ER boxes, EJ plug-in, ES stainless,
# ELX Ex, ELM/EM measurement. The order number means the same I/O in each.
_IO_FAMILIES = frozenset({
    "EL", "ED", "EP", "EPP", "EQ", "ER", "EJ", "ES", "ELM", "ELX", "EM",
})
_COUPLER_FAMILIES = frozenset({"EK", "EC", "EKM", "BK", "CU"})

_COUPLER_NOTE = "Coupler. It connects the terminals and has no input or output channels."


@dataclass(frozen=True)
class Module:
    kind: str
    group: str
    inputs: int | None = None
    outputs: int | None = None
    note: str = ""
    output_bit: int = 0
    input_number: int = 1
    output_number: int = 1
    input_connector: int | None = None
    output_connector: int | None = None


@dataclass(frozen=True)
class _Listed(Module):
    number: int = 0
    families: frozenset[str] | None = None


def _combi(
    number: int,
    inputs: int,
    outputs: int,
    families: frozenset[str] | None,
    *,
    configurable: bool = False,
    coupler: bool = False,
    output_bit: int = 0,
    input_number: int = 1,
    output_number: int = 1,
    input_connector: int | None = None,
    output_connector: int | None = None,
) -> _Listed:
    if configurable:
        group = f"{inputs} in or out"
        note = (
            f"Combined input and output card. Each of the {inputs} channels "
            "can be an input or an output."
        )
        if input_number != 1 or output_number != 1:
            in_last = input_number + inputs - 1
            out_last = output_number + outputs - 1
            if input_number == output_number:
                note += f" Numbered {input_number}-{in_last} on the module."
            else:
                note += (
                    f" Inputs are {input_number}-{in_last}."
                    f" Outputs are {output_number}-{out_last}."
                )
    elif coupler and output_number != 1:
        last = output_number + outputs - 1
        group = f"{inputs} in + outputs {output_number}-{last}"
        note = (
            f"Coupler with built-in I/O. Inputs 1-{inputs} and "
            f"outputs {output_number}-{last}."
        )
    elif coupler:
        group = f"{inputs} in + {outputs} out"
        note = (
            f"Coupler with built-in I/O. {inputs} digital inputs and "
            f"{outputs} digital outputs."
        )
    elif output_number != 1:
        last = output_number + outputs - 1
        group = f"{inputs} in + outputs {output_number}-{last}"
        if input_connector is not None and output_connector is not None:
            note = (
                f"Combined input and output card. Inputs 1-{inputs} are "
                f"connectors {input_connector}-{input_connector + inputs - 1}. "
                f"Outputs {output_number}-{last} are connectors "
                f"{output_connector}-{output_connector + outputs - 1}."
            )
        else:
            note = (
                f"Combined input and output card. Inputs 1-{inputs} and "
                f"outputs {output_number}-{last}."
            )
    else:
        group = f"{inputs} in + {outputs} out"
        note = (
            f"Combined input and output card. {inputs} digital inputs and "
            f"{outputs} digital outputs."
        )
    return _Listed(
        "digital_both",
        group,
        inputs,
        outputs,
        note,
        output_bit,
        input_number,
        output_number,
        input_connector,
        output_connector,
        number,
        families,
    )


# Numbers that do not follow the thousands-digit group, or whose input and
# output counts differ. A family set limits the entry; None applies to every
# family that shares the order number.
_LISTED: tuple[_Listed, ...] = (
    _Listed(
        "digital_both",
        "8 in + 8 out",
        0,
        0,
        "Combined input and output card with timestamps. Extra bytes stay raw.",
        number=1259,
    ),
    _Listed("digital_in", "Digital input", 16, None, "", number=1862),
    _Listed("digital_in", "Digital input", 16, None, "", number=1872),
    _Listed("digital_out", "Digital output", None, 16, "", number=2872),
    _combi(1852, 8, 8, None),
    _combi(1859, 8, 8, None),
    _combi(2308, 4, 4, frozenset({"EP", "EPP"}), output_bit=4, output_number=5, input_connector=0, output_connector=4),
    _combi(2316, 8, 8, frozenset({"EP", "EPP"}), output_number=9),
    _combi(2318, 4, 4, frozenset({"EP", "EPP"}), output_bit=4, output_number=5, input_connector=0, output_connector=4),
    _combi(2328, 4, 4, frozenset({"EP", "EPP"}), output_bit=4, output_number=5, input_connector=0, output_connector=4),
    _combi(2338, 8, 8, frozenset({"EP", "EPP"}), configurable=True, output_number=9),
    _combi(2339, 16, 16, frozenset({"EP", "EPP"}), configurable=True, input_number=0, output_number=0, input_connector=0, output_connector=0),
    _combi(2349, 16, 16, frozenset({"EP", "EPP"}), configurable=True, input_number=0, output_number=0, input_connector=0, output_connector=0),
    _combi(1814, 4, 4, frozenset({"EK"}), coupler=True, output_number=5),
    _combi(1818, 8, 4, frozenset({"EK"}), coupler=True, output_number=9),
    _combi(1828, 4, 8, frozenset({"EK"}), coupler=True, output_number=5),
    _Listed(
        "analog_both",
        "2 analog in + 2 analog out",
        2,
        2,
        "Analog combi. 2 inputs and 2 outputs.",
        number=4374,
        families=frozenset({"EL", "ED", "EP", "EJ"}),
    ),
)


def lookup(family: str | None, number: int | None) -> Module:
    """Return the Beckhoff function group for this family and order number."""
    if family == "AX":
        return Module("drive", "Motion")
    listed = _listed(family, number)
    if listed is not None:
        return Module(
            listed.kind,
            listed.group,
            listed.inputs,
            listed.outputs,
            listed.note,
            listed.output_bit,
            listed.input_number,
            listed.output_number,
            listed.input_connector,
            listed.output_connector,
        )
    if family in _COUPLER_FAMILIES:
        return Module("coupler", "Coupler", note=_COUPLER_NOTE)
    if number is None or (family is not None and family not in _IO_FAMILIES):
        return Module("other", "")
    if _is_safety(number):
        return Module("safety", "TwinSAFE")
    thousands = number // 1000
    hundreds = (number // 100) % 10
    if thousands == 1:
        if hundreds == 5:
            return Module(
                "counter",
                "Counter",
                note="Counter. Each value is the count, not a digital input.",
            )
        return Module("digital_in", "Digital input")
    if thousands == 2:
        if hundreds == 5:
            return Module(
                "analog_out",
                "Signal output",
                note="Signal output. Each channel is a numeric setpoint.",
            )
        return Module("digital_out", "Digital output")
    if thousands == 3:
        return Module("analog_in", "Analog input")
    if thousands == 4:
        return Module("analog_out", "Analog output")
    if thousands == 5:
        return Module(
            "encoder",
            "Position",
            note="Position. Each value is an encoder count. Further words stay raw.",
        )
    if thousands == 6:
        if number // 10 == 622:
            return Module("iolink", "IO-Link")
        return Module("communication", "Communication")
    if thousands == 7:
        return Module("drive", "Motion")
    if thousands == 9:
        return Module("system", "System", note="System terminal. No input or output channels.")
    return Module("other", "")


def lookup_name(type_name: str) -> Module:
    match = _NAME_RE.match(type_name.strip())
    if match is None:
        return lookup(None, None)
    return lookup(match.group(1).upper(), int(match.group(2)))


def _listed(family: str | None, number: int | None) -> _Listed | None:
    if number is None:
        return None
    for item in _LISTED:
        if item.number != number:
            continue
        if item.families is None or (family is not None and family in item.families):
            return item
    return None


def _is_safety(number: int) -> bool:
    return (
        1900 <= number <= 1999
        or 2900 <= number <= 2999
        or 6900 <= number <= 6999
    )
