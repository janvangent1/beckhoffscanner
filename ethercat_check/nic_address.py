"""Build a netsh command that changes one adapter's IPv4 address.

The command list is passed to netsh without a shell, and the adapter name is
checked before that so a name cannot add extra commands.
"""

from __future__ import annotations

import ctypes
import re
import subprocess
from ctypes import wintypes

_IPV4 = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")
_NAME_REJECTED = re.compile(r"[\r\n\x00\"&|<>^]")
_CREATE_NO_WINDOW = 0x08000000


class NicAddressError(Exception):
    """The requested address or adapter name cannot be applied."""


def check_interface_name(name: str) -> str:
    text = name.strip()
    if not text or len(text) > 128 or _NAME_REJECTED.search(text):
        raise NicAddressError("That adapter name cannot be changed from here.")
    return text


def check_ipv4(value: str, label: str) -> str:
    text = value.strip()
    match = _IPV4.match(text)
    if match is None:
        raise NicAddressError(f"Enter {label} as four numbers.")
    parts = [int(part) for part in match.groups()]
    if any(part > 255 for part in parts):
        raise NicAddressError(f"Enter {label} as four numbers, each 0 to 255.")
    return ".".join(str(part) for part in parts)


def static_command(name: str, ip: str, mask: str, gateway: str = "") -> list[str]:
    checked_name = check_interface_name(name)
    checked_ip = check_ipv4(ip, "the IP address")
    checked_mask = check_ipv4(mask, "the subnet mask")
    command = [
        "netsh",
        "interface",
        "ipv4",
        "set",
        "address",
        f"name={checked_name}",
        "source=static",
        f"address={checked_ip}",
        f"mask={checked_mask}",
    ]
    if gateway.strip():
        command.append(f"gateway={check_ipv4(gateway, 'the gateway')}")
    else:
        command.append("gateway=none")
    return command


def dhcp_command(name: str) -> list[str]:
    checked_name = check_interface_name(name)
    return [
        "netsh",
        "interface",
        "ipv4",
        "set",
        "address",
        f"name={checked_name}",
        "source=dhcp",
    ]


def needs_elevation(output: str, returncode: int = 1) -> bool:
    """True when netsh refused because the account cannot change the adapter."""
    if returncode in {5, 740}:
        return True
    text = output.casefold()
    return any(marker.casefold() in text for marker in _elevation_markers() if marker.strip())


def _elevation_markers() -> list[str]:
    markers = [
        "requires elevation",
        "run as administrator",
        "access is denied",
        "vereist verhoging",
        "als administrator uitvoeren",
        "toegang geweigerd",
        "erfordert erhöhte",
        "nécessite une élévation",
    ]
    for code in (5, 740):
        message = _format_win32(code)
        if message:
            markers.append(message)
    return markers


def _format_win32(code: int) -> str:
    flags = 0x00001000 | 0x00000200
    buffer = ctypes.create_unicode_buffer(400)
    kernel = ctypes.windll.kernel32
    kernel.FormatMessageW.argtypes = [
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.LPVOID,
    ]
    kernel.FormatMessageW.restype = wintypes.DWORD
    count = kernel.FormatMessageW(flags, None, code, 0, buffer, len(buffer), None)
    if not count:
        return ""
    return buffer.value.strip()


def run_netsh(command: list[str]) -> str:
    """Run one netsh command and return its output. Raises when netsh fails."""
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        creationflags=_CREATE_NO_WINDOW,
    )
    output = "\n".join(part.strip() for part in (completed.stdout, completed.stderr) if part and part.strip())
    if completed.returncode != 0:
        raise NicAddressError(output or f"netsh exited with code {completed.returncode}.")
    return output or "The adapter address was updated."
