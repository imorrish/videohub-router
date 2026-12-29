"""In-memory simulated Videohub router for development and testing."""

from __future__ import annotations

import asyncio

from .protocol import ProtocolError
from .state import RouterState


class SimulatorRouter:
    """A fake N x N router with the same interface as :class:`VideohubClient`.

    Useful for developing the UI and tests without hardware attached.
    """

    def __init__(self, size: int = 16, model: str = "Simulated Videohub"):
        if size < 1:
            raise ValueError("simulator size must be >= 1")
        self.state = RouterState(mode="simulator")
        self.state.device_present = True
        self.state.model = model
        self.state.num_inputs = size
        self.state.num_outputs = size
        self.state.protocol_version = "2.3"
        self.state.connected = True
        self.state.input_labels = [f"Input {i + 1}" for i in range(size)]
        self.state.output_labels = [f"Output {i + 1}" for i in range(size)]
        self.state.routes = [None] * size
        self.state.locks = ["U"] * size
        self._subscribers: list = []

    # -- lifecycle ---------------------------------------------------------

    def subscribe(self, callback) -> None:
        self._subscribers.append(callback)

    async def connect(self) -> None:
        self.state.connected = True
        await self._notify()

    async def close(self) -> None:
        self.state.connected = False
        await self._notify()

    async def _notify(self) -> None:
        if not self._subscribers:
            return
        await asyncio.gather(
            *(cb() for cb in self._subscribers), return_exceptions=True
        )

    # -- commands -----------------------------------------------------------

    async def route(self, output: int, video_input: int | None) -> None:
        self._check(output, self.state.num_outputs, "output")
        if video_input is None:
            self.state.routes[output] = None
        else:
            self._check(video_input, self.state.num_inputs, "input")
            self.state.routes[output] = video_input
        await self._notify()

    async def set_input_label(self, index: int, label: str) -> None:
        self._check(index, self.state.num_inputs, "input")
        self._check_label_text(label)
        self.state.input_labels[index] = label
        await self._notify()

    async def set_output_label(self, index: int, label: str) -> None:
        self._check(index, self.state.num_outputs, "output")
        self._check_label_text(label)
        self.state.output_labels[index] = label
        await self._notify()

    async def lock(self, index: int, lock: str) -> None:
        if lock not in ("O", "U", "F"):
            raise ProtocolError(f"invalid lock state: {lock!r}")
        self._check(index, self.state.num_outputs, "output")
        self.state.locks[index] = "U" if lock == "F" else lock
        await self._notify()

    async def ping(self) -> bool:
        return True

    async def apply_config(self, config: dict) -> dict:
        """Import a configuration document into the simulated router."""
        from .config import parse_config

        input_labels, output_labels, routes = parse_config(config, self.state)
        changed = {"labels": 0, "routes": 0, "skipped": 0}
        for index, label in enumerate(input_labels):
            if label != self.state.input_labels[index]:
                self.state.input_labels[index] = label
                changed["labels"] += 1
        for index, label in enumerate(output_labels):
            if label != self.state.output_labels[index]:
                self.state.output_labels[index] = label
                changed["labels"] += 1
        for output, video_input in enumerate(routes):
            if self.state.routes[output] != video_input:
                self.state.routes[output] = video_input
                if video_input is None:
                    changed["skipped"] += 1
                else:
                    changed["routes"] += 1
        await self._notify()
        return changed

    async def request_dump(self) -> None:
        await self._notify()

    # -- validation ---------------------------------------------------------

    def _check(self, index: int, limit: int, kind: str) -> None:
        if not 0 <= index < limit:
            raise ProtocolError(f"{kind} index {index} out of range (0..{limit - 1})")

    def _check_label_text(self, label: str) -> None:
        if "\n" in label or "\r" in label:
            raise ProtocolError("labels must not contain newlines")
