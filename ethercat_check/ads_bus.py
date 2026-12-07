"""Read a live EtherCAT bus through TwinCAT ADS.

Slave identity uses the EtherCAT master AMS Net ID, port 65535. Channel values
use the I/O ADS port from the device ADS tab. Output writes stay closed unless
TwinCAT is in Config and Free Run is already on. This module never changes
that mode.
"""

from __future__ import annotations

import ctypes
import re
import threading
from dataclasses import dataclass

from ethercat_check.modules import lookup
from ethercat_check.decode import (
    ChannelSpec,
    Identity,
    ParsedSymbol,
    SlaveStatus,
    assign_symbols,
    decode_identity,
    decode_status,
    kind_from_plc_type,
    parse_io_symbol,
    terminal_allows_output,
)

_PORT_MASTER = 65535
_PORT_SYSTEM = 10000
_PORT_IO_DRIVER = 300
_IG_SLAVE_COUNT = 0x6
_IG_ADDRESSES = 0x7
_IG_STATE = 0x9
_IG_IDENTITY = 0x11
_IG_COE = 0xF302
_IG_FREE_RUN = 0x5000
_IO_FREE_RUN = 0x27
_COE_DEVICE_NAME = 0x1008
_ADSSTATE_RUN = 5
_ADSSTATE_CONFIG = 15
_MAX_SLAVES = 512

_NET_ID_RE = re.compile(r"^(\d{1,3}\.){5}\d{1,3}$")


class AdsError(Exception):
    """The ADS session cannot do what was asked."""


@dataclass
class _Symbol:
    parsed: ParsedSymbol
    name: str
    index_group: int
    index_offset: int
    kind: str | None
    symtype: str
    writable: bool


@dataclass
class _Slave:
    position: int
    address: int
    identity: Identity
    status: SlaveStatus
    symbols: list[_Symbol]


