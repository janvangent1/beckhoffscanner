"""JSON settings beside the app. A bad file keeps the defaults."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


def app_dir() -> Path:
    """Folder of the .exe when frozen, otherwise the tool folder."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def settings_path() -> Path:
    return app_dir() / "settings.json"


PAGE_HOST = "127.0.0.1"
PAGE_PORT = 8765


def page_url() -> str:
    return f"http://{PAGE_HOST}:{PAGE_PORT}/"


@dataclass
class Settings:
    ip: str = ""
    route_net_id: str = ""
    master_net_id: str = ""
    io_port: int | None = None
    adapter: str = ""


def load_settings() -> Settings:
    path = settings_path()
    if not path.is_file():
        return Settings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return Settings()
    if not isinstance(raw, dict):
        return Settings()
    return Settings(
        ip=_text(raw.get("ip")),
        route_net_id=_text(raw.get("route_net_id")),
        master_net_id=_text(raw.get("master_net_id")),
        io_port=_port(raw.get("io_port")),
        adapter=_text(raw.get("adapter")),
    )


def save_settings(settings: Settings) -> None:
    path = settings_path()
    payload = asdict(settings)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _text(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    return ""


def _port(value: object) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and 1 <= value <= 65535:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
        if 1 <= number <= 65535:
            return number
    return None
