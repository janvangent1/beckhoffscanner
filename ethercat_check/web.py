"""Localhost page for the EtherCAT scan and I/O check."""

from __future__ import annotations

import asyncio
import io
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from ethercat_check.ads_bus import AdsBus, AdsError
from ethercat_check.direct_bus import DirectBus, DirectError
from ethercat_check.module_media import module_sheet
from ethercat_check.nic_address import NicAddressError
from ethercat_check.nic_apply import apply_address, install_packet_driver
from ethercat_check.nics import list_nics
from ethercat_check.npcap_setup import NpcapSetupError, packet_driver_ready
from ethercat_check.sample_view import SampleError, SampleView
from ethercat_check.settings import Settings, load_settings, save_settings

_STATIC = Path(__file__).resolve().parent / "static"
_COLUMNS = [
    "position",
    "address",
    "name",
    "type",
    "group",
    "vendor_id",
    "product_code",
    "revision",
    "serial",
    "state",
    "link",
    "error",
]

ads_bus = AdsBus()
direct_bus = DirectBus()
sample_view = SampleView()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    yield
    await asyncio.to_thread(_release)


def _release() -> None:
    direct_bus.stop()
    ads_bus.disconnect()


app = FastAPI(title="EtherCAT check", lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=_STATIC), name="static")


@app.middleware("http")
async def _localhost_only(request: Request, call_next):
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1"}:
        return JSONResponse({"error": "This page is only available on this PC."}, status_code=403)
    return await call_next(request)


