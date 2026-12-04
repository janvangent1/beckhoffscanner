"""Decode Beckhoff EtherCAT identity, link state, and process image.

Beckhoff product codes store the order number in the high word (1008 → 0x03F0)
and a family byte in the low word (0x30 is EL, 0x2C is EK). The cyclic channel
list is inferred from that number plus the mapped PDO length. Anything that is
not ordinary digital or analog I/O stays monitor-only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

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

_IO_FAMILIES = frozenset({"EL", "ES", "EP", "EJ", "EK"})

_STATE_NAMES = {
    0x01: "INIT",
    0x02: "PREOP",
    0x03: "BOOT",
    0x04: "SAFEOP",
    0x08: "OP",
}

_TERM_RE = re.compile(r"Term\s+(\d+)\s*\(([^)]+)\)", re.IGNORECASE)
_TYPE_RE = re.compile(r"\b(AX|EK|EL|EP|ES|EJ)(\d{4})\b", re.IGNORECASE)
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
        if (product_code & 0xFF) == 0x52 and family_byte in _FAMILY_BY_CODE:
            family = _FAMILY_BY_CODE[family_byte]
            type_name = f"{family}{number}"
        else:
            type_name = f"Beckhoff {number}"
            family = None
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


def decode_link_only(link_byte: int) -> tuple[str, bool]:
    return _decode_link(link_byte)


def layout_process(
    identity: Identity,
    input_image: bytes,
    output_image: bytes,
) -> ProcessLayout:
    """Split PDO bytes into channels. Leftover bytes stay raw and not writable."""
    io_class = classify(identity.family, identity.number, identity.type_name)
    hint = channel_hint(identity.number)
    channels: list[ChannelSpec] = []
    raw: list[RawChunk] = []

    if io_class == "digital_in":
        _append_digital(channels, raw, "input", input_image, hint, writable=False)
        _append_raw(raw, "output", output_image)
    elif io_class == "digital_out":
        _append_raw(raw, "input", input_image)
        _append_digital(channels, raw, "output", output_image, hint, writable=True)
    elif io_class == "digital_both":
        _append_digital(channels, raw, "input", input_image, hint, writable=False)
        _append_digital(channels, raw, "output", output_image, hint, writable=True)
    elif io_class == "analog_in":
        _append_analog(channels, raw, "input", input_image, hint, writable=False)
        _append_raw(raw, "output", output_image)
    elif io_class == "analog_out":
        _append_raw(raw, "input", input_image)
        _append_analog(channels, raw, "output", output_image, hint, writable=True)
    else:
        _append_raw(raw, "input", input_image)
        _append_raw(raw, "output", output_image)

    return ProcessLayout(io_class=io_class, channels=channels, raw=raw)


def classify(family: str | None, number: int | None, type_name: str) -> str:
    """Return safety, drive, an I/O class, or other. other is monitor-only."""
    if family == "AX" or type_name.upper().startswith("AX"):
        return "drive"
    if family not in _IO_FAMILIES or number is None:
        return "other"
    if 1900 <= number <= 1999 or 2900 <= number <= 2999 or 6900 <= number <= 6999:
        return "safety"
    if 7000 <= number <= 7999:
        return "drive"
    if 1200 <= number <= 1299:
        return "digital_both"
    if 1000 <= number <= 1899:
        return "digital_in"
    if 2000 <= number <= 2899:
        return "digital_out"
    if 3000 <= number <= 3999:
        return "analog_in"
    if 4000 <= number <= 4999:
        return "analog_out"
    return "other"


def channel_hint(number: int | None) -> int | None:
    """Channel count encoded in a Beckhoff order number, when the pattern is clear.

    A last digit of 1, 2, 4, or 8 is the channel count (EL1008, EL2004).
    A number ending in 09 is the 16-channel form (EL1809). Feature codes such
    as EL1259 do not match and return None, so a large PDO stays raw.
    """
    if number is None:
        return None
    if number % 100 == 9:
        return 16
    last = number % 10
    if last in (1, 2, 4, 8):
        return last
    return None


def terminal_allows_output(identity: Identity, kind: str) -> bool:
    """True when this terminal's output image may be forced for this data kind."""
    io_class = classify(identity.family, identity.number, identity.type_name)
    if io_class in ("digital_out", "digital_both"):
        return kind == "bool"
    if io_class == "analog_out":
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
) -> None:
    count, extra = _split_digital(image, hint)
    prefix = "in" if direction == "input" else "out"
    for index in range(count):
        channels.append(
            ChannelSpec(
                key=f"{prefix}-bool-{index}",
                name=f"{'Input' if direction == 'input' else 'Output'} {index + 1}",
                direction=direction,
                kind="bool",
                index=index,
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


def _append_raw(raw: list[RawChunk], direction: str, image: bytes) -> None:
    if image:
        raw.append(RawChunk(direction=direction, hex=image.hex()))


def _split_digital(image: bytes, hint: int | None) -> tuple[int, bytes]:
    capacity = len(image) * 8
    if capacity == 0:
        return 0, b""
    if hint is None:
        if capacity <= 16:
            return capacity, b""
        return 0, image
    count = min(hint, capacity)
    used = (count + 7) // 8
    return count, image[used:]


def _split_analog(image: bytes, hint: int | None) -> tuple[int, bytes]:
    words = len(image) // 2
    if words == 0:
        return 0, image
    if hint is None:
        if words <= 8 and len(image) % 2 == 0:
            return words, b""
        return 0, image
    count = min(hint, words)
    return count, image[count * 2 :]
