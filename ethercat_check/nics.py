"""List this PC's network adapters without administrator rights.

Windows connection names come from PowerShell. Npcap device names come from
pysoem and are what the Direct EtherCAT scan has to open. The two are matched
on the adapter GUID.
"""

from __future__ import annotations

import json
import re
import subprocess
import winreg
from dataclasses import dataclass

_NPF_GUID = re.compile(r"NPF_\{([0-9A-Fa-f-]+)\}", re.IGNORECASE)
_NETWORK_CLASS = (
    r"SYSTEM\CurrentControlSet\Control\Network"
    r"\{4D36E972-E325-11CE-BFC1-08002BE10318}"
)
_CREATE_NO_WINDOW = 0x08000000
_SKIP_WORDS = (
    "loopback",
    "wan miniport",
    "vmware",
    "virtualbox",
    "bluetooth",
    "vpn",
    "wsl",
    "wi-fi direct",
    "wifi direct",
)

_POWERSHELL = r"""
$adapters = @(Get-NetAdapter | Select-Object Name, InterfaceDescription, InterfaceGuid, Status)
$addresses = @(Get-NetIPAddress -AddressFamily IPv4 | Select-Object InterfaceAlias, IPAddress)
@{ adapters = $adapters; addresses = $addresses } | ConvertTo-Json -Depth 4 -Compress
"""


@dataclass(frozen=True)
class Nic:
    windows_name: str
    description: str
    guid: str
    npf_name: str
    ipv4: str
    status: str

    @property
    def label(self) -> str:
        title = self.windows_name or self.description or self.npf_name or "Adapter"
        if self.description and self.windows_name and self.description.lower() not in self.windows_name.lower():
            title = f"{self.windows_name} ({self.description})"
        parts = [title]
        if self.ipv4:
            parts.append(self.ipv4)
        if self.status:
            parts.append(self.status)
        if not self.npf_name:
            parts.append("no raw capture")
        return " — ".join(parts)


def list_nics() -> tuple[list[Nic], str]:
    """Return adapters and a warning string. A warning does not discard the list."""
    warning = ""
    try:
        windows = _windows_adapters()
    except OSError as exc:
        windows = []
        warning = f"Could not read Windows adapter names: {exc}"
    npf, npf_warning = _npf_adapters()
    if npf_warning and not warning:
        warning = npf_warning
    return _merge(windows, npf), warning


def parse_windows_report(payload: object) -> list[Nic]:
    """Turn one PowerShell JSON document into adapters, without Npcap names."""
    if not isinstance(payload, dict):
        return []
    addresses: dict[str, list[str]] = {}
    for item in _as_list(payload.get("addresses")):
        if not isinstance(item, dict):
            continue
        alias = str(item.get("InterfaceAlias") or "").strip()
        ip = str(item.get("IPAddress") or "").strip()
        if alias and ip:
            addresses.setdefault(alias, []).append(ip)
    nics: list[Nic] = []
    for item in _as_list(payload.get("adapters")):
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "").strip()
        description = str(item.get("InterfaceDescription") or "").strip()
        guid = str(item.get("InterfaceGuid") or "").strip()
        status = str(item.get("Status") or "").strip()
        if not name and not guid:
            continue
        if _is_noise(name, description):
            continue
        nics.append(
            Nic(
                windows_name=name,
                description=description,
                guid=_normalize_guid(guid),
                npf_name="",
                ipv4=_prefer_ipv4(addresses.get(name, [])),
                status=status,
            )
        )
    return nics


def _windows_adapters() -> list[Nic]:
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _POWERSHELL,
        ],
        capture_output=True,
        timeout=25,
        check=False,
        creationflags=_CREATE_NO_WINDOW,
    )
    if completed.returncode != 0:
        detail = _decode_powershell(completed.stderr or completed.stdout) or "PowerShell failed"
        raise OSError(detail.strip())
    payload = json.loads(_decode_powershell(completed.stdout))
    return parse_windows_report(payload)


