"""FastAPI application: REST + WebSocket API and static UI."""

from __future__ import annotations

import asyncio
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
from .protocol import ProtocolError
from .simulator import SimulatorRouter

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"


class Backend:
    """Holds the active router backend (hardware client or simulator)."""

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


class RouteRequest(BaseModel):
    output: int = Field(ge=0)
    input: int | None = Field(ge=0, default=None)


class LabelRequest(BaseModel):
    label: str = Field(min_length=1, max_length=64)


class LockRequest(BaseModel):
    lock: str = Field(pattern="^(O|U|F)$")


def create_app(backend) -> FastAPI:
    """Build the FastAPI app around a router backend."""
    hub = Backend(backend)
    backend.subscribe(hub.broadcast)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if isinstance(backend, VideohubClient):
            # Reconnect loop: keep trying until the hardware shows up.
            async def _reconnect():
                while True:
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
            await backend.route(req.output, req.input)
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except VideohubConnectionError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return hub.snapshot()

    @app.post("/api/labels/input/{index}")
    async def post_input_label(index: int, req: LabelRequest) -> dict:
        try:
            await backend.set_input_label(index, req.label)
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return hub.snapshot()

    @app.post("/api/labels/output/{index}")
    async def post_output_label(index: int, req: LabelRequest) -> dict:
        try:
            await backend.set_output_label(index, req.label)
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return hub.snapshot()

    @app.post("/api/locks/{index}")
    async def post_lock(index: int, req: LockRequest) -> dict:
        try:
            await backend.lock(index, req.lock)
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return hub.snapshot()

    @app.get("/api/config/export")
    async def export_config() -> Response:
        """Download the full router configuration (labels + routes) as JSON."""
        from datetime import datetime, timezone

        payload = json.dumps(build_export(backend.state), indent=2)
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
            changed = await backend.apply_config(config)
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