@app.exception_handler(AdsError)
async def _ads_error(_request: Request, exc: AdsError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(DirectError)
async def _direct_error(_request: Request, exc: DirectError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(SampleError)
async def _sample_error(_request: Request, exc: SampleError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(NicAddressError)
async def _nic_error(_request: Request, exc: NicAddressError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(NpcapSetupError)
async def _npcap_error(_request: Request, exc: NpcapSetupError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(_STATIC / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/favicon.ico")
def favicon() -> FileResponse:
    return FileResponse(_STATIC / "favicon.ico", media_type="image/x-icon")


@app.get("/api/modules/{order}/pinout")
async def module_pinout(order: str) -> dict[str, object]:
    return await asyncio.to_thread(module_sheet, order)


@app.get("/api/settings")
async def get_settings() -> dict[str, object]:
    settings = await asyncio.to_thread(load_settings)
    return _settings_payload(settings)


@app.post("/api/settings/adapter")
async def save_adapter(body: dict) -> dict[str, str]:
    current = await asyncio.to_thread(load_settings)
    current.adapter = _text(body.get("adapter"))
    await asyncio.to_thread(save_settings, current)
    return {"adapter": current.adapter}


@app.get("/api/status")
async def get_status() -> dict[str, object]:
    ads_status, direct_status = await asyncio.gather(
        asyncio.to_thread(ads_bus.status),
        asyncio.to_thread(direct_bus.status),
    )
    return {"ads": ads_status, "direct": direct_status}


@app.post("/api/ads/connect")
async def ads_connect(body: dict) -> dict[str, object]:
    ip = _text(body.get("ip"))
    route_net_id = _text(body.get("route_net_id"))
    master_net_id = _text(body.get("master_net_id"))
    io_port = _optional_port(body.get("io_port"))
    await asyncio.to_thread(ads_bus.connect, ip, route_net_id, master_net_id, io_port)
    await asyncio.to_thread(
        save_settings,
        Settings(
            ip=ip,
            route_net_id=route_net_id,
            master_net_id=master_net_id,
            io_port=io_port,
            adapter=_text((await asyncio.to_thread(load_settings)).adapter),
        ),
    )
    return await asyncio.to_thread(ads_bus.status)


@app.post("/api/ads/disconnect")
async def ads_disconnect() -> dict[str, object]:
    await asyncio.to_thread(ads_bus.disconnect)
    return await asyncio.to_thread(ads_bus.status)


@app.get("/api/ads/slaves")
async def ads_slaves() -> dict[str, object]:
    rows = await asyncio.to_thread(ads_bus.rows)
    return {"slaves": rows}


@app.get("/api/ads/slaves/{position}")
async def ads_channels(position: int) -> dict[str, object]:
    return await asyncio.to_thread(ads_bus.channels, position)


@app.post("/api/ads/write/{position}")
async def ads_write(position: int, body: dict) -> dict[str, object]:
    await asyncio.to_thread(ads_bus.write, position, _channel_key(body), body.get("value"))
    return {"ok": True}


@app.get("/api/nics")
async def nics() -> dict[str, object]:
    found, warning = await asyncio.to_thread(list_nics)
    return {
        "warning": warning,
        "packet_driver": await asyncio.to_thread(packet_driver_ready),
        "adapters": [
            {
                "label": nic.label,
                "windows_name": nic.windows_name,
                "description": nic.description,
                "npf_name": nic.npf_name,
                "ipv4": nic.ipv4,
            }
            for nic in found
        ],
    }


@app.post("/api/nics/address")
async def nic_address(body: dict) -> dict[str, str]:
    message = await asyncio.to_thread(
        apply_address,
        name=_text(body.get("name")),
        dhcp=body.get("dhcp") is True,
        ip=_text(body.get("ip")),
        mask=_text(body.get("mask")),
        gateway=_text(body.get("gateway")),
    )
    return {"message": message}


@app.post("/api/nics/driver")
async def nic_driver() -> dict[str, str]:
    message = await asyncio.to_thread(install_packet_driver)
    return {"message": message}


@app.get("/api/direct/adapters")
async def direct_adapters() -> dict[str, object]:
    adapters = await asyncio.to_thread(direct_bus.adapters)
    return {"adapters": adapters}


@app.post("/api/direct/scan")
async def direct_scan(body: dict) -> dict[str, object]:
    adapter = _text(body.get("adapter"))
    await asyncio.to_thread(direct_bus.scan, adapter)
    current = await asyncio.to_thread(load_settings)
    current.adapter = adapter
    await asyncio.to_thread(save_settings, current)
    return await asyncio.to_thread(direct_bus.status)


@app.post("/api/direct/start")
async def direct_start() -> dict[str, object]:
    await asyncio.to_thread(direct_bus.start)
    return await asyncio.to_thread(direct_bus.status)


@app.post("/api/direct/arm")
async def direct_arm(body: dict) -> dict[str, object]:
    await asyncio.to_thread(direct_bus.set_armed, body.get("armed") is True)
    return await asyncio.to_thread(direct_bus.status)


@app.post("/api/direct/stop")
async def direct_stop() -> dict[str, object]:
    await asyncio.to_thread(direct_bus.stop)
    return await asyncio.to_thread(direct_bus.status)


@app.post("/api/preview/start")
async def preview_start() -> dict[str, object]:
    await asyncio.to_thread(sample_view.start)
    return await asyncio.to_thread(sample_view.status)


@app.post("/api/preview/stop")
async def preview_stop() -> dict[str, object]:
    await asyncio.to_thread(sample_view.stop)
    return await asyncio.to_thread(sample_view.status)


@app.get("/api/preview/status")
async def preview_status() -> dict[str, object]:
    return await asyncio.to_thread(sample_view.status)


@app.get("/api/preview/slaves")
async def preview_slaves() -> dict[str, object]:
    return {"slaves": await asyncio.to_thread(sample_view.rows)}


@app.get("/api/preview/slaves/{position}")
async def preview_channels(position: int) -> dict[str, object]:
    return await asyncio.to_thread(sample_view.channels, position)


@app.post("/api/preview/write/{position}")
async def preview_write(position: int, body: dict) -> dict[str, bool]:
    await asyncio.to_thread(sample_view.write, position, _channel_key(body), body.get("value"))
    return {"ok": True}


@app.post("/api/shutdown")
async def shutdown() -> dict[str, bool]:
    """Stop fieldbus access, then exit. The launcher calls this on localhost."""

    def _exit_after_release() -> None:
        _release()
        time.sleep(0.2)
        os._exit(0)

    threading.Thread(target=_exit_after_release, name="ethercat-shutdown", daemon=True).start()
    return {"ok": True}


@app.get("/api/direct/slaves")
async def direct_slaves() -> dict[str, object]:
    rows = await asyncio.to_thread(direct_bus.rows)
    return {"slaves": rows}


@app.get("/api/direct/slaves/{position}")
async def direct_channels(position: int) -> dict[str, object]:
    return await asyncio.to_thread(direct_bus.channels, position)


@app.post("/api/direct/write/{position}")
async def direct_write(position: int, body: dict) -> dict[str, object]:
    await asyncio.to_thread(direct_bus.write, position, _channel_key(body), body.get("value"))
    return {"ok": True}


@app.get("/api/export.xlsx")
async def export_xlsx(mode: str = "ads") -> StreamingResponse:
    frame = await asyncio.to_thread(_frame, mode)
    buffer = io.BytesIO()
    frame.to_excel(buffer, index=False, engine="openpyxl")
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=ethercat-scan.xlsx"},
    )


@app.get("/api/export.csv")
async def export_csv(mode: str = "ads") -> StreamingResponse:
    frame = await asyncio.to_thread(_frame, mode)
    buffer = io.BytesIO()
    frame.to_csv(buffer, index=False)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=ethercat-scan.csv"},
    )


def _frame(mode: str) -> pd.DataFrame:
    if mode == "ads":
        rows = ads_bus.rows()
    elif mode == "direct":
        rows = direct_bus.rows()
    else:
        raise AdsError("Choose the Live or Direct table to export.")
    slim = [{column: row.get(column, "") for column in _COLUMNS} for row in rows]
    return pd.DataFrame(slim, columns=_COLUMNS)


def _settings_payload(settings: Settings) -> dict[str, object]:
    return {
        "ip": settings.ip,
        "route_net_id": settings.route_net_id,
        "master_net_id": settings.master_net_id,
        "io_port": settings.io_port,
        "adapter": settings.adapter,
    }


def _text(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    return ""


def _optional_port(value: object) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise AdsError("The I/O ADS port must be a whole number.")
    if not 1 <= value <= 65535:
        raise AdsError("The I/O ADS port must be between 1 and 65535.")
    return value


def _channel_key(body: dict) -> str:
    key = body.get("key")
    if not isinstance(key, str) or not key.strip():
        raise AdsError("Missing channel.")
    return key