class AdsBus:
    """One ADS session to a CX. Methods are safe to call from worker threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pyads: object | None = None
        self._route = None
        self._free_run_conn = None
        self._master = None
        self._io = None
        self._slaves: list[_Slave] = []
        self.connected = False
        self.twincat_state = ""
        self.free_run: bool | None = None
        self.values_note = ""
        self.error = ""

    def status(self) -> dict[str, object]:
        with self._lock:
            allowed, reason = self._writes_open()
            return {
                "connected": self.connected,
                "twincat_state": self.twincat_state,
                "free_run": self.free_run,
                "writes_open": allowed,
                "write_block_reason": reason,
                "values_note": self.values_note,
                "error": self.error,
                "slave_count": len(self._slaves),
            }

    def connect(
        self,
        ip: str,
        route_net_id: str,
        master_net_id: str,
        io_port: int | None,
    ) -> None:
        ip = _check_ip(ip)
        route_net_id = _check_net_id(route_net_id, "Route AMS Net ID")
        master_net_id = (
            _check_net_id(master_net_id, "EtherCAT master AMS Net ID")
            if master_net_id.strip()
            else route_net_id
        )
        if io_port is not None and not 1 <= io_port <= 65535:
            raise AdsError("The I/O ADS port must be between 1 and 65535.")

        pyads = _load_pyads()
        self.disconnect()
        route = free_run_conn = master = io = None
        try:
            route = _open(pyads, route_net_id, _PORT_SYSTEM, ip)
            free_run_conn = _open(pyads, route_net_id, _PORT_IO_DRIVER, ip)
            master = _open(pyads, master_net_id, _PORT_MASTER, ip)
            twincat_state = _read_twincat_state(route)
            free_run = _read_free_run(free_run_conn)
            slaves = _scan_slaves(pyads, master)
            note = ""
            if io_port is None:
                note = (
                    "No I/O ADS port was entered, so channel values are hidden. "
                    "Copy the ADS Server Port from the EtherCAT device ADS tab."
                )
            else:
                try:
                    io = _open(pyads, route_net_id, io_port, ip)
                    _attach_symbols(io, slaves)
                    if not any(slave.symbols for slave in slaves):
                        note = (
                            "The I/O ADS port answered, but it has no terminal "
                            "Input or Output symbols."
                        )
                except AdsError as exc:
                    note = f"Channel values are unavailable: {exc}"
                    _close_quietly(io)
                    io = None
        except Exception:
            for connection in (route, free_run_conn, master, io):
                _close_quietly(connection)
            raise

        with self._lock:
            self._pyads = pyads
            self._route = route
            self._free_run_conn = free_run_conn
            self._master = master
            self._io = io
            self._slaves = slaves
            self.connected = True
            self.twincat_state = twincat_state
            self.free_run = free_run
            self.values_note = note
            self.error = ""

    def disconnect(self) -> None:
        with self._lock:
            connections = (self._route, self._free_run_conn, self._master, self._io)
            self._route = None
            self._free_run_conn = None
            self._master = None
            self._io = None
            self._slaves = []
            self.connected = False
            self.twincat_state = ""
            self.free_run = None
            self.values_note = ""
            self.error = ""
        for connection in connections:
            _close_quietly(connection)

    def rows(self) -> list[dict[str, object]]:
        with self._lock:
            if not self.connected or self._master is None:
                return []
            problems: list[str] = []
            try:
                self.twincat_state = _read_twincat_state(self._route)
            except Exception as exc:
                self.twincat_state = ""
                problems.append(str(exc))
            try:
                self.free_run = _read_free_run(self._free_run_conn)
            except Exception as exc:
                self.free_run = None
                problems.append(str(exc))
            try:
                self._refresh_states()
            except Exception as exc:
                problems.append(str(exc))
            self.error = " ".join(problems)
            return [_row(slave) for slave in self._slaves]

    def channels(self, position: int) -> dict[str, object]:
        with self._lock:
            self._require_connected()
            slave = self._slave(position)
            allowed, reason = self._writes_open()
            channels = [_channel_payload(symbol, self._read_symbol(symbol), allowed) for symbol in slave.symbols]
            note = self.values_note
            if slave.symbols:
                note = ""
            elif not note:
                note = "No I/O symbols are mapped to this slave."
            return {
                "position": slave.position,
                "name": slave.identity.display_name,
                "type_name": slave.identity.type_name,
                "writes_open": allowed,
                "write_block_reason": reason,
                "note": note,
                "channels": channels,
                "raw": [],
            }

    def write(self, position: int, key: str, value: object) -> None:
        with self._lock:
            self._require_connected()
            allowed, reason = self._writes_open()
            if not allowed:
                raise AdsError(reason)
            slave = self._slave(position)
            symbol = next((item for item in slave.symbols if item.name == key), None)
            if symbol is None or not symbol.writable or symbol.kind is None or self._io is None:
                raise AdsError("This channel cannot be forced.")
            plc_type = _plc_write_type(self._pyads, symbol.kind)
            encoded = _encode_write(symbol.kind, value)
            try:
                self._io.write(symbol.index_group, symbol.index_offset, encoded, plc_type)
            except Exception as exc:
                raise AdsError(f"ADS write failed: {exc}") from exc

    def _require_connected(self) -> None:
        if not self.connected or self._master is None:
            raise AdsError("Not connected.")

    def _slave(self, position: int) -> _Slave:
        for slave in self._slaves:
            if slave.position == position:
                return slave
        raise AdsError("Unknown slave.")

    def _writes_open(self) -> tuple[bool, str]:
        if not self.connected:
            return False, "Not connected."
        if self.twincat_state != "Config":
            if self.twincat_state == "Run":
                return False, "TwinCAT is in Run. Output writes stay off."
            return False, "TwinCAT is not in Config mode. Output writes stay off."
        if self.free_run is not True:
            return False, "Free Run is not active. Output writes stay off."
        return True, ""

    def _refresh_states(self) -> None:
        if not self._slaves or self._master is None:
            return
        raw = _read_bytes(self._master, _IG_STATE, 0, len(self._slaves) * 2)
        if len(raw) < len(self._slaves) * 2:
            raise AdsError("The slave state list was shorter than expected.")
        for index, slave in enumerate(self._slaves):
            slave.status = decode_status(raw[index * 2], raw[index * 2 + 1])

    def _read_symbol(self, symbol: _Symbol) -> object:
        if self._io is None or symbol.kind is None:
            return None
        plc_type = _plc_write_type(self._pyads, symbol.kind)
        try:
            value = self._io.read(symbol.index_group, symbol.index_offset, plc_type)
        except Exception:
            return None
        if symbol.kind == "bool":
            return bool(value)
        if isinstance(value, int) and not isinstance(value, bool):
            return int(value)
        return None


def _load_pyads() -> object:
    try:
        import pyads
    except ImportError as exc:
        raise AdsError("pyads is not installed.") from exc
    except OSError as exc:
        raise AdsError(
            "pyads could not load the TwinCAT ADS libraries. "
            "Install TwinCAT, or the ADS router, on this PC."
        ) from exc
    return pyads


def _open(pyads: object, net_id: str, port: int, ip: str) -> object:
    connection = pyads.Connection(net_id, port, ip)
    try:
        connection.open()
        if hasattr(connection, "set_timeout"):
            connection.set_timeout(3000)
    except Exception as exc:
        _close_quietly(connection)
        raise AdsError(
            "Could not open the ADS route. Add the CX in the TwinCAT router "
            f"on this PC, then try again. ({exc})"
        ) from exc
    return connection


def _route_or(exc: Exception, fallback: str) -> AdsError:
    text = str(exc)
    if "Missing ADS routes" in text or "Target machine not found" in text:
        return AdsError(
            "No ADS route to that Net ID. Add the CX in the TwinCAT router "
            "on this PC, then try again."
        )
    return AdsError(f"{fallback}: {text}")


def _close_quietly(connection: object | None) -> None:
    if connection is None:
        return
    try:
        connection.close()
    except Exception:
        return


def _read_twincat_state(connection: object) -> str:
    try:
        state = connection.read_state()
    except Exception as exc:
        raise _route_or(exc, "Could not read the TwinCAT state") from exc
    code = int(state[0])
    if code == _ADSSTATE_CONFIG:
        return "Config"
    if code == _ADSSTATE_RUN:
        return "Run"
    return f"state {code}"


def _read_free_run(connection: object) -> bool | None:
    """Read Free Run. An unclear answer stays None so writes remain closed."""
    try:
        import pyads

        value = connection.read(_IG_FREE_RUN, _IO_FREE_RUN, pyads.PLCTYPE_UDINT)
    except Exception:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number == 1:
        return True
    if number == 0:
        return False
    return None


def _scan_slaves(pyads: object, master: object) -> list[_Slave]:
    try:
        count = int(master.read(_IG_SLAVE_COUNT, 0, pyads.PLCTYPE_UINT))
    except Exception as exc:
        raise _route_or(
            exc,
            "The EtherCAT master did not answer on port 65535. "
            "Check the master AMS Net ID on the EtherCAT tab",
        ) from exc
    if count < 0 or count > _MAX_SLAVES:
        raise AdsError(f"Unexpected slave count: {count}.")
    if count == 0:
        return []

    try:
        addresses = master.read(_IG_ADDRESSES, 0, pyads.PLCTYPE_UINT * count)
        states = _read_bytes(master, _IG_STATE, 0, count * 2)
    except Exception as exc:
        raise AdsError(f"Could not read the slave list: {exc}") from exc

    slaves: list[_Slave] = []
    for position, address in enumerate(int(item) for item in addresses):
        identity = _read_identity(pyads, master, address)
        status = decode_status(states[position * 2], states[position * 2 + 1])
        slaves.append(
            _Slave(
                position=position,
                address=address,
                identity=identity,
                status=status,
                symbols=[],
            )
        )
    return slaves


def _read_identity(pyads: object, master: object, address: int) -> Identity:
    try:
        raw = master.read(_IG_IDENTITY, address, pyads.PLCTYPE_UDINT * 4)
        vendor, product, revision, serial = (int(item) for item in raw)
    except Exception as exc:
        raise AdsError(f"Could not read identity for slave address {address}: {exc}") from exc
    coe_name = _read_device_name(master, address)
    return decode_identity(vendor, product, revision, serial, coe_name)


def _read_device_name(master: object, address: int) -> str:
    """CoE 0x1008 is served on the slave's own ADS port."""
    previous = _destination_port(master)
    try:
        _set_destination_port(master, address)
        raw = _read_bytes(master, _IG_COE, _COE_DEVICE_NAME << 16, 64, check_length=False)
    except Exception:
        return ""
    finally:
        if previous is not None:
            _set_destination_port(master, previous)
    return raw.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()