def _npf_adapters() -> tuple[list[tuple[str, str]], str]:
    try:
        import pysoem
    except ImportError:
        return [], "Direct EtherCAT scan is not available in this Python. Live ADS does not need it."
    except OSError:
        return [], "Direct EtherCAT scan needs Npcap installed in WinPcap-compatible mode."
    try:
        found = pysoem.find_adapters()
    except Exception as exc:
        return [], f"Npcap did not list any adapters. {exc}"
    adapters: list[tuple[str, str]] = []
    for item in found:
        name = _text(getattr(item, "name", ""))
        description = _text(getattr(item, "desc", "") or getattr(item, "description", ""))
        if name:
            adapters.append((name, description))
    if not adapters:
        return [], "Npcap did not list any adapters. Direct EtherCAT scan needs Npcap."
    return adapters, ""


def _merge(windows: list[Nic], npf: list[tuple[str, str]]) -> list[Nic]:
    by_guid = {_guid_from_npf(path).lower(): (path, description) for path, description in npf}
    used: set[str] = set()
    merged: list[Nic] = []
    for nic in windows:
        path, description = by_guid.get(nic.guid.lower(), ("", ""))
        if nic.guid and nic.guid.lower() in by_guid:
            used.add(nic.guid.lower())
        merged.append(
            Nic(
                windows_name=nic.windows_name,
                description=nic.description or description,
                guid=nic.guid,
                npf_name=path,
                ipv4=nic.ipv4,
                status=nic.status,
            )
        )
    for guid, (path, description) in by_guid.items():
        if guid in used or _is_noise("", description):
            continue
        windows_name = _registry_name(guid)
        merged.append(
            Nic(
                windows_name=windows_name,
                description=description,
                guid=guid,
                npf_name=path,
                ipv4="",
                status="",
            )
        )
    merged.sort(key=_rank)
    return merged


def _registry_name(guid: str) -> str:
    token = _normalize_guid(guid)
    if not token:
        return ""
    path = _NETWORK_CLASS + "\\" + token + r"\Connection"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            name, _kind = winreg.QueryValueEx(key, "Name")
    except OSError:
        return ""
    return str(name).strip()


def _guid_from_npf(path: str) -> str:
    match = _NPF_GUID.search(path)
    if match is None:
        return ""
    return "{" + match.group(1).upper() + "}"


def _normalize_guid(value: str) -> str:
    text = value.strip().strip("{}").upper()
    if not text:
        return ""
    return "{" + text + "}"


def _prefer_ipv4(addresses: list[str]) -> str:
    usable = [ip for ip in addresses if not ip.startswith("127.") and not ip.startswith("169.254.")]
    if usable:
        return usable[0]
    return addresses[0] if addresses else ""


def _is_noise(name: str, description: str) -> bool:
    text = f"{name} {description}".lower()
    return any(word in text for word in _SKIP_WORDS)


def _rank(nic: Nic) -> tuple[int, str]:
    text = f"{nic.windows_name} {nic.description}".lower()
    penalty = 0
    if not nic.npf_name:
        penalty += 4
    if any(word in text for word in ("virtual", "hyper-v", "miniport", "tap-windows", "tunnel")):
        penalty += 4
    if any(word in text for word in ("wi-fi", "wifi", "wireless")):
        penalty += 2
    if nic.status.lower() not in {"up", "connected"}:
        penalty += 1
    return penalty, (nic.windows_name or nic.description).lower()


def _as_list(value: object) -> list[object]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    return []


def _decode_powershell(raw: bytes) -> str:
    """Windows PowerShell writes UTF-16 to a pipe. PowerShell 7 writes UTF-8."""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if b"\x00" in raw[:200]:
        return raw.decode("utf-16-le", errors="replace")
    return raw.decode("utf-8", errors="replace")


def _text(value: object) -> str:
    if isinstance(value, bytes):
        return value.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
    return str(value or "").strip()
