"""In-memory terminals for the page preview. Nothing here talks to a bus."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from ethercat_check.modules import lookup_name


class SampleError(Exception):
    """The preview cannot apply that change."""


@dataclass
class _Channel:
    key: str
    name: str
    direction: str
    kind: str
    symtype: str
    writable: bool
    value: object


@dataclass
class _Slave:
    position: int
    address: int
    name: str
    type_name: str
    serial: str
    state: str
    link: str
    row_class: str
    note: str
    channels: list[_Channel] = field(default_factory=list)


def _bools(prefix: str, direction: str, values: list[bool], *, writable: bool) -> list[_Channel]:
    return [
        _Channel(
            key=f"{prefix}{index}",
            name=f"Channel {index}",
            direction=direction,
            kind="bool",
            symtype="BOOL",
            writable=writable,
            value=value,
        )
        for index, value in enumerate(values, start=1)
    ]


def _analogs(prefix: str, direction: str, values: list[int], *, writable: bool) -> list[_Channel]:
    return [
        _Channel(
            key=f"{prefix}{index}",
            name=f"Channel {index}",
            direction=direction,
            kind="int16",
            symtype="INT",
            writable=writable,
            value=value,
        )
        for index, value in enumerate(values, start=1)
    ]


def _catalog() -> list[_Slave]:
    return [
        _Slave(1, 1001, "EK1100", "EK1100", "10001", "OP", "ok", "", "Coupler. No process image."),
        _Slave(
            2,
            1002,
            "Term 2 (EL1008)",
            "EL1008",
            "20002",
            "OP",
            "ok",
            "",
            "Digital inputs are read-only. A lit lamp is 1.",
            _bools("di", "input", [True, False, True, True, False, False, True, False], writable=False),
        ),
        _Slave(
            3,
            1003,
            "Term 3 (EL2008)",
            "EL2008",
            "30003",
            "OP",
            "ok",
            "",
            "Click 0 or 1 to force that output in this preview.",
            _bools("do", "output", [False, True, False, False, True, False, False, False], writable=True),
        ),
        _Slave(
            4,
            1004,
            "Term 4 (EL3064)",
            "EL3064",
            "40004",
            "OP",
            "ok",
            "",
            "Analog inputs are raw counts, not engineering units.",
            _analogs("ai", "input", [4120, 0, -820, 16383], writable=False),
        ),
        _Slave(
            5,
            1005,
            "Term 5 (EL4004)",
            "EL4004",
            "50005",
            "OP",
            "ok",
            "",
            "Drag the slider. The count is sent when you release it. The range is -32768 to 32767.",
            _analogs("ao", "output", [0, 8000, 16000, -1000], writable=True),
        ),
        _Slave(
            6,
            1006,
            "Term 6 (EL1904)",
            "EL1904",
            "60006",
            "OP",
            "ok",
            "",
            "TwinSAFE. These inputs can be read. This page does not force TwinSAFE.",
            _bools("safe", "input", [True, False, False, True], writable=False),
        ),
    ]


class SampleView:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = False
        self._slaves: list[_Slave] = []

    def start(self) -> None:
        with self._lock:
            self._slaves = _catalog()
            self._active = True

    def stop(self) -> None:
        with self._lock:
            self._active = False
            self._slaves = []

    def status(self) -> dict[str, object]:
        with self._lock:
            return {
                "preview": self._active,
                "connected": self._active,
                "twincat_state": "Config" if self._active else "",
                "free_run": True if self._active else None,
                "writes_open": self._active,
                "write_block_reason": "",
                "values_note": "",
                "error": "",
                "slave_count": len(self._slaves),
            }

    def rows(self) -> list[dict[str, object]]:
        with self._lock:
            if not self._active:
                return []
            return [
                {
                    "position": slave.position,
                    "address": slave.address,
                    "name": slave.name,
                    "type": slave.type_name,
                    "group": lookup_name(slave.type_name).group,
                    "vendor_id": "0x00000002",
                    "product_code": "",
                    "revision": "",
                    "serial": slave.serial,
                    "state": slave.state,
                    "link": slave.link,
                    "error": "",
                    "marked": False,
                    "row_class": slave.row_class,
                }
                for slave in self._slaves
            ]

    def channels(self, position: int) -> dict[str, object]:
        with self._lock:
            slave = self._require(position)
            return {
                "position": slave.position,
                "name": slave.name,
                "type_name": slave.type_name,
                "writes_open": True,
                "write_block_reason": "",
                "note": slave.note,
                "channels": [
                    {
                        "key": channel.key,
                        "name": channel.name,
                        "direction": channel.direction,
                        "kind": channel.kind,
                        "symtype": channel.symtype,
                        "writable": channel.writable,
                        "enabled": channel.writable,
                        "value": channel.value,
                    }
                    for channel in slave.channels
                ],
                "raw": [],
            }

    def write(self, position: int, key: str, value: object) -> None:
        with self._lock:
            slave = self._require(position)
            channel = next((item for item in slave.channels if item.key == key), None)
            if channel is None or not channel.writable:
                raise SampleError("This channel cannot be forced.")
            if channel.kind == "bool":
                if not isinstance(value, bool):
                    raise SampleError("Digital outputs take true or false.")
                channel.value = value
                return
            if isinstance(value, bool) or not isinstance(value, int):
                raise SampleError("Analog outputs take an integer.")
            channel.value = max(-32768, min(32767, value))

    def _require(self, position: int) -> _Slave:
        if not self._active:
            raise SampleError("The sample preview is not open.")
        for slave in self._slaves:
            if slave.position == position:
                return slave
        raise SampleError("Unknown slave.")
