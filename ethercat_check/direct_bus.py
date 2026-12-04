"""Temporary EtherCAT master for a cabinet check.

The CX must be unplugged. This PC owns the adapter from Scan until Stop.
Outputs stay zero until Arm outputs is on, and Stop forces them back to zero
before the adapter is released.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from ethercat_check.decode import (
    Identity,
    SlaveStatus,
    decode_identity,
    decode_status,
    get_bit,
    get_int16,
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
        with self._lock:
            self._master = master
            self._slaves = slaves
            self._phase = "scanned"
            self.armed = False
            self.adapter = adapter
            self.error = ""
            self._wkc_note = ""

    def start(self) -> None:
        with self._lock:
            if self._phase != "scanned" or self._master is None:
                raise DirectError("Scan the adapter first.")
            master = self._master
            try:
                master.config_map()
            except Exception as exc:
                raise DirectError(f"Could not map process data: {exc}") from exc
            self._zero_outputs()
            try:
                reached = master.state_check(_safeop(master), 50_000)
            except Exception as exc:
                raise DirectError(f"SAFEOP check failed: {exc}") from exc
            if int(reached) not in {_safeop(master), _op(master)}:
                raise DirectError("Not all slaves reached SAFEOP.")

        self._stop.clear()
        self._thread = threading.Thread(target=self._cycle, name="ethercat-cycle", daemon=True)
        self._thread.start()
        try:
            with self._lock:
                master = self._master
                if master is None:
                    raise DirectError("The adapter was closed.")
                master.state = _op(master)
                master.write_state()
            if not self._wait_for_op(master):
                self.stop()
                raise DirectError("Not all slaves reached OP. The adapter has been released.")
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
            return [_row(slave) for slave in self._slaves]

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
        layout = layout_process(slave.identity, inputs, outputs)
        note = ""
        if phase != "running":
            note = "Start the I/O check to read and write process data."
        channels: list[dict[str, object]] = []
        for channel in layout.channels:
            image = inputs if channel.direction == "input" else outputs
            if channel.kind == "bool":
                value: object = get_bit(image, channel.index) if image else False
            else:
                value = get_int16(image, channel.index)
            channels.append(
                {
                    "key": channel.key,
                    "name": channel.name,
                    "direction": channel.direction,
                    "kind": channel.kind,
                    "symtype": "BOOL" if channel.kind == "bool" else "INT",
                    "writable": channel.writable,
                    "enabled": channel.writable and phase == "running" and armed,
                    "value": value,
                }
            )
        return {
            "position": slave.position,
            "name": slave.identity.display_name,
            "type_name": slave.identity.type_name,
            "writes_open": phase == "running" and armed,
            "write_block_reason": "" if phase == "running" and armed else _direct_block_reason(phase, armed),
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
            device = self._master.slaves[position]
            output = bytearray(device.output)
            layout = layout_process(slave.identity, bytes(device.input), bytes(output))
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
                    self._wkc_note = "" if self._last_wkc == expected else "Working counter mismatch."
                except Exception as exc:
                    self.error = f"Process-data cycle stopped: {exc}"
                    self._stop.set()
                    return
            if self._stop.wait(0.005):
                return

    def _wait_for_op(self, master: object) -> bool:
        op_state = _op(master)
        for _ in range(40):
            if self._stop.is_set():
                return False
            try:
                current = int(master.state_check(op_state, 50_000))
            except Exception:
                return False
            if current == op_state:
                return True
        return False

    def _slave(self, position: int) -> _Slave:
        for slave in self._slaves:
            if slave.position == position:
                return slave
        raise DirectError("Unknown slave.")

    def _refresh_states(self) -> None:
        master = self._master
        if master is None:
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


def _row(slave: _Slave) -> dict[str, object]:
    status = slave.status
    if not status.link_ok or status.error:
        row_class = "bad"
    elif not status.in_op:
        row_class = "warn"
    else:
        row_class = ""
    identity = slave.identity
    return {
        "position": slave.position,
        "address": slave.address,
        "name": identity.display_name,
        "type": identity.type_name,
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
