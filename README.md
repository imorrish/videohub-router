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
- **Device memory + connect menu** — a `config.json` file remembers every router you have
  connected to (IP address, friendly name, port, last-connected time). The **Connect** menu
  item opens a dialog with the remembered devices, a manual IP field, and a **Scann** button
  that probes every host on the local subnet (the network carrying the default route) for a
  Videohub answering on TCP 9990. Connecting from the dialog hot-swaps the backend — no
  restart needed.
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
| `--config` | `~/.videohub-router/config.json` | Device-memory file (remembered routers) |
| `--verbose` | off | Debug logging |

## HTTP / WebSocket API

- `GET /api/state` — full snapshot (device, labels, routes, locks)
- `POST /api/route` — `{"output": 3, "input": 7}` (0-based protocol indices)
- `POST /api/labels/input/{index}` — `{"label": "VTR 1"}`
- `POST /api/labels/output/{index}` — `{"label": "PGM"}`
- `POST /api/locks/{index}` — `{"lock": "O" | "U" | "F"}`
- `GET /api/config/export` — download the router configuration as a JSON file
- `POST /api/config/import` — multipart upload of a config JSON file
- `GET /api/devices` — remembered devices + the currently active one
- `POST /api/connect` — `{"ip": "192.168.1.50", "port": 9990, "name": "Control Room"}`;
  connects, remembers the device and switches the backend live
- `DELETE /api/devices/{ip}` — forget a device
- `POST /api/scan` — probe the local subnet (or `{"subnet": "192.168.1.0/24", "port": 9990}`)
  for routers; returns every host whose port answers, identified via the protocol dump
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

## Device memory file

`~/.videohub-router/config.json` (override with `--config`) remembers the routers
you connect to:

```json
{
  "videohub-router-devices": 1,
  "devices": [
    {"ip": "192.168.1.50", "port": 9990, "name": "Control Room",
     "last_connected": "2026-12-29T06:20:23+00:00"}
  ]
}
```

This is separate from the import/export configuration above — it only stores which
devices exist, never labels or routes. The file is rewritten atomically on every
change.

## Architecture

```
src/videohub_router/
├── protocol.py    # Videohub Ethernet Protocol block parser/encoder
├── state.py       # Shared RouterState model + JSON snapshot
├── config.py      # JSON config export/import (labels + routes)
├── devices.py     # Device memory (config.json): IP + friendly name
├── scan.py        # Local-subnet discovery on the protocol port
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
