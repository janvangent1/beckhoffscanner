"""Decode Beckhoff EtherCAT identity, link state, and process image.

Beckhoff product codes store the order number in the high word (1008 → 0x03F0)
and a family byte in the low word (0x30 is EL, 0x2C is EK). The function group
comes from the module library. Channel counts come from that library, then
from the order number, then from the mapped PDO length.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ethercat_check.modules import Module, lookup

BECKHOFF_VENDOR_ID = 2

# Low byte of a Beckhoff product code is 0x52. The byte above it is the family.
_FAMILY_BY_CODE = {
    0x30: "EL",
    0x2C: "EK",
    0x26: "ES",
    0x40: "EP",
    0x07: "EJ",
    0x27: "EJ",
}

_STATE_NAMES = {
    0x01: "INIT",
    0x02: "PREOP",
    0x03: "BOOT",
    0x04: "SAFEOP",
    0x08: "OP",
}

_TERM_RE = re.compile(r"Term\s+(\d+)\s*\(([^)]+)\)", re.IGNORECASE)
_TYPE_RE = re.compile(
    r"\b(AX|EKM|ELM|ELX|EPP|EQ|ER|EK|ED|EL|EM|EP|ES|EJ|EC|CU|BK)(\d{4})\b",
    re.IGNORECASE,
)
_DIRECTION_RE = re.compile(r"(?:\.|\^|_)(Input|Output)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Identity:
    vendor_id: int
    product_code: int
    revision: int
    serial: int
    type_name: str
    family: str | None
    number: int | None
    display_name: str


@dataclass(frozen=True)
class SlaveStatus:
    state: str
    error: bool
    error_text: str
    link: str
    link_ok: bool
    in_op: bool

    @property
    def marked(self) -> bool:
        return (not self.in_op) or (not self.link_ok) or self.error


@dataclass(frozen=True)
class ChannelSpec:
    key: str
    name: str
    direction: str
    kind: str
    index: int
    writable: bool


@dataclass(frozen=True)
class RawChunk:
    direction: str
    hex: str


@dataclass(frozen=True)
class ProcessLayout:
    io_class: str
    channels: list[ChannelSpec]
    raw: list[RawChunk]


@dataclass(frozen=True)
class ParsedSymbol:
    term: int | None
    type_name: str | None
    label: str
    direction: str | None


def decode_identity(
    vendor_id: int,
    product_code: int,
    revision: int,
    serial: int,
    coe_name: str = "",
) -> Identity:
    """Build a type name from the identity object, then let the CoE name win."""
    family: str | None = None
    number: int | None = None
    if vendor_id == BECKHOFF_VENDOR_ID:
        number = (product_code >> 16) & 0xFFFF
        family_byte = (product_code >> 8) & 0xFF
        if (product_code & 0xFF) == 0x52:
            family = _FAMILY_BY_CODE.get(family_byte)
            type_name = f"{family}{number}" if family else f"Beckhoff {number}"
        else:
            type_name = f"Beckhoff {number}"
            number = None
    else:
        type_name = f"0x{vendor_id:08X}/0x{product_code:08X}"

    display_name = coe_name.strip() or type_name
    refined = _refine_from_coe_name(family, number, type_name, coe_name)
    family, number, type_name = refined
    if not display_name:
        display_name = type_name
    return Identity(
        vendor_id=vendor_id,
        product_code=product_code,
        revision=revision,
        serial=serial,
        type_name=type_name,
        family=family,
        number=number,
        display_name=display_name,
    )


def decode_status(state_byte: int, link_byte: int) -> SlaveStatus:
    """Decode the two status bytes Beckhoff returns for each slave."""
    state_nibble = state_byte & 0x0F
    state = _STATE_NAMES.get(state_nibble, f"0x{state_byte:02X}")
    errors: list[str] = []
    if state_byte & 0x10:
        errors.append("error")
    if state_byte & 0x20:
        errors.append("identity mismatch")
    if state_byte & 0x40:
        errors.append("init command error")
    link, link_ok = _decode_link(link_byte)
    in_op = state_nibble == 0x08 and not errors
    return SlaveStatus(
        state=state,
        error=bool(errors),
        error_text=", ".join(errors),
        link=link,
        link_ok=link_ok,
        in_op=in_op,
    )


def attention_class(status: SlaveStatus, running: bool) -> str:
    """Red for a real fault. Yellow only while an I/O check has not reached OP."""
    if not status.link_ok or status.error:
        return "bad"
    if running and not status.in_op:
        return "warn"
    return ""


def decode_link_only(link_byte: int) -> tuple[str, bool]:
    return _decode_link(link_byte)


def layout_process(
    identity: Identity,
    input_image: bytes,
    output_image: bytes,
    entries: list[MappedEntry] | None = None,
) -> ProcessLayout:
    """Split PDO bytes into channels. Leftover bytes stay raw and not writable."""
    module = lookup(identity.family, identity.number)
    io_class = module.kind
    in_hint = module.inputs if module.inputs is not None else channel_hint(identity.number)
    out_hint = module.outputs if module.outputs is not None else channel_hint(identity.number)
    channels: list[ChannelSpec] = []
    raw: list[RawChunk] = []

    if io_class == "digital_in":
        _append_digital(channels, raw, "input", input_image, in_hint, writable=False)
        _append_raw(raw, "output", output_image)
    elif io_class == "digital_out":
        _append_raw(raw, "input", input_image)
        _append_digital(channels, raw, "output", output_image, out_hint, writable=True)
    elif io_class == "digital_both":
        _append_digital(
            channels,
            raw,
            "input",
            input_image,
            in_hint,
            writable=False,
            first_number=module.input_number,
            connector=module.input_connector,
        )
        _append_digital(
            channels,
            raw,
            "output",
            output_image,
            out_hint,
            writable=True,
            bit_offset=module.output_bit,
            first_number=module.output_number,
            connector=module.output_connector,
        )
    elif io_class == "analog_in":
        _append_analog(channels, raw, "input", input_image, in_hint, writable=False)
        _append_raw(raw, "output", output_image)
    elif io_class == "analog_out":
        _append_raw(raw, "input", input_image)
        _append_analog(channels, raw, "output", output_image, out_hint, writable=True)
    elif io_class == "analog_both":
        _append_analog(channels, raw, "input", input_image, in_hint, writable=False)
        _append_analog(channels, raw, "output", output_image, out_hint, writable=True)
    elif io_class == "counter":
        _append_uint32(channels, raw, "input", input_image, in_hint, "Count")
        _append_raw(raw, "output", output_image)
    elif io_class == "encoder":
        _append_uint32(channels, raw, "input", input_image, in_hint, "Position")
        _append_raw(raw, "output", output_image)
    elif io_class == "iolink":
        ports = in_hint if in_hint in (1, 2, 4, 8) else 4
        _append_iolink(channels, raw, input_image, ports)
        _append_raw(raw, "output", output_image)
    elif io_class == "coupler":
        pass
    else:
        _append_raw(raw, "input", input_image)
        _append_raw(raw, "output", output_image)

    if entries:
        channels = _overlay_mapped_bits(channels, entries, module, in_hint, out_hint)
    return ProcessLayout(io_class=io_class, channels=channels, raw=raw)


def _overlay_mapped_bits(
    channels: list[ChannelSpec],
    entries: list[MappedEntry],
    module: Module,
    in_hint: int | None,
    out_hint: int | None,
) -> list[ChannelSpec]:
    """Place digital channels on the bits the slave's PDO assignment actually uses.

    A library guess packs outputs from bit 0. Some default PDOs, such as the
    EP2308, insert a gap first. The assignment is the bit position that lights
    the terminal. Padding entries are already skipped by the reader.
    """
    mapped_inputs = _mapped_bools(
        entries,
        "input",
        module.inputs if module.inputs is not None else in_hint,
        module.input_number,
        module.input_connector,
        writable=False,
    )
    mapped_outputs = _mapped_bools(
        entries,
        "output",
        module.outputs if module.outputs is not None else out_hint,
        module.output_number,
        module.output_connector,
        writable=True,
    )
    if not mapped_inputs and not mapped_outputs:
        return channels
    kept: list[ChannelSpec] = []
    for channel in channels:
        if channel.kind == "bool" and channel.direction == "input" and mapped_inputs:
            continue
        if channel.kind == "bool" and channel.direction == "output" and mapped_outputs:
            continue
        kept.append(channel)
    return kept + mapped_inputs + mapped_outputs


def _mapped_bools(
    entries: list[MappedEntry],
    direction: str,
    expected: int | None,
    first_number: int,
    connector: int | None,
    writable: bool,
) -> list[ChannelSpec]:
    selected = [entry for entry in entries if _is_channel_bit(entry, direction)]
    if not selected:
        return []
    selected.sort(key=lambda entry: entry.bit_offset)
    use_library_names = expected is not None and len(selected) == expected
    prefix = "in" if direction == "input" else "out"
    label = "Input" if direction == "input" else "Output"
    channels: list[ChannelSpec] = []
    for step, entry in enumerate(selected):
        if use_library_names:
            number = first_number + step
            socket = None if connector is None else connector + step
        else:
            number = ((entry.index & 0x0FF0) // 0x10) + 1
            socket = None
        name = f"{label} {number}"
        if socket is not None:
            name = f"{name} · connector {socket}"
        channels.append(
            ChannelSpec(
                key=f"{prefix}-bool-{entry.bit_offset}",
                name=name,
                direction=direction,
                kind="bool",
                index=entry.bit_offset,
                writable=writable,
            )
        )
    return channels


def _is_channel_bit(entry: MappedEntry, direction: str) -> bool:
    if entry.direction != direction or entry.bit_length != 1 or entry.subindex != 1:
        return False
    if direction == "input":
        return 0x6000 <= entry.index <= 0x6FF0 and (entry.index & 0x000F) == 0
    return 0x7000 <= entry.index <= 0x7FF0 and (entry.index & 0x000F) == 0


def classify(family: str | None, number: int | None, type_name: str) -> str:
    """Return the module library kind. Drives and unknown cards stay monitor-only."""
    if family == "AX" or type_name.upper().startswith("AX"):
        return "drive"
    return lookup(family, number).kind


def channel_hint(number: int | None) -> int | None:
    """Channel count encoded in a Beckhoff order number, when the pattern is clear.

    The last digit is the count for the common cards: 1, 2, 4 or 8.
    A 9 is the 16-channel form (EL1809, EL1819) and a 7 is the 32-channel
    form (EL1417, EL2407). Ribbon cards such as EL1862 are listed separately
    because their last digit is not the count.
    """
    if number is None:
        return None
    last = number % 10
    if last in (1, 2, 4, 8):
        return last
    if last == 9:
        return 16
    if last == 7:
        return 32
    return None


def iolink_port_status(value: int) -> str:
    """Text for one EL6224 / EP6224 port status byte.

    The low nibble is the port mode, plus 0x8 when process data is invalid.
    The high nibble is a diagnostic code. Beckhoff adds those codes together
    when several apply, so only an exact code is named.
    """
    low = value & 0x0F
    high = (value >> 4) & 0x0F
    mode = low & 0x07
    modes = {
        0: "disabled",
        1: "standard input",
        2: "standard output",
        3: "IO-Link operate",
        4: "COMSTOP",
    }
    faults = {
        0x1: "watchdog",
        0x2: "internal error",
        0x3: "invalid device ID",
        0x4: "invalid vendor ID",
        0x5: "invalid IO-Link version",
        0x6: "invalid frame capability",
        0x7: "invalid cycle time",
        0x8: "invalid input length",
        0x9: "invalid output length",
        0xA: "no device",
        0xB: "PreOP or data-storage error",
    }
    parts = [modes.get(mode, f"mode 0x{mode:X}")]
    if low & 0x08:
        parts.append("process data invalid")
    if high in faults:
        parts.append(faults[high])
    elif high:
        parts.append(f"diagnostic 0x{high:X}")
    return ", ".join(parts)


@dataclass(frozen=True)
class MappedEntry:
    direction: str
    index: int
    subindex: int
    bit_length: int
    bit_offset: int


@dataclass(frozen=True)
class FieldView:
    key: str
    name: str
    direction: str
    kind: str
    value: object


_FSOE_COMMANDS = {
    0x00: "idle",
    0x08: "Fail-safe",
    0x2A: "Reset",
    0x36: "Process data",
    0x4E: "Session",
    0x52: "Parameter",
    0x64: "Connection",
}


def fsoe_command_name(value: int) -> str:
    return _FSOE_COMMANDS.get(value, f"0x{value:02X}")


def read_bits(image: bytes, bit_offset: int, bit_length: int) -> int:
    value = 0
    for bit in range(bit_length):
        pos = bit_offset + bit
        byte_index = pos // 8
        if byte_index >= len(image):
            break
        if image[byte_index] & (1 << (pos % 8)):
            value |= 1 << bit
    return value


def describe_safety(
    identity: Identity,
    entries: list[MappedEntry],
    inputs: bytes,
    outputs: bytes,
) -> tuple[list[FieldView], str]:
    """Name a TwinSAFE process image.

    The cyclic bytes are an FSoE frame. Safe input levels are only meaningful
    while the command is Process data. CRC words are left out of the list.
    """
    if entries:
        return _describe_mapped_safety(identity, entries, inputs, outputs)
    return _describe_el1918_frame(identity, inputs, outputs)


def _describe_el1918_frame(
    identity: Identity,
    inputs: bytes,
    outputs: bytes = b"",
) -> tuple[list[FieldView], str]:
    """12-byte EL1918 frame: command, 7-byte safe image, CRC, connection id."""
    if identity.number != 1918 or len(inputs) != 12 or inputs[0] not in _FSOE_COMMANDS or inputs[0] == 0:
        return [], ""
    command = inputs[0]
    views = [
        FieldView("fsoe-cmd", "FSoE command", "input", "text", fsoe_command_name(command)),
        FieldView(
            "fsoe-conn",
            "Connection ID",
            "input",
            "text",
            str(int.from_bytes(inputs[10:12], "little")),
        ),
    ]
    if command == 0x36:
        views.extend(_safe_input_views(inputs[1], inputs[2]))
    else:
        views.append(
            FieldView(
                "safe-inputs",
                "Safe inputs",
                "input",
                "text",
                f"not valid while the connection is {fsoe_command_name(command)}",
            )
        )
    if outputs and not any(outputs):
        views.append(FieldView("safe-ack", "Error acknowledge", "output", "text", "idle"))
    return views, _safety_note(identity, command)


def _describe_mapped_safety(
    identity: Identity,
    entries: list[MappedEntry],
    inputs: bytes,
    outputs: bytes,
) -> tuple[list[FieldView], str]:
    command = _input_command(entries, inputs)
    safe_data = [entry for entry in entries if entry.direction == "input" and _is_safe_data(entry)]
    data_ids = {id(entry) for entry in safe_data}
    expand = identity.number == 1918 and command == 0x36 and len(safe_data) >= 2
    views: list[FieldView] = []
    data_done = False
    for entry in entries:
        if entry.index == 0 or entry.bit_length <= 0 or _is_crc(entry):
            continue
        if id(entry) in data_ids and identity.number == 1918:
            if not data_done:
                data_done = True
                if expand:
                    byte0 = read_bits(inputs, safe_data[0].bit_offset, 8)
                    byte1 = read_bits(inputs, safe_data[1].bit_offset, 8)
                    views.extend(_safe_input_views(byte0, byte1))
                else:
                    state = fsoe_command_name(command) if command is not None else "this state"
                    views.append(
                        FieldView(
                            "safe-inputs",
                            "Safe inputs",
                            "input",
                            "text",
                            f"not valid while the connection is {state}",
                        )
                    )
            continue
        image = inputs if entry.direction == "input" else outputs
        value = read_bits(image, entry.bit_offset, entry.bit_length)
        if entry.bit_length == 1:
            kind = "bool"
            shown: object = bool(value)
        elif _is_command(entry):
            kind = "text"
            shown = fsoe_command_name(value)
        elif _is_conn_id(entry):
            kind = "text"
            shown = str(value)
        else:
            kind = "text"
            shown = f"0x{value:X}"
        views.append(
            FieldView(
                f"{entry.direction}-{entry.index:04X}-{entry.subindex:02X}-{entry.bit_offset}",
                _entry_name(entry),
                entry.direction,
                kind,
                shown,
            )
        )
    if not views:
        return [], ""
    return views, _safety_note(identity, command)


def _safe_input_views(byte0: int, byte1: int) -> list[FieldView]:
    packed = byte0 | (byte1 << 8)
    views: list[FieldView] = []
    for module in range(8):
        shift = module * 2
        number = module + 1
        views.append(FieldView(f"safe-in-{number}", f"Input {number}", "input", "bool", bool(packed & (1 << shift))))
        views.append(
            FieldView(
                f"safe-fault-{number}",
                f"Input {number} fault",
                "input",
                "bool",
                bool(packed & (1 << (shift + 1))),
            )
        )
    return views


def _input_command(entries: list[MappedEntry], inputs: bytes) -> int | None:
    for entry in entries:
        if entry.direction == "input" and _is_command(entry):
            return read_bits(inputs, entry.bit_offset, 8)
    return None


def _is_command(entry: MappedEntry) -> bool:
    return _fsoe_header(entry) and entry.bit_length == 8 and entry.subindex == 1


def _is_conn_id(entry: MappedEntry) -> bool:
    return _fsoe_header(entry) and entry.bit_length == 16 and entry.subindex == 2


def _is_crc(entry: MappedEntry) -> bool:
    return _fsoe_header(entry) and entry.bit_length == 16 and entry.subindex >= 3


def _is_safe_data(entry: MappedEntry) -> bool:
    return (
        entry.bit_length == 8
        and (entry.index & 0xF) == 1
        and 0x6000 <= entry.index <= 0x70F0
    )


def _fsoe_header(entry: MappedEntry) -> bool:
    return (entry.index & 0xF) == 0 and 0x6000 <= entry.index <= 0x70F0


def _entry_name(entry: MappedEntry) -> str:
    if _is_command(entry):
        return "FSoE command"
    if _is_conn_id(entry):
        return "Connection ID"
    if _is_safe_data(entry):
        return f"Safe data {entry.subindex}"
    if entry.bit_length == 1:
        return f"0x{entry.index:04X}:{entry.subindex:02X}"
    return f"0x{entry.index:04X}:{entry.subindex:02X}"


def _safety_note(identity: Identity, command: int | None) -> str:
    if identity.number == 1918 and command == 0x36:
        return "TwinSAFE inputs. A fault lamp is a module error for that input."
    if identity.number == 1918 and command is not None:
        return (
            f"TwinSAFE inputs. The connection is in {fsoe_command_name(command)}, "
            "so the safe input levels are not in this data."
        )
    if command not in (None, 0x36):
        return f"TwinSAFE connection is in {fsoe_command_name(command)}."
    return "TwinSAFE process data."


def terminal_allows_output(identity: Identity, kind: str) -> bool:
    """True when this terminal's output image may be forced for this data kind."""
    io_class = classify(identity.family, identity.number, identity.type_name)
    if io_class in ("digital_out", "digital_both"):
        return kind == "bool"
    if io_class in ("analog_out", "analog_both"):
        return kind == "int16"
    return False


