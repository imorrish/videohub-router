"""Tests for the Videohub Ethernet Protocol parser and encoder."""

from videohub_router.protocol import BlockParser, ProtocolError, encode_block

DUMP = (
    "PROTOCOL PREAMBLE:\n"
    "Version: 2.3\n"
    "\n"
    "VIDEOHUB DEVICE:\n"
    "Device present: true\n"
    "Model name: Blackmagic Smart Videohub\n"
    "Video inputs: 16\n"
    "Video processing units: 0\n"
    "Video outputs: 16\n"
    "Video monitoring outputs: 0\n"
    "Serial ports: 0\n"
    "\n"
    "INPUT LABELS:\n"
    "0 VTR 1\n"
    "1 VTR 2\n"
    "\n"
    "OUTPUT LABELS:\n"
    "0 Output feed 1\n"
    "1 Output feed 2\n"
    "\n"
    "VIDEO OUTPUT ROUTING:\n"
    "0 5\n"
    "1 3\n"
    "\n"
    "VIDEO OUTPUT LOCKS:\n"
    "0 U\n"
    "1 O\n"
    "\n"
)


def test_parser_splits_blocks():
    blocks = BlockParser().feed(DUMP)
    headers = [b.header for b in blocks]
    assert headers == [
        "PROTOCOL PREAMBLE",
        "VIDEOHUB DEVICE",
        "INPUT LABELS",
        "OUTPUT LABELS",
        "VIDEO OUTPUT ROUTING",
        "VIDEO OUTPUT LOCKS",
    ]


def test_parser_handles_chunked_input():
    parser = BlockParser()
    assert parser.feed("PROTOCOL PRE") == []
    blocks = parser.feed("AMBLE:\nVersion: 2.3\n\n")
    assert len(blocks) == 1
    assert blocks[0].header == "PROTOCOL PREAMBLE"
    assert blocks[0].lines == ["Version: 2.3"]


def test_parser_recognises_ack_signal_block():
    blocks = BlockParser().feed("ACK\n\n")
    assert len(blocks) == 1
    assert blocks[0].header is None
    assert blocks[0].signal == "ACK"


def test_parser_handles_crlf():
    blocks = BlockParser().feed("PING:\r\n\r\n")
    assert blocks[0].header == "PING"


def test_encode_block():
    data = encode_block("VIDEO OUTPUT ROUTING", ["7 2"])
    assert data == b"VIDEO OUTPUT ROUTING:\n7 2\n\n"


def test_encode_block_rejects_newlines():
    try:
        encode_block("INPUT LABELS", ["0 bad\nlabel"])
    except ProtocolError:
        pass
    else:
        raise AssertionError("expected ProtocolError")
