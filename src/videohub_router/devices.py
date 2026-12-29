"""Persistent memory of Videohub routers previously connected to.

Stored as a small JSON file (``config.json``) holding each device's IP
address, optional friendly name, protocol port and last-connected time.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

CONFIG_VERSION = 1

#: Where the device memory lives unless ``--config`` says otherwise.
DEFAULT_PATH = Path.home() / ".videohub-router" / "config.json"


class DeviceStore:
    """Remembers Videohub devices (IP address + friendly name).

    The file is rewritten atomically on every change so a crash mid-write
    can never corrupt the memory.
    """

    def __init__(self, path: str | os.PathLike | None = None):
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self._devices: list[dict] = []
        self.load()

    # -- persistence ---------------------------------------------------------

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            devices = raw.get("devices", []) if isinstance(raw, dict) else []
        except (OSError, ValueError):
            devices = []
        self._devices = [
            dict(d) for d in devices
            if isinstance(d, dict) and isinstance(d.get("ip"), str) and d["ip"]
        ]

    def save(self) -> None:
        payload = {
            "videohub-router-devices": CONFIG_VERSION,
            "devices": self._devices,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
                handle.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # -- operations ----------------------------------------------------------

    def list(self) -> list[dict]:
        """Return a copy of the remembered devices, most recent first."""
        return [dict(d) for d in self._devices]

    def get(self, ip: str) -> dict | None:
        for device in self._devices:
            if device.get("ip") == ip:
                return dict(device)
        return None

    def remember(self, ip: str, name: str = "", port: int = 9990) -> dict:
        """Add or update a device; keeps list order, refreshes the timestamp."""
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for device in self._devices:
            if device.get("ip") == ip:
                if name:
                    device["name"] = name
                device["port"] = int(port)
                device["last_connected"] = now
                self.save()
                return dict(device)
        entry = {
            "ip": ip,
            "port": int(port),
            "name": name,
            "last_connected": now,
        }
        self._devices.insert(0, entry)
        self.save()
        return dict(entry)

    def forget(self, ip: str) -> bool:
        before = len(self._devices)
        self._devices = [d for d in self._devices if d.get("ip") != ip]
        if len(self._devices) != before:
            self.save()
            return True
        return False