"""FastAPI application: REST + WebSocket API and static UI."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile, File, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .client import VideohubClient, VideohubConnectionError
from .config import build_export
from .devices import DeviceStore
from .protocol import ProtocolError
from .scan import local_network, scan_subnet
from .simulator import SimulatorRouter

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"


class Backend:
    """Holds the active router backend and pushes state to WebSocket clients."""

    def __init__(self, backend):
        self.backend = backend
        self.clients: set[WebSocket] = set()

    def snapshot(self) -> dict:
        return self.backend.state.snapshot()

    async def broadcast(self) -> None:
        """Push the current snapshot to every connected WebSocket client."""
        if not self.clients:
            return
        payload = json.dumps(self.snapshot())
        stale = set()
        for ws in list(self.clients):
            try:
                await ws.send_text(payload)
            except Exception:
                stale.add(ws)
        self.clients -= stale

    async def switch(self, new_backend) -> None:
        """Replace the active backend (e.g. after connecting to new hardware)."""
        old = self.backend
        self.backend = new_backend
        new_backend.subscribe(self.broadcast)
        try:
            await old.close()
        except Exception:
            pass
        await self.broadcast()


class RouteRequest(BaseModel):
    output: int = Field(ge=0)
    input: int | None = Field(ge=0, default=None)


class LabelRequest(BaseModel):
    label: str = Field(min_length=1, max_length=64)


class LockRequest(BaseModel):
    lock: str = Field(pattern="^(O|U|F)$")


class ConnectRequest(BaseModel):
    ip: str = Field(min_length=3, max_length=64)
    port: int = Field(default=9990, ge=1, le=65535)
    name: str = Field(default="", max_length=64)


class ScanRequest(BaseModel):
    subnet: str | None = None
    port: int = Field(default=9990, ge=1, le=65535)


def create_app(backend, store: DeviceStore | None = None) -> FastAPI:
    """Build the FastAPI app around a router backend."""
    hub = Backend(backend)
    backend.subscribe(hub.broadcast)
    store = store if store is not None else DeviceStore()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if isinstance(backend, VideohubClient):
            # Reconnect loop: keep trying until the hardware shows up.
            async def _reconnect():
                while hub.backend is backend:
                    try:
                        await backend.connect()
                        log.info("connected to Videohub at %s", backend.state.host)
                        return
                    except VideohubConnectionError as exc:
                        log.warning("%s — retrying in 5s", exc)
                        await asyncio.sleep(5)

            task = asyncio.create_task(_reconnect())
            yield
            task.cancel()
        else:
            yield

    app = FastAPI(title="videohub-router", lifespan=lifespan)

    @app.get("/api/state")
    async def get_state() -> dict:
        return hub.snapshot()

    @app.post("/api/route")
    async def post_route(req: RouteRequest) -> dict:
        try:
            await hub.backend.route(req.output, req.input)
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except VideohubConnectionError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return hub.snapshot()

    @app.post("/api/labels/input/{index}")
    async def post_input_label(index: int, req: LabelRequest) -> dict:
        try:
            await hub.backend.set_input_label(index, req.label)
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return hub.snapshot()

    @app.post("/api/labels/output/{index}")
    async def post_output_label(index: int, req: LabelRequest) -> dict:
        try:
            await hub.backend.set_output_label(index, req.label)
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return hub.snapshot()

    @app.post("/api/locks/{index}")
    async def post_lock(index: int, req: LockRequest) -> dict:
        try:
            await hub.backend.lock(index, req.lock)
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return hub.snapshot()

    # -- device memory (config.json) ----------------------------------------

    @app.get("/api/devices")
    async def get_devices() -> dict:
        """List remembered devices plus the currently active one."""
        current = None
        active = hub.backend
        if isinstance(active, VideohubClient):
            current = {
                "ip": active.state.host,
                "port": active.port,
                "connected": active.state.connected,
            }
        return {"devices": store.list(), "current": current}

    @app.post("/api/connect")
    async def connect_device(req: ConnectRequest) -> dict:
        """Connect to a Videohub by IP address and make it the active backend."""
        try:
            ipaddress.ip_address(req.ip)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail=f"invalid IP address: {req.ip}"
            ) from exc
        client = VideohubClient(req.ip, req.port)
        try:
            await asyncio.wait_for(client.connect(), timeout=8)
        except (VideohubConnectionError, asyncio.TimeoutError, OSError) as exc:
            try:
                await client.close()
            except Exception:
                pass
            raise HTTPException(
                status_code=502,
                detail=f"cannot connect to {req.ip}:{req.port}: {exc}",
            ) from exc
        # Give the router a moment to send its initial dump.
        for _ in range(40):
            if client.state.model or client.state.protocol_version:
                break
            await asyncio.sleep(0.05)
        name = req.name.strip() or client.state.model or req.ip
        store.remember(req.ip, name, req.port)
        await hub.switch(client)
        return {"state": hub.snapshot(), "devices": store.list()}

    @app.delete("/api/devices/{ip}")
    async def forget_device(ip: str) -> dict:
        """Remove a device from the remembered list."""
        if not store.forget(ip):
            raise HTTPException(status_code=404, detail=f"{ip} is not remembered")
        return {"removed": ip, "devices": store.list()}

    # -- subnet scan ---------------------------------------------------------

    @app.post("/api/scan")
    async def scan_devices(req: ScanRequest | None = None) -> dict:
        """Probe every host on a subnet for a Videohub on the protocol port.

        With no subnet given, the interface carrying the default route is
        used — i.e. the local network this machine is attached to.
        """
        req = req or ScanRequest()
        if req.subnet:
            try:
                network = ipaddress.ip_network(req.subnet, strict=False)
            except ValueError as exc:
                raise HTTPException(
                    status_code=400, detail=f"invalid subnet: {req.subnet}"
                ) from exc
        else:
            network = local_network()
            if network is None:
                raise HTTPException(
                    status_code=503,
                    detail="could not determine the local subnet; pass one explicitly",
                )
        try:
            found = await scan_subnet(network, req.port)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"subnet": str(network), "port": req.port, "found": found}

    @app.get("/api/config/export")
    async def export_config() -> Response:
        """Download the full router configuration (labels + routes) as JSON."""
        from datetime import datetime, timezone

        payload = json.dumps(build_export(hub.backend.state), indent=2)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        return Response(
            content=payload,
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="videohub-config-{stamp}.json"'
            },
        )

    @app.post("/api/config/import")
    async def import_config(file: UploadFile = File(...)) -> dict:
        """Import a configuration JSON file (labels + routes)."""
        try:
            config = json.loads((await file.read()).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"invalid JSON file: {exc}") from exc
        try:
            changed = await hub.backend.apply_config(config)
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except VideohubConnectionError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {
            "imported": changed,
            "state": hub.snapshot(),
        }

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        hub.clients.add(ws)
        try:
            await ws.send_text(json.dumps(hub.snapshot()))
            while True:
                # Client messages are ignored; the socket is push-only.
                await ws.receive_text()
        except WebSocketDisconnect:
            hub.clients.discard(ws)
        except Exception:
            hub.clients.discard(ws)

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app