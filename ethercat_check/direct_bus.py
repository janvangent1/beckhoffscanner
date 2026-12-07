"""Temporary EtherCAT master for a cabinet check.

The CX must be unplugged. This PC owns the adapter from Scan until Stop.
Outputs stay zero until Arm outputs is on, and Stop forces them back to zero
before the adapter is released.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from ethercat_check.modules import lookup
from ethercat_check.decode import (
    Identity,
    MappedEntry,
    SlaveStatus,
    attention_class,
    classify,
    decode_identity,
    decode_status,
    describe_safety,
    get_bit,
    get_int16,
    get_uint32,
    iolink_port_status,
    layout_process,
    set_bit,
    set_int16,
)


class DirectError(Exception):
    """The temporary master cannot do what was asked."""


@dataclass
class _Slave:
    position: int
    address: int
    identity: Identity
    status: SlaveStatus
    pdo_map: list[MappedEntry] | None = None
    skip: bool = False


class DirectBus:
    """One pysoem master. The cycle thread and the page share a lock."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._master = None
        self._slaves: list[_Slave] = []
        self._phase = "idle"
        self.armed = False
        self.adapter = ""
        self.error = ""
        self._last_wkc = 0
        self._wkc_note = ""
        self._skip_note = ""

    def library_error(self) -> str:
        try:
            _load_pysoem()
        except DirectError as exc:
            return str(exc)
        return ""

    def status(self) -> dict[str, object]:
        with self._lock:
            return {
                "available": self.library_error() == "",
                "library_error": self.library_error(),
                "phase": self._phase,
                "armed": self.armed,
                "adapter": self.adapter,
                "error": self.error,
                "wkc_note": self._wkc_note,
                "slave_count": len(self._slaves),
                "writes_open": self._phase == "running" and self.armed,
            }

    def adapters(self) -> list[dict[str, str]]:
        pysoem = _load_pysoem()
        try:
            found = pysoem.find_adapters()
        except Exception as exc:
            raise DirectError(
                "Could not list network adapters. Install Npcap in "
                f"WinPcap-compatible mode. ({exc})"
            ) from exc
        adapters: list[dict[str, str]] = []
        for item in found:
            name = _text(getattr(item, "name", ""))
            description = _text(getattr(item, "desc", "") or getattr(item, "description", ""))
            if name:
                adapters.append({"name": name, "description": description or name})
        return adapters

    def scan(self, adapter: str) -> None:
        adapter = adapter.strip()
        if not adapter:
            raise DirectError("Choose a network adapter.")
        self.stop()
        pysoem = _load_pysoem()
        master = pysoem.Master()
        try:
            master.open(adapter)
            try:
                master.sdo_read_timeout = 200_000
            except Exception:
                pass
            count = master.config_init()
        except Exception as exc:
            _close_master(master)
            raise DirectError(_open_failure(exc)) from exc
        if count is None or int(count) < 1:
            _close_master(master)
            raise DirectError(
                "No EtherCAT slave answered. Check the cable, and make sure "
                "the CX is not still master of this port."
            )
        slaves = _read_scan(master)
        _attach_pdo_maps(master, slaves)
        with self._lock:
            self._master = master
            self._slaves = slaves
            self._phase = "scanned"
            self.armed = False
            self.adapter = adapter
            self.error = ""
            self._wkc_note = ""
            self._skip_note = ""

    def start(self) -> None:
        with self._lock:
            if self._phase != "scanned" or self._master is None:
                raise DirectError("Scan the adapter first.")
            master = self._master
            _acknowledge_errors(master)
            try:
                master.config_map()
            except Exception as exc:
                raise DirectError(f"Could not map process data: {exc}") from exc
            _attach_pdo_maps(master, self._slaves)
            self._zero_outputs()
            self._skip_note = _settle_safeop(master, self._slaves)

        self._stop.clear()
        self._thread = threading.Thread(target=self._cycle, name="ethercat-cycle", daemon=True)
        self._thread.start()
        try:
            with self._lock:
                master = self._master
                if master is None:
                    raise DirectError("The adapter was closed.")
                for _ in range(10):
                    master.send_processdata()
                    master.receive_processdata(2_000)
                _request_op(master, self._slaves)
            if not self._wait_for_op(master):
                detail = self._op_failure(master)
                self.stop()
                raise DirectError(detail)
        except DirectError:
            raise
        except Exception as exc:
            self.stop()
            raise DirectError(f"Could not reach OP: {exc}") from exc

        with self._lock:
            self._phase = "running"
            self.armed = False
            self._refresh_states()

    def set_armed(self, armed: bool) -> None:
        with self._lock:
            if self._phase != "running":
                raise DirectError("Start the I/O check before arming outputs.")
            self.armed = bool(armed)
            if not self.armed:
                self._zero_outputs()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)
        self._thread = None
        with self._lock:
            master = self._master
            self._master = None
            self._phase = "idle"
            self.armed = False
            self._wkc_note = ""
            self._skip_note = ""
            if master is None:
                return
            try:
                self._zero_outputs_on(master)
                for _ in range(5):
                    master.send_processdata()
                    master.receive_processdata(10_000)
                master.state = _init(master)
                master.write_state()
            except Exception:
                pass
            _close_master(master)

    def rows(self) -> list[dict[str, object]]:
        with self._lock:
            if self._phase == "idle" or self._master is None:
                return []
            self._refresh_states()
            return [_row(slave, self._phase) for slave in self._slaves]

    def channels(self, position: int) -> dict[str, object]:
        with self._lock:
            if self._phase == "idle" or self._master is None:
                raise DirectError("Scan an adapter first.")
            slave = self._slave(position)
            device = self._master.slaves[position]
            try:
                inputs = bytes(device.input)
                outputs = bytes(device.output)
            except Exception:
                inputs = b""
                outputs = b""
            phase = self._phase
            armed = self.armed
            if slave.pdo_map is None and phase != "running":
                slave.pdo_map = _read_pdo_map(device)
            pdo_map = slave.pdo_map or []
        layout = layout_process(slave.identity, inputs, outputs, pdo_map)
        if layout.io_class == "safety":
            views, safety_note = describe_safety(slave.identity, pdo_map, inputs, outputs)
            if views:
                note = safety_note
                if phase != "running":
                    note = f"Start the I/O check to read and write process data. {note}"
                return {
                    "position": slave.position,
                    "name": slave.identity.display_name,
                    "type_name": slave.identity.type_name,
                    "writes_open": False,
                    "write_block_reason": "TwinSAFE outputs are not forced from this page.",
                    "note": note,
                    "channels": [
                        {
                            "key": view.key,
                            "name": view.name,
                            "direction": view.direction,
                            "kind": view.kind,
                            "symtype": "BOOL" if view.kind == "bool" else "status",
                            "writable": False,
                            "enabled": False,
                            "value": view.value,
                        }
                        for view in views
                    ],
                    "raw": [],
                }
        module = lookup(slave.identity.family, slave.identity.number)
        note = ""
        if module.kind == "coupler":
            note = module.note
        elif slave.skip:
            note = _left_out_message([_slave_label(slave)])
        elif phase != "running":
            note = "Start the I/O check to read and write process data."
        if module.note and module.kind != "coupler":
            note = f"{note} {module.note}".strip()
        if layout.io_class == "iolink":
            detail = (
                "IO-Link master. These rows are the port status, not the sensor values. "
                "A disabled port has no IO-Link device configured."
            )
            note = f"{note} {detail}".strip()
        channels: list[dict[str, object]] = []
        for channel in layout.channels:
            image = inputs if channel.direction == "input" else outputs
            if channel.kind == "bool":
                value: object = get_bit(image, channel.index) if image else False
            elif channel.kind == "iolink":
                if channel.index < len(image):
                    value = iolink_port_status(image[channel.index])
                else:
                    value = "—"
            elif channel.kind == "uint32":
                value = get_uint32(image, channel.index) if len(image) >= (channel.index + 1) * 4 else 0
            else:
                value = get_int16(image, channel.index)
            symtype = {
                "bool": "BOOL",
                "int16": "INT",
                "uint32": "UDINT",
                "iolink": "status",
            }.get(channel.kind, "")
            channels.append(
                {
                    "key": channel.key,
                    "name": channel.name,
                    "direction": channel.direction,
                    "kind": channel.kind,
                    "symtype": symtype,
                    "writable": channel.writable,
                    "enabled": channel.writable and phase == "running" and armed and not slave.skip,
                    "value": value,
                }
            )
        return {
            "position": slave.position,
            "name": slave.identity.display_name,
            "type_name": slave.identity.type_name,
            "writes_open": phase == "running" and armed and not slave.skip,
            "write_block_reason": (
                _left_out_message([_slave_label(slave)])
                if slave.skip
                else "" if phase == "running" and armed else _direct_block_reason(phase, armed)
            ),
            "note": note,
            "channels": channels,
            "raw": [{"direction": chunk.direction, "hex": chunk.hex} for chunk in layout.raw],
        }

    def write(self, position: int, key: str, value: object) -> None:
        with self._lock:
            if self._phase != "running" or self._master is None:
                raise DirectError("Start the I/O check before writing outputs.")
            if not self.armed:
                raise DirectError("Outputs are not armed.")
            slave = self._slave(position)
            if slave.skip:
                raise DirectError(_left_out_message([_slave_label(slave)]))
            device = self._master.slaves[position]
            output = bytearray(device.output)
            layout = layout_process(
                slave.identity,
                bytes(device.input),
                bytes(output),
                slave.pdo_map,
            )
            channel = next((item for item in layout.channels if item.key == key), None)
            if channel is None or not channel.writable:
                raise DirectError("This channel cannot be forced.")
            if channel.kind == "bool":
                if not isinstance(value, bool):
                    raise DirectError("Digital outputs take true or false.")
                set_bit(output, channel.index, value)
            elif channel.kind == "int16":
                if isinstance(value, bool) or not isinstance(value, int):
                    raise DirectError("Analog outputs take an integer.")
                set_int16(output, channel.index, value)
            else:
                raise DirectError("This channel cannot be forced.")
            device.output = bytes(output)

    def _cycle(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                master = self._master
                if master is None:
                    return
                try:
                    master.send_processdata()
                    self._last_wkc = int(master.receive_processdata(10_000))
                    expected = int(getattr(master, "expected_wkc", self._last_wkc))
                    self._wkc_note = _cycle_note(self._last_wkc, expected, self._skip_note)
                except Exception as exc:
                    self.error = f"Process-data cycle stopped: {exc}"
                    self._stop.set()
                    return
            if self._stop.wait(0.005):
                return

    def _wait_for_op(self, master: object) -> bool:
        """Wait until the I/O cards are in OP without freezing the process-data cycle.

        state_check holds the interpreter for its whole timeout, so the cycle
        cannot run and the slaves drop back out of OP. read_state is a short
        register read and leaves the cycle free between polls.
        """
        for _ in range(40):
            if self._stop.is_set():
                return False
            with self._lock:
                if self._master is None:
                    return False
                try:
                    master.read_state()
                except Exception:
                    return False
                if self._required_in_op(master):
                    return True
                _nudge_toward_op(master, self._slaves)
            if self._stop.wait(0.05):
                return False
        return False

    def _required_in_op(self, master: object) -> bool:
        pysoem = _load_pysoem()
        op = int(pysoem.OP_STATE)
        error = int(pysoem.STATE_ERROR)
        for index, device in enumerate(master.slaves):
            if index >= len(self._slaves) or self._slaves[index].skip or not _requires_op(self._slaves[index].identity):
                continue
            state = int(device.state)
            if (state & 0x0F) != op or state & error:
                return False
        return True

    def _op_failure(self, master: object) -> str:
        pysoem = _load_pysoem()
        op = int(pysoem.OP_STATE)
        error = int(pysoem.STATE_ERROR)
        missed: list[str] = []
        try:
            master.read_state()
        except Exception:
            return "Not all slaves reached OP. The adapter has been released."
        for index, device in enumerate(master.slaves):
            if index >= len(self._slaves) or self._slaves[index].skip or not _requires_op(self._slaves[index].identity):
                continue
            state = int(device.state)
            if (state & 0x0F) == op and not (state & error):
                continue
            code = int(getattr(device, "al_status", 0))
            try:
                reason = pysoem.al_status_code_to_string(code)
            except Exception:
                reason = f"0x{code:04X}"
            missed.append(f"{self._slaves[index].identity.type_name} ({reason})")
        if not missed:
            return "Not all slaves reached OP. The adapter has been released."
        return "These cards did not reach OP: " + ", ".join(missed) + ". The adapter has been released."

    def _slave(self, position: int) -> _Slave:
        for slave in self._slaves:
            if slave.position == position:
                return slave
        raise DirectError("Unknown slave.")

    def _refresh_states(self) -> None:
        master = self._master
        if master is None:
            return
        try:
            master.read_state()
        except Exception:
            return
        for slave in self._slaves:
            try:
                device = master.slaves[slave.position]
                state = int(getattr(device, "state", 0)) & 0xFF
            except Exception:
                continue
            lost = bool(getattr(device, "is_lost", False))
            status = decode_status(state, 0x02 if lost else 0x00)
            if lost:
                slave.status = status
            else:
                slave.status = SlaveStatus(
                    state=status.state,
                    error=status.error,
                    error_text=status.error_text,
                    link="n/a",
                    link_ok=True,
                    in_op=status.in_op,
                )
        if self._phase == "running":
            _nudge_toward_op(master, self._slaves)

    def _zero_outputs(self) -> None:
        if self._master is not None:
            self._zero_outputs_on(self._master)

    def _zero_outputs_on(self, master: object) -> None:
        for device in master.slaves:
            length = len(device.output)
            if length:
                device.output = bytes(length)


def _load_pysoem() -> object:
    try:
        import pysoem
    except ImportError as exc:
        raise DirectError(
            "Direct scan is not available in this Python. Live ADS does not need it."
        ) from exc
    except OSError as exc:
        raise DirectError(
            "Direct scan could not load Npcap. Install Npcap in WinPcap-compatible mode."
        ) from exc
    return pysoem


def _read_scan(master: object) -> list[_Slave]:
    try:
        master.read_state()
    except Exception:
        pass
    slaves: list[_Slave] = []
    for position, device in enumerate(master.slaves):
        vendor = int(getattr(device, "man", 0))
        product = int(getattr(device, "id", 0))
        revision = int(getattr(device, "rev", 0))
        serial = _serial(device)
        coe_name = _device_name(device)
        identity = decode_identity(vendor, product, revision, serial, coe_name)
        state = int(getattr(device, "state", 2)) & 0xFF
        status = decode_status(state, 0)
        status = SlaveStatus(
            state=status.state,
            error=status.error,
            error_text=status.error_text,
            link="n/a",
            link_ok=True,
            in_op=status.in_op,
        )
        address = int(getattr(device, "configadr", 0) or (position + 1))
        slaves.append(
            _Slave(position=position, address=address, identity=identity, status=status)
        )
    return slaves


def _attach_pdo_maps(master: object, slaves: list[_Slave]) -> None:
    """Read each slave's PDO assignment before the process-data cycle starts."""
    try:
        devices = list(master.slaves)
    except Exception:
        return
    for slave in slaves:
        if slave.position >= len(devices):
            continue
        slave.pdo_map = _read_pdo_map(devices[slave.position])


def _read_pdo_map(device: object) -> list[MappedEntry]:
    """Read the active PDO assignment. An empty list means the map was unavailable."""
    entries: list[MappedEntry] = []
    for direction, assign in (("output", 0x1C12), ("input", 0x1C13)):
        try:
            count = int(device.sdo_read(assign, 0, 1)[0])
        except Exception:
            continue
        bit_offset = 0
        for slot in range(1, min(count, 32) + 1):
            try:
                pdo = int.from_bytes(device.sdo_read(assign, slot, 2)[:2], "little")
                mapped = int(device.sdo_read(pdo, 0, 1)[0])
            except Exception:
                continue
            for item in range(1, min(mapped, 64) + 1):
                try:
                    raw = device.sdo_read(pdo, item, 4)
                except Exception:
                    continue
                mapping = int.from_bytes(raw[:4], "little")
                bit_length = mapping & 0xFF
                subindex = (mapping >> 8) & 0xFF
                index = (mapping >> 16) & 0xFFFF
                if bit_length and index:
                    entries.append(MappedEntry(direction, index, subindex, bit_length, bit_offset))
                bit_offset += bit_length
    return entries


def _serial(device: object) -> int:
    existing = getattr(device, "serial", None)
    if isinstance(existing, int) and existing:
        return existing
    try:
        raw = device.sdo_read(0x1018, 4, 4)
    except Exception:
        return int(existing or 0)
    if isinstance(raw, (bytes, bytearray)) and len(raw) >= 4:
        return int.from_bytes(raw[:4], "little")
    return int(existing or 0)


def _device_name(device: object) -> str:
    current = _text(getattr(device, "name", ""))
    try:
        raw = device.sdo_read(0x1008, 0, 64)
    except Exception:
        return current
    if isinstance(raw, (bytes, bytearray)):
        name = raw.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
        return name or current
    return current


def _row(slave: _Slave, phase: str) -> dict[str, object]:
    status = slave.status
    row_class = attention_class(status, phase == "running")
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


def _direct_block_reason(phase: str, armed: bool) -> str:
    if phase != "running":
        return "Start the I/O check before writing outputs."
    if not armed:
        return "Outputs are not armed."
    return ""


def _text(value: object) -> str:
    if isinstance(value, bytes):
        return value.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
    return str(value or "").strip()


def _close_master(master: object) -> None:
    try:
        master.close()
    except Exception:
        return


def _open_failure(exc: Exception) -> str:
    text = str(exc)
    lowered = text.lower()
    if "npcap" in lowered or "winpcap" in lowered or "permission" in lowered:
        return (
            "Could not open the adapter. Install Npcap in WinPcap-compatible "
            f"mode. ({text})"
        )
    return f"Could not open the adapter. ({text})"


def _settle_safeop(master: object, slaves: list[_Slave]) -> str:
    """Request SAFEOP, then leave any slave that cannot get there out of the check.

    One third-party device stuck in PREOP must not stop the Beckhoff cards
    that did reach SAFEOP. Returns the status note, or raises when nobody
    reached SAFEOP.
    """
    _request_safeop(master)
    _acknowledge_errors(master)
    _request_safeop(master)
    try:
        master.read_state()
    except Exception:
        pass
    pysoem = _load_pysoem()
    safeop = int(pysoem.SAFEOP_STATE)
    op = int(pysoem.OP_STATE)
    error = int(pysoem.STATE_ERROR)
    ready = 0
    skipped: list[str] = []
    for index, device in enumerate(master.slaves):
        state = int(getattr(device, "state", 0))
        ok = _state_is_safeop(state, safeop, op, error)
        if index < len(slaves):
            slaves[index].skip = not ok
        if ok:
            ready += 1
        elif index < len(slaves):
            skipped.append(_slave_label(slaves[index]))
    if ready == 0:
        raise DirectError(_left_out_message(skipped, none_ready=True))
    return _left_out_message(skipped)


def _request_safeop(master: object) -> None:
    master.state = _safeop(master)
    try:
        master.write_state()
        master.state_check(_safeop(master), 300_000)
    except Exception:
        return


def _request_op(master: object, slaves: list[_Slave]) -> None:
    """Ask only the slaves that reached SAFEOP to enter OP."""
    op = _op(master)
    for index, device in enumerate(master.slaves):
        if index < len(slaves) and slaves[index].skip:
            continue
        device.state = op
        try:
            device.write_state()
        except Exception:
            continue


def _state_is_safeop(state: int, safeop: int, op: int, error: int) -> bool:
    level = state & 0x0F
    return level in {safeop, op} and not (state & error)


def _slave_label(slave: _Slave) -> str:
    return slave.identity.display_name or slave.identity.type_name or f"slave {slave.position}"


def _left_out_message(names: list[str], none_ready: bool = False) -> str:
    if not names:
        return ""
    listed = ", ".join(names)
    if none_ready:
        return f"No module reached SAFEOP. {listed} stayed below SAFEOP."
    if len(names) == 1:
        return f"{listed} stayed below SAFEOP and is left out of the I/O check."
    return f"{listed} stayed below SAFEOP and are left out of the I/O check."


def _cycle_note(actual: int, expected: int, skip_note: str) -> str:
    if skip_note:
        return skip_note
    if actual != expected:
        return "Working counter mismatch."
    return ""


def _requires_op(identity: Identity) -> bool:
    """Safety and IO-Link cards can stay below OP. The other cards cannot."""
    kind = classify(identity.family, identity.number, identity.type_name)
    return kind not in {"safety", "iolink", "drive"}


def _acknowledge_errors(master: object) -> None:
    pysoem = _load_pysoem()
    error = int(pysoem.STATE_ERROR)
    try:
        master.read_state()
    except Exception:
        return
    for device in master.slaves:
        state = int(getattr(device, "state", 0))
        if not (state & error):
            continue
        device.state = (state & 0x0F) | int(pysoem.STATE_ACK)
        try:
            device.write_state()
        except Exception:
            continue


def _nudge_toward_op(master: object, slaves: list[_Slave]) -> None:
    """Request the next EtherCAT state. A slave cannot jump straight to OP."""
    pysoem = _load_pysoem()
    error = int(pysoem.STATE_ERROR)
    preop = int(pysoem.PREOP_STATE)
    safeop = int(pysoem.SAFEOP_STATE)
    op = int(pysoem.OP_STATE)
    for index, device in enumerate(master.slaves):
        if index >= len(slaves) or slaves[index].skip or not _requires_op(slaves[index].identity):
            continue
        state = int(getattr(device, "state", 0))
        level = state & 0x0F
        if level == op and not (state & error):
            continue
        if state & error:
            request = level | int(pysoem.STATE_ACK)
        elif level < preop:
            request = preop
        elif level < safeop:
            request = safeop
        else:
            request = op
        device.state = request
        try:
            device.write_state()
        except Exception:
            continue


def _init(master: object) -> int:
    return int(getattr(type(master), "INIT_STATE", None) or _pysoem_state("INIT_STATE", 1))


def _safeop(master: object) -> int:
    return int(getattr(type(master), "SAFEOP_STATE", None) or _pysoem_state("SAFEOP_STATE", 4))


def _op(master: object) -> int:
    return int(getattr(type(master), "OP_STATE", None) or _pysoem_state("OP_STATE", 8))


def _pysoem_state(name: str, fallback: int) -> int:
    try:
        import pysoem
    except Exception:
        return fallback
    return int(getattr(pysoem, name, fallback))
