"""Command-line entry point for videohub-router."""

from __future__ import annotations

import argparse
import logging

import uvicorn

from .app import create_app
from .client import VideohubClient
from .devices import DeviceStore
from .simulator import SimulatorRouter


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="videohub-router",
        description="Web-based router control for Blackmagic Design Videohub "
        "routers (Videohub Ethernet Protocol).",
    )
    parser.add_argument(
        "--host",
        help="Videohub server IP/hostname (TCP port 9990). Omit to run the simulator.",
    )
    parser.add_argument("--port", type=int, default=9990, help="protocol port (default 9990)")
    parser.add_argument(
        "--size", type=int, default=16, help="simulator matrix size (default 16)"
    )
    parser.add_argument("--web-host", default="0.0.0.0", help="web bind address")
    parser.add_argument("--web-port", type=int, default=8383, help="web port (default 8383)")
    parser.add_argument(
        "--config",
        default=None,
        help="device-memory config.json path "
        "(default ~/.videohub-router/config.json)",
    )
    parser.add_argument("--verbose", action="store_true", help="debug logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )

    if args.host:
        backend = VideohubClient(args.host, args.port)
        mode = f"hardware {args.host}:{args.port}"
    else:
        backend = SimulatorRouter(size=args.size)
        mode = f"simulator ({args.size}x{args.size})"

    app = create_app(backend, store=DeviceStore(args.config))
    print(f"videohub-router: {mode} — web UI on http://{args.web_host}:{args.web_port}")
    uvicorn.run(app, host=args.web_host, port=args.web_port, log_level="info")


if __name__ == "__main__":
    main()