def parse_io_symbol(name: str) -> ParsedSymbol | None:
    """Pull the terminal and direction out of a TwinCAT I/O symbol name.

    The last ``Term N (ELxxxx)`` wins, so a path that includes the coupler
    still lands on the terminal. Names without an Input or Output suffix are
    ignored.
    """
    direction_match = _DIRECTION_RE.search(name.strip())
    if direction_match is None:
        return None
    direction = direction_match.group(1).lower()
    if direction not in ("input", "output"):
        return None

    terms = list(_TERM_RE.finditer(name))
    if terms:
        term = int(terms[-1].group(1))
        type_token = terms[-1].group(2).strip()
        type_match = _TYPE_RE.search(type_token)
        type_name = (
            f"{type_match.group(1).upper()}{int(type_match.group(2))}"
            if type_match
            else type_token
        )
        label_start = terms[-1].end()
    else:
        term = None
        type_match = _TYPE_RE.search(name)
        if type_match is None:
            return None
        type_name = f"{type_match.group(1).upper()}{int(type_match.group(2))}"
        label_start = type_match.end()

    label = name[label_start : direction_match.start()]
    label = label.strip(" .^_")
    if not label:
        label = "Channel"
    return ParsedSymbol(term=term, type_name=type_name, label=label, direction=direction)