def _attach_symbols(io: object, slaves: list[_Slave]) -> None:
    try:
        uploaded = io.get_all_symbols()
    except Exception as exc:
        raise AdsError(f"symbol upload failed ({exc})") from exc

    pairs: list[tuple[ParsedSymbol, object]] = []
    for symbol in uploaded:
        name = str(getattr(symbol, "name", "") or "")
        parsed = parse_io_symbol(name)
        if parsed is not None and parsed.type_name:
            pairs.append((parsed, symbol))

    assigned = assign_symbols(
        [(slave.position, slave.identity.type_name) for slave in slaves],
        [parsed for parsed, _symbol in pairs],
    )
    by_id = {id(parsed): symbol for parsed, symbol in pairs}
    slaves_by_position = {slave.position: slave for slave in slaves}
    for position, group in assigned.items():
        slave = slaves_by_position[position]
        for parsed in group:
            symbol = by_id.get(id(parsed))
            if symbol is None:
                continue
            raw_type = getattr(symbol, "symbol_type", None)
            if not isinstance(raw_type, str):
                raw_type = getattr(symbol, "symtype", "")
            symtype = str(raw_type or "")
            kind = kind_from_plc_type(symtype)
            try:
                index_group = int(symbol.index_group)
                index_offset = int(symbol.index_offset)
            except (TypeError, ValueError):
                continue
            writable = (
                parsed.direction == "output"
                and kind is not None
                and terminal_allows_output(slave.identity, kind)
            )
            slave.symbols.append(
                _Symbol(
                    parsed=parsed,
                    name=str(symbol.name),
                    index_group=index_group,
                    index_offset=index_offset,
                    kind=kind,
                    symtype=symtype,
                    writable=writable,
                )
            )


