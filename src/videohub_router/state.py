"""Shared router state model used by the hardware client and the simulator."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RouterState:
    """A snapshot of the router's current state.

    Indices are 0-based everywhere (protocol index 0 == chassis port 1).
    ``routes[output]`` is the input index routed to that output, or None
    when the output is not routed. ``locks[output]`` is one of
    "O" (owned by us), "L" (locked by another client) or "U" (unlocked).
    """

    mode: str  # "hardware" | "simulator"
    host: str | None = None
    connected: bool = False
    protocol_version: str | None = None
    device_present: bool = False
    model: str = ""
    num_inputs: int = 0
    num_outputs: int = 0
    input_labels: list[str] = field(default_factory=list)
    output_labels: list[str] = field(default_factory=list)
    routes: list[int | None] = field(default_factory=list)
    locks: list[str] = field(default_factory=list)

    def snapshot(self) -> dict:
        """JSON-serialisable view of the state for the API and the UI."""
        return {
            "mode": self.mode,
            "host": self.host,
            "connected": self.connected,
            "protocol_version": self.protocol_version,
            "device": {
                "present": self.device_present,
                "model": self.model,
                "inputs": self.num_inputs,
                "outputs": self.num_outputs,
            },
            "inputs": [
                {"index": i, "label": label}
                for i, label in enumerate(self.input_labels)
            ],
            "outputs": [
                {"index": i, "label": label}
                for i, label in enumerate(self.output_labels)
            ],
            "routes": self.routes,
            "locks": self.locks,
        }