def assign_symbols(
    slaves: list[tuple[int, str]],
    symbols: list[ParsedSymbol],
) -> dict[int, list[ParsedSymbol]]:
    """Match symbol groups to slaves of the same type.

    One slave of a type takes every symbol of that type. Several slaves take
    symbols only when each symbol has a Term number and the counts match,
    zipped in Term order. A mismatch assigns nothing for that type.
    """
    positions_by_type: dict[str, list[int]] = {}
    for position, type_name in slaves:
        positions_by_type.setdefault(type_name.upper(), []).append(position)

    symbols_by_type: dict[str, list[ParsedSymbol]] = {}
    for symbol in symbols:
        if symbol.type_name:
            symbols_by_type.setdefault(symbol.type_name.upper(), []).append(symbol)

    assigned: dict[int, list[ParsedSymbol]] = {position: [] for position, _ in slaves}
    for type_name, group in symbols_by_type.items():
        positions = positions_by_type.get(type_name, [])
        if len(positions) == 1:
            assigned[positions[0]].extend(group)
            continue
        if len(positions) == 0:
            continue
        terms: list[int] = []
        complete = True
        for symbol in group:
            if symbol.term is None:
                complete = False
                break
            if symbol.term not in terms:
                terms.append(symbol.term)
        if not complete or len(terms) != len(positions):
            continue
        term_to_position = dict(zip(sorted(terms), sorted(positions)))
        for symbol in group:
            if symbol.term is not None:
                assigned[term_to_position[symbol.term]].append(symbol)
    return assigned