def _read_bytes(
    connection: object,
    index_group: int,
    index_offset: int,
    length: int,
    check_length: bool = True,
) -> bytes:
    if length <= 0:
        return b""
    array_type = ctypes.c_ubyte * length
    result = connection.read(
        index_group,
        index_offset,
        array_type,
        return_ctypes=True,
        check_length=check_length,
    )
    return bytes(result)[:length]


def _destination_port(connection: object) -> int | None:
    # pyads refuses Connection.ams_port writes while the port is open.
    # The request uses _adr, and that port can still be changed.
    address = getattr(connection, "_adr", None)
    if address is not None and hasattr(address, "port"):
        return int(address.port)
    return None


def _set_destination_port(connection: object, port: int) -> None:
    address = getattr(connection, "_adr", None)
    if address is None or not hasattr(address, "port"):
        raise AdsError("The ADS connection has no destination port.")
    address.port = port


def _plc_write_type(pyads: object, kind: str) -> object:
    if kind == "bool":
        return pyads.PLCTYPE_BOOL
    if kind == "int16":
        return pyads.PLCTYPE_INT
    raise AdsError("This channel cannot be forced.")


def _encode_write(kind: str, value: object) -> bool | int:
    if kind == "bool":
        if not isinstance(value, bool):
            raise AdsError("Digital outputs take true or false.")
        return value
    if isinstance(value, bool) or not isinstance(value, int):
        raise AdsError("Analog outputs take an integer.")
    return max(-32768, min(32767, value))


def _channel_payload(symbol: _Symbol, value: object, writes_open: bool) -> dict[str, object]:
    return {
        "key": symbol.name,
        "name": symbol.parsed.label,
        "direction": symbol.parsed.direction or "",
        "kind": symbol.kind or "other",
        "symtype": symbol.symtype,
        "writable": symbol.writable,
        "enabled": symbol.writable and writes_open,
        "value": value,
    }


def _row(slave: _Slave) -> dict[str, object]:
    status = slave.status
    if not status.link_ok or status.error:
        row_class = "bad"
    elif not status.in_op:
        row_class = "warn"
    else:
        row_class = ""
    identity = slave.identity
    module = lookup(identity.family, identity.number)
    return {
        "position": slave.position,
        "address": slave.address,
        "name": identity.display_name,
        "type": identity.type_name,
        "group": module.group,
        "vendor_id": f"0x{identity.vendor_id:08X}",
        "product_code": f"0x{identity.product_code:08X}",
        "revision": f"0x{identity.revision:08X}",
        "serial": str(identity.serial),
        "state": status.state,
        "link": status.link,
        "error": status.error_text,
        "marked": status.marked,
        "row_class": row_class,
    }


def _check_ip(value: str) -> str:
    text = value.strip()
    parts = text.split(".")
    if len(parts) != 4 or not all(part.isdigit() and 0 <= int(part) <= 255 for part in parts):
        raise AdsError("Enter the CX IP address as four numbers.")
    return text


def _check_net_id(value: str, label: str) -> str:
    text = value.strip()
    if not _NET_ID_RE.match(text):
        raise AdsError(f"{label} is six numbers separated by dots.")
    if any(int(part) > 255 for part in text.split(".")):
        raise AdsError(f"{label} has a number above 255.")
    return text
