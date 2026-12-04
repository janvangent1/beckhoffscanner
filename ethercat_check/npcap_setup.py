"""Download and start the official Npcap installer.

Npcap's license does not allow this project to ship the driver. The installer
is downloaded from npcap.com when the user asks, then Windows runs it. The
installer shows Npcap's own license and asks for an administrator when needed.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

DIST_PAGE = "https://npcap.com/dist/"
INSTALLER_ARGUMENTS = "/winpcap_mode=yes"
_INSTALLER = re.compile(r"npcap-(\d+(?:\.\d+)+)\.exe", re.IGNORECASE)


class NpcapSetupError(Exception):
    """The Npcap installer could not be downloaded."""


def packet_driver_ready() -> bool:
    """True when the WinPcap-compatible library is already on this PC."""
    root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    return (root / "System32" / "wpcap.dll").is_file()


def installer_name(page_html: str) -> str:
    """Pick the newest npcap-x.y.exe from the Npcap download page."""
    found: list[tuple[tuple[int, ...], str]] = []
    for match in _INSTALLER.finditer(page_html):
        numbers = tuple(int(part) for part in match.group(1).split("."))
        found.append((numbers, match.group(0)))
    if not found:
        raise NpcapSetupError("Could not find an Npcap installer on npcap.com.")
    found.sort()
    return found[-1][1]


def download_installer() -> Path:
    """Save the current Npcap installer under the temp folder and return its path."""
    page = _read_text(DIST_PAGE)
    name = installer_name(page)
    folder = Path(tempfile.gettempdir()) / "ethercat-check"
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / name
    if destination.is_file() and destination.stat().st_size > 500_000:
        return destination
    payload = _read_bytes(DIST_PAGE + name)
    if len(payload) < 500_000 or not payload.startswith(b"MZ"):
        raise NpcapSetupError("The Npcap download was not a valid installer.")
    destination.write_bytes(payload)
    return destination


def _read_text(url: str) -> str:
    return _read_bytes(url).decode("utf-8", "replace")


def _read_bytes(url: str) -> bytes:
    folder = Path(tempfile.gettempdir()) / "ethercat-check"
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / "download.bin"
    _download_with_windows(url, destination)
    try:
        return destination.read_bytes()
    except OSError as exc:
        raise NpcapSetupError(f"Could not download from npcap.com. {exc}") from exc


def _download_with_windows(url: str, destination: Path) -> None:
    """Use Windows for the download so a company certificate is accepted."""
    script = (
        "$ProgressPreference = 'SilentlyContinue'; "
        "Invoke-WebRequest -Uri $env:NPCAP_URL -UseBasicParsing -OutFile $env:NPCAP_OUT"
    )
    environment = os.environ.copy()
    environment["NPCAP_URL"] = url
    environment["NPCAP_OUT"] = str(destination)
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
            creationflags=0x08000000,
            env=environment,
        )
    except OSError as exc:
        raise NpcapSetupError(f"Could not download from npcap.com. {exc}") from exc
    if completed.returncode != 0 or not destination.is_file():
        detail = (completed.stderr or completed.stdout or "The download failed.").strip()
        raise NpcapSetupError(f"Could not download from npcap.com. {detail}")
