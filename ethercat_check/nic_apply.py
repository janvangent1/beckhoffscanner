"""Change one adapter's IPv4 address, or start the Npcap installer.

The first attempt uses the current account. Windows asks for an administrator
only when that attempt is refused. The password is never read here.
"""

from __future__ import annotations

import sys

from ethercat_check.elevate import command_line, open_program, run_elevated, wait_handle
from ethercat_check.nic_address import (
    NicAddressError,
    dhcp_command,
    needs_elevation,
    run_netsh,
    static_command,
)
from ethercat_check.npcap_setup import (
    INSTALLER_ARGUMENTS,
    NpcapSetupError,
    download_installer,
    packet_driver_ready,
)
from ethercat_check.settings import app_dir


def apply_address(*, name: str, dhcp: bool, ip: str = "", mask: str = "", gateway: str = "") -> str:
    """Set one adapter, elevating only after Windows refuses the first try."""
    try:
        if dhcp:
            return run_netsh(dhcp_command(name))
        return run_netsh(static_command(name, ip, mask or "255.255.255.0", gateway))
    except NicAddressError as exc:
        if not needs_elevation(str(exc)):
            raise
    if getattr(sys, "frozen", False):
        args = ["--set-nic", "--name", name]
    else:
        args = ["-m", "ethercat_check.set_nic_address", "--name", name]
    if dhcp:
        args.append("--dhcp")
    else:
        args.extend(["--ip", ip, "--mask", mask or "255.255.255.0"])
        if gateway.strip():
            args.extend(["--gateway", gateway.strip()])
    status, handle = run_elevated(command_line(args), app_dir())
    if status == "cancelled" or handle is None:
        raise NicAddressError("Administrator approval was cancelled.")
    code = wait_handle(handle)
    message = _read_log()
    if code != 0:
        raise NicAddressError(message or "The address was not changed.")
    return message or "The adapter address was updated."


def install_packet_driver() -> str:
    """Download the official Npcap installer and open it."""
    path = download_installer()
    status, handle = open_program(path, INSTALLER_ARGUMENTS)
    if status == "cancelled" or handle is None:
        raise NpcapSetupError("Administrator approval was cancelled.")
    wait_handle(handle)
    if packet_driver_ready():
        return "The packet driver is installed."
    raise NpcapSetupError(
        "The packet driver is still not installed. "
        "In the installer, leave WinPcap-compatible mode selected."
    )


def _read_log() -> str:
    path = app_dir() / "nic-apply.log"
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