def kind_from_plc_type(symtype: str) -> str | None:
    """Map a TwinCAT symbol type onto the kinds this tool can show."""
    token = symtype.strip().upper()
    if token in {"BOOL", "BIT"}:
        return "bool"
    if token in {"INT", "INT16"}:
        return "int16"
    return None


def get_bit(data: bytes, index: int) -> bool:
    if index < 0 or index // 8 >= len(data):
        raise IndexError(index)
    return bool(data[index // 8] & (1 << (index % 8)))


def set_bit(data: bytearray, index: int, value: bool) -> None:
    if index < 0 or index // 8 >= len(data):
        raise IndexError(index)
    mask = 1 << (index % 8)
    if value:
        data[index // 8] |= mask
    else:
        data[index // 8] &= ~mask & 0xFF


def get_uint32(data: bytes, channel: int) -> int:
    start = channel * 4
    chunk = data[start : start + 4]
    if len(chunk) != 4:
        raise IndexError(channel)
    return int.from_bytes(chunk, "little")


def get_int16(data: bytes, channel: int) -> int:
    start = channel * 2
    chunk = data[start : start + 2]
    if len(chunk) != 2:
        raise IndexError(channel)
    return int.from_bytes(chunk, "little", signed=True)


def set_int16(data: bytearray, channel: int, value: int) -> None:
    start = channel * 2
    if start + 2 > len(data):
        raise IndexError(channel)
    clamped = max(-32768, min(32767, int(value)))
    data[start : start + 2] = clamped.to_bytes(2, "little", signed=True)


def _refine_from_coe_name(
    family: str | None,
    number: int | None,
    type_name: str,
    coe_name: str,
) -> tuple[str | None, int | None, str]:
    match = _TYPE_RE.search(coe_name.strip())
    if match is None:
        return family, number, type_name
    family = match.group(1).upper()
    number = int(match.group(2))
    return family, number, f"{family}{number}"


def _decode_link(link_byte: int) -> tuple[str, bool]:
    if link_byte == 0:
        return "ok", True
    ports = [
        name
        for mask, name in ((0x10, "A"), (0x20, "B"), (0x40, "C"), (0x80, "D"))
        if link_byte & mask
    ]
    parts: list[str] = []
    if link_byte & 0x04:
        if ports:
            parts.append("link missing at port " + ", ".join(ports))
        else:
            parts.append("link missing")
    elif ports:
        parts.append("port " + ", ".join(ports))
    if link_byte & 0x01:
        parts.append("link not present")
    if link_byte & 0x02:
        parts.append("no communication")
    if link_byte & 0x08:
        parts.append("additional link")
    text = ", ".join(parts) if parts else f"0x{link_byte:02X}"
    return text, False


def _append_digital(
    channels: list[ChannelSpec],
    raw: list[RawChunk],
    direction: str,
    image: bytes,
    hint: int | None,
    writable: bool,
    bit_offset: int = 0,
    first_number: int = 1,
    connector: int | None = None,
) -> None:
    count, extra = _split_digital(image, hint, bit_offset)
    prefix = "in" if direction == "input" else "out"
    label = "Input" if direction == "input" else "Output"
    for step in range(count):
        bit = bit_offset + step
        name = f"{label} {first_number + step}"
        if connector is not None:
            name = f"{name} · connector {connector + step}"
        channels.append(
            ChannelSpec(
                key=f"{prefix}-bool-{bit}",
                name=name,
                direction=direction,
                kind="bool",
                index=bit,
                writable=writable and direction == "output",
            )
        )
    if extra:
        raw.append(RawChunk(direction=direction, hex=extra.hex()))


def _append_analog(
    channels: list[ChannelSpec],
    raw: list[RawChunk],
    direction: str,
    image: bytes,
    hint: int | None,
    writable: bool,
) -> None:
    count, extra = _split_analog(image, hint)
    prefix = "in" if direction == "input" else "out"
    for index in range(count):
        channels.append(
            ChannelSpec(
                key=f"{prefix}-int-{index}",
                name=f"{'Input' if direction == 'input' else 'Output'} {index + 1}",
                direction=direction,
                kind="int16",
                index=index,
                writable=writable and direction == "output",
            )
        )
    if extra:
        raw.append(RawChunk(direction=direction, hex=extra.hex()))


def _append_iolink(
    channels: list[ChannelSpec],
    raw: list[RawChunk],
    image: bytes,
    ports: int,
) -> None:
    """IO-Link master inputs: 2 device bits, then one status byte per port.

    Device diag is the first mapped bit and device state is the second.
    Port process data, when a device is configured, follows that header.
    EL6224 uses 4 ports. An 8-port master uses the same header plus 8 bytes.
    """
    width = 2 + ports
    if len(image) < width:
        _append_raw(raw, "input", image)
        return
    channels.append(
        ChannelSpec("iolink-diag", "Device event", "input", "bool", 0, False)
    )
    channels.append(
        ChannelSpec("iolink-lost", "Communication lost", "input", "bool", 1, False)
    )
    for port in range(ports):
        channels.append(
            ChannelSpec(
                f"iolink-port-{port + 1}",
                f"Port {port + 1}",
                "input",
                "iolink",
                2 + port,
                False,
            )
        )
    if len(image) > width:
        raw.append(RawChunk("input", image[width:].hex()))


def _append_uint32(
    channels: list[ChannelSpec],
    raw: list[RawChunk],
    direction: str,
    image: bytes,
    hint: int | None,
    label: str,
) -> None:
    available = len(image) // 4
    if available == 0:
        _append_raw(raw, direction, image)
        return
    count = min(hint if hint is not None else available, available)
    if hint is None and available > 8:
        _append_raw(raw, direction, image)
        return
    prefix = "in" if direction == "input" else "out"
    for index in range(count):
        channels.append(
            ChannelSpec(
                key=f"{prefix}-u32-{index}",
                name=f"{label} {index + 1}",
                direction=direction,
                kind="uint32",
                index=index,
                writable=False,
            )
        )
    extra = image[count * 4 :]
    if extra:
        raw.append(RawChunk(direction=direction, hex=extra.hex()))


def _append_raw(raw: list[RawChunk], direction: str, image: bytes) -> None:
    if image:
        raw.append(RawChunk(direction=direction, hex=image.hex()))


def _split_digital(image: bytes, hint: int | None, bit_offset: int = 0) -> tuple[int, bytes]:
    capacity = len(image) * 8
    if capacity <= bit_offset:
        return 0, image
    if hint is None:
        if capacity <= 32:
            return capacity - bit_offset, b""
        return 0, image
    count = min(hint, capacity - bit_offset)
    used = (bit_offset + count + 7) // 8
    return count, image[used:]


def _split_analog(image: bytes, hint: int | None) -> tuple[int, bytes]:
    words = len(image) // 2
    if words == 0:
        return 0, image
    if hint is None:
        if words <= 16 and len(image) % 2 == 0:
            return words, b""
        return 0, image
    count = min(hint, words)
    return count, image[count * 2 :]
