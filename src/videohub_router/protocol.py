"""Blackmagic Videohub Ethernet Protocol (v2.3) parsing and encoding.

The protocol is a text protocol over TCP port 9990. Messages are "blocks":
an all-caps header line ending with a colon, followed by body lines, and
terminated by a blank line. Signal blocks (ACK / NAK) are a single line
followed by a blank line. Clients must ignore blocks they do not recognise.

Reference: https://documents.blackmagicdesign.com/DeveloperManuals/VideohubEthernetProtocol.pdf
"""

from __future__ import annotations

from dataclasses import dataclass, field


class ProtocolError(Exception):
    """Raised when the protocol interaction fails (NAK, timeout, bad state)."""


@dataclass
class Block:
    """A parsed protocol block.

    ``header`` is None for signal blocks (ACK / NAK). ``lines`` holds the
    body lines (for signal blocks, the single signal word).
    """

    header: str | None
    lines: list[str] = field(default_factory=list)

    @property
    def signal(self) -> str | None:
        """Return the signal word for ACK/NAK blocks, else None."""
        if self.header is None and self.lines:
            return self.lines[0].strip()
        return None


def _make_block(lines: list[str]) -> Block:
    head = lines[0]
    if head.endswith(":"):
        title = head[:-1].strip()
        # Headers are all-caps; anything else is treated as a signal block.
        if title == title.upper() and title:
            return Block(header=title, lines=lines[1:])
    return Block(header=None, lines=lines)


class BlockParser:
    """Incremental parser: feed text chunks, get completed blocks back.

    Incomplete lines are buffered until their newline arrives, so chunk
    boundaries in the TCP stream never split a block.
    """

    def __init__(self) -> None:
        self._buffer = ""
        self._lines: list[str] = []

    def feed(self, text: str) -> list[Block]:
        self._buffer += text
        blocks: list[Block] = []
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            line = line.rstrip("\r")
            if line == "":
                if self._lines:
                    blocks.append(_make_block(self._lines))
                    self._lines = []
            else:
                self._lines.append(line)
        return blocks


def encode_block(header: str, lines: list[str]) -> bytes:
    """Encode a command block (header + body lines + terminating blank line)."""
    for line in lines:
        if "\n" in line or "\r" in line:
            raise ProtocolError(f"block line contains a newline: {line!r}")
    text = header + ":\n" + "".join(line + "\n" for line in lines) + "\n"
    return text.encode("utf-8")
