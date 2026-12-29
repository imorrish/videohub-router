# videohub-router

Web-based router control for **Blackmagic Design Videohub** routers, speaking the
[Blackmagic Videohub Ethernet Protocol](https://documents.blackmagicdesign.com/DeveloperManuals/VideohubEthernetProtocol.pdf)
(v2.3 — text blocks over TCP port 9990).

## Features

- **Live routing matrix** — inputs across the top, outputs down the side; click a cell to
  route that input to that output. Changes stream back over a WebSocket, so routes made on
  the hardware or by another client appear instantly.
- **Editable labels** — click any input or output port label to rename it; labels are written
  back to the router with `INPUT LABELS` / `OUTPUT LABELS` blocks.
- **Config import/export** — the Export/Import menu at the top saves or restores the full
  router configuration (all port labels + every route) as a JSON file.
- **Hardware or simulator** — connect to a real Videohub server with `--host`, or run the
  built-in in-memory simulator for development and demos.
- **Lock awareness** — outputs locked by other clients are shown and protected.
- **Protocol-faithful** — blocks are parsed per spec (unknown blocks/lines ignored), commands
  are confirmed with `ACK`/`NAK`, and the UI state always comes from status blocks, never
  from what was sent.

## Quick start

```bash
uv sync

# Simulator (16x16 default), UI at http://localhost:8383
uv run videohub-router

# Real hardware at 192.168.1.50
uv run videohub-router --host 192.168.1.50
```

## CLI

| Flag | Default | Description |
|------|---------|-------------|
| `--host` | — | Videohub server IP/hostname (omit = simulator) |
| `--port` | `9990` | Protocol port |
| `--size` | `16` | Simulator matrix size |
| `--web-host` | `0.0.0.0` | Web UI bind address |
| `--web-port` | `8383` | Web UI port |
| `--verbose` | off | Debug logging |

## HTTP / WebSocket API

- `GET /api/state` — full snapshot (device, labels, routes, locks)
- `POST /api/route` — `{"output": 3, "input": 7}` (0-based protocol indices)
- `POST /api/labels/input/{index}` — `{"label": "VTR 1"}`
- `POST /api/labels/output/{index}` — `{"label": "PGM"}`
- `POST /api/locks/{index}` — `{"lock": "O" | "U" | "F"}`
- `GET /api/config/export` — download the router configuration as a JSON file
- `POST /api/config/import` — multipart upload of a config JSON file
- `WS /ws` — pushes a fresh snapshot on every state change

All endpoints return the updated snapshot. Indices are 0-based (protocol port 0 =
chassis port 1), per the specification.

## Configuration file format

```json
{
  "videohub-router-config": 1,
  "exported_at": "2026-12-29T04:13:53+00:00",
  "device": {"model": "Simulated Videohub", "inputs": 16, "outputs": 16},
  "input_labels": ["VTR 1", "..."],
  "output_labels": ["PGM A", "..."],
  "routes": [null, 3, null, "..."]
}
```

`routes[n]` is the input index routed to output `n` (`null` = not routed). Import
validates the file against the router's current size and writes only what differs;
because the Ethernet protocol has no "disconnect" command, `null` routes are skipped
when importing to hardware.

## Architecture

```
src/videohub_router/
├── protocol.py    # Videohub Ethernet Protocol block parser/encoder
├── state.py       # Shared RouterState model + JSON snapshot
├── config.py      # JSON config export/import (labels + routes)
├── client.py       # Async TCP client for real hardware (ACK/NAK handling)
├── simulator.py    # In-memory simulated router (same interface)
├── app.py          # FastAPI: REST + WebSocket + static UI
├── __main__.py      # CLI entry point
└── static/
    └── index.html  # Matrix UI (vanilla JS, no build step)
```

## Notes

- The protocol does not define "disconnect" for a routed output; the simulator supports it,
  the hardware client raises a clear error instead.
- Telemetry-free: this project talks only to your router over the LAN.

## License

MIT
