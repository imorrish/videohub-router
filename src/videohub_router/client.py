"""Async TCP client for the Blackmagic Videohub Ethernet Protocol."""

from __future__ import annotations

import asyncio
import logging

from .protocol import Block, BlockParser, ProtocolError, encode_block
from .state import RouterState

log = logging.getLogger(__name__)

DEFAULT_PORT = 9990
ACK_TIMEOUT = 5.0


class VideohubConnectionError(ProtocolError):
    """The Videohub server could not be reached or the link dropped."""


class VideohubClient:
    """Speaks the Videohub Ethernet Protocol to real hardware (TCP :9990).

    The server dumps its full state on connect and pushes status blocks
    whenever anything changes. State changes are forwarded to subscribers
    registered via :meth:`subscribe`.
    """

    def __init__(self, host: str, port: int = DEFAULT_PORT, timeout: float = ACK_TIMEOUT):
        self.state = RouterState(mode="hardware", host=host)
        self._host = host
        self._port = port
        self._timeout = timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._parser = BlockParser()
        self._pending_acks: list[asyncio.Future] = []
        self._subscribers: list = []
        self._reader_task: asyncio.Task | None = None
        self._closed = True

    # -- lifecycle ---------------------------------------------------------

    def subscribe(self, callback) -> None:
        """Register an async callback invoked after every state change."""
        self._subscribers.append(callback)

    @property
    def port(self) -> int:
        """The TCP port the Videohub protocol is spoken on."""
        return self._port

    async def connect(self) -> None:
        if not self._closed:
            return
        try:
            self._reader, self._writer = await asyncio.open_connection(
                self._host, self._port
            )
        except OSError as exc:
            raise VideohubConnectionError(
                f"cannot reach Videohub server at {self._host}:{self._port}: {exc}"
            ) from exc
        self._closed = False
        self.state.connected = True
        self._parser = BlockParser()
        self._reader_task = asyncio.create_task(self._read_loop())
        await self._notify()

    async def close(self) -> None:
        self._closed = True
        if self._reader_task is not None:
            self._reader_task.cancel()
            self._reader_task = None
        if self._writer is not None:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except OSError:
                pass
            self._writer = None
        self.state.connected = False
        await self._notify()

    # -- read side -----------------------------------------------------------

    async def _read_loop(self) -> None:
        assert self._reader is not None
        try:
            while True:
                data = await self._reader.read(4096)
                if not data:
                    break
                for block in self._parser.feed(data.decode("utf-8", errors="replace")):
                    self._handle_block(block)
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            if not self._closed:
                log.warning("Videohub connection at %s dropped", self._host)
            self._closed = True
            self.state.connected = False
            for future in self._pending_acks:
                if not future.done():
                    future.set_exception(VideohubConnectionError("connection dropped"))
            self._pending_acks.clear()
            await self._notify()

    def _handle_block(self, block: Block) -> None:
        signal = block.signal
        if signal in ("ACK", "NAK"):
            if self._pending_acks:
                future = self._pending_acks.pop(0)
                if not future.done():
                    future.set_result(signal == "ACK")
            return

        header = block.header
        if header is None:
            return  # unknown line shape: ignore per spec

        if header == "PROTOCOL PREAMBLE":
            for line in block.lines:
                if line.startswith("Version:"):
                    self.state.protocol_version = line.split(":", 1)[1].strip()
        elif header == "VIDEOHUB DEVICE":
            self._apply_device_info(block.lines)
        elif header == "INPUT LABELS":
            self._apply_labels("input", block.lines)
        elif header == "OUTPUT LABELS":
            self._apply_labels("output", block.lines)
        elif header == "VIDEO OUTPUT ROUTING":
            self._apply_routes(block.lines)
        elif header == "VIDEO OUTPUT LOCKS":
            self._apply_locks(block.lines)
        else:
            # Resilience per spec: ignore unrecognised blocks entirely.
            log.debug("ignoring block %s", header)
            return
        asyncio.get_running_loop().create_task(self._notify())

    def _apply_device_info(self, lines: list[str]) -> None:
        attrs: dict[str, str] = {}
        for line in lines:
            if ":" in line:
                key, value = line.split(":", 1)
                attrs[key.strip()] = value.strip()
        self.state.device_present = attrs.get("Device present") == "true"
        self.state.model = attrs.get("Model name", "")
        self.state.num_inputs = int(attrs.get("Video inputs", 0) or 0)
        self.state.num_outputs = int(attrs.get("Video outputs", 0) or 0)
        self._resize()

    def _resize(self) -> None:
        while len(self.state.input_labels) < self.state.num_inputs:
            self.state.input_labels.append("")
        while len(self.state.output_labels) < self.state.num_outputs:
            self.state.output_labels.append("")
        while len(self.state.routes) < self.state.num_outputs:
            self.state.routes.append(None)
        while len(self.state.locks) < self.state.num_outputs:
            self.state.locks.append("U")

    def _apply_labels(self, kind: str, lines: list[str]) -> None:
        labels = self.state.input_labels if kind == "input" else self.state.output_labels
        for line in lines:
            parts = line.split(" ", 1)
            if len(parts) != 2:
                continue
            try:
                index = int(parts[0])
            except ValueError:
                continue
            while len(labels) <= index:
                labels.append("")
            labels[index] = parts[1]

    def _apply_routes(self, lines: list[str]) -> None:
        for line in lines:
            parts = line.split()
            if len(parts) != 2:
                continue
            try:
                output, video_input = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            while len(self.state.routes) <= output:
                self.state.routes.append(None)
            self.state.routes[output] = video_input if video_input >= 0 else None

    def _apply_locks(self, lines: list[str]) -> None:
        for line in lines:
            parts = line.split()
            if len(parts) != 2 or parts[1] not in ("O", "L", "U"):
                continue
            try:
                index = int(parts[0])
            except ValueError:
                continue
            while len(self.state.locks) <= index:
                self.state.locks.append("U")
            self.state.locks[index] = parts[1]

    async def _notify(self) -> None:
        if not self._subscribers:
            return
        await asyncio.gather(
            *(cb() for cb in self._subscribers), return_exceptions=True
        )

    # -- write side ----------------------------------------------------------

    async def _command(self, header: str, lines: list[str]) -> bool:
        if self._closed or self._writer is None:
            raise VideohubConnectionError("not connected to a Videohub server")
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending_acks.append(future)
        self._writer.write(encode_block(header, lines))
        await self._writer.drain()
        try:
            return await asyncio.wait_for(future, self._timeout)
        except asyncio.TimeoutError as exc:
            if future in self._pending_acks:
                self._pending_acks.remove(future)
            raise ProtocolError(f"no ACK for {header} within {self._timeout}s") from exc

    async def route(self, output: int, video_input: int | None) -> None:
        """Route ``video_input`` to ``output``. None means disconnect."""
        self._check_bounds(output)
        if video_input is None:
            raise ProtocolError("disconnecting a route is not defined by the protocol")
        self._check_input(video_input)
        acknowledged = await self._command("VIDEO OUTPUT ROUTING", [f"{output} {video_input}"])
        if not acknowledged:
            raise ProtocolError("router NAK'd the routing change")

    async def set_input_label(self, index: int, label: str) -> None:
        self._check_label_index(index, "input")
        acknowledged = await self._command("INPUT LABELS", [f"{index} {label}"])
        if not acknowledged:
            raise ProtocolError("router NAK'd the input label change")

    async def set_output_label(self, index: int, label: str) -> None:
        self._check_label_index(index, "output")
        acknowledged = await self._command("OUTPUT LABELS", [f"{index} {label}"])
        if not acknowledged:
            raise ProtocolError("router NAK'd the output label change")

    async def lock(self, index: int, lock: str) -> None:
        """Lock ("O"), unlock ("U") or force-unlock ("F") an output port."""
        if lock not in ("O", "U", "F"):
            raise ProtocolError(f"invalid lock state: {lock!r}")
        self._check_bounds(index)
        acknowledged = await self._command("VIDEO OUTPUT LOCKS", [f"{index} {lock}"])
        if not acknowledged:
            raise ProtocolError("router NAK'd the lock change")

    async def ping(self) -> bool:
        return await self._command("PING", [])

    async def apply_config(self, config: dict) -> dict:
        """Import a configuration document, writing every difference to the router.

        Returns a report of what changed. The protocol has no "disconnect"
        command, so ``None`` routes in the config are skipped on hardware.
        """
        from .config import parse_config

        input_labels, output_labels, routes = parse_config(config, self.state)
        changed = {"labels": 0, "routes": 0, "skipped": 0}
        for index, label in enumerate(input_labels):
            if label != self.state.input_labels[index]:
                await self.set_input_label(index, label)
                changed["labels"] += 1
        for index, label in enumerate(output_labels):
            if label != self.state.output_labels[index]:
                await self.set_output_label(index, label)
                changed["labels"] += 1
        for output, video_input in enumerate(routes):
            if video_input is None:
                changed["skipped"] += 1  # protocol cannot disconnect a route
                continue
            if self.state.routes[output] != video_input:
                await self.route(output, video_input)
                changed["routes"] += 1
        return changed

    async def request_dump(self) -> None:
        """Ask the server to resend the complete status blocks."""
        await self._command("VIDEO OUTPUT ROUTING", [])

    # -- validation ----------------------------------------------------------

    def _check_bounds(self, output: int) -> None:
        if not 0 <= output < self.state.num_outputs:
            raise ProtocolError(
                f"output index {output} out of range (0..{self.state.num_outputs - 1})"
            )

    def _check_input(self, video_input: int) -> None:
        if not 0 <= video_input < self.state.num_inputs:
            raise ProtocolError(
                f"input index {video_input} out of range (0..{self.state.num_inputs - 1})"
            )

    def _check_label_index(self, index: int, kind: str) -> None:
        limit = self.state.num_inputs if kind == "input" else self.state.num_outputs
        if not 0 <= index < limit:
            raise ProtocolError(f"{kind} index {index} out of range (0..{limit - 1})")
