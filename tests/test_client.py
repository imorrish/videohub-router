"""End-to-end test against a fake Videohub server on localhost."""

import asyncio

from videohub_router.client import VideohubClient

INITIAL_DUMP = (
    b"PROTOCOL PREAMBLE:\nVersion: 2.3\n\n"
    b"VIDEOHUB DEVICE:\nDevice present: true\nModel name: Fake Videohub\n"
    b"Video inputs: 4\nVideo outputs: 4\n\n"
    b"INPUT LABELS:\n0 A\n1 B\n2 C\n3 D\n\n"
    b"OUTPUT LABELS:\n0 X\n1 Y\n2 Z\n3 W\n\n"
    b"VIDEO OUTPUT ROUTING:\n0 1\n\n"
    b"VIDEO OUTPUT LOCKS:\n0 U\n1 U\n2 U\n3 U\n\n"
)


async def fake_server(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    writer.write(INITIAL_DUMP)
    await writer.drain()
    buffer = b""
    while True:
        chunk = await reader.read(4096)
        if not chunk:
            break
        buffer += chunk
        while b"\n\n" in buffer:
            block, buffer = buffer.split(b"\n\n", 1)
            text = block.decode()
            header = text.split("\n", 1)[0].rstrip(":")
            if header == "VIDEO OUTPUT ROUTING":
                line = text.split("\n", 1)[1]
                writer.write(b"ACK\n\nVIDEO OUTPUT ROUTING:\n" + line.encode() + b"\n\n")
            elif header in ("INPUT LABELS", "OUTPUT LABELS", "PING"):
                writer.write(b"ACK\n\n" + block + b"\n\n")
            else:
                writer.write(b"NAK\n\n")
            await writer.drain()
    writer.close()


async def run_test() -> None:
    server = await asyncio.start_server(fake_server, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = VideohubClient("127.0.0.1", port)
    try:
        await client.connect()
        # Give the reader task time to process the initial dump.
        for _ in range(20):
            if client.state.protocol_version:
                break
            await asyncio.sleep(0.05)

        assert client.state.connected
        assert client.state.protocol_version == "2.3"
        assert client.state.model == "Fake Videohub"
        assert client.state.num_inputs == 4
        assert client.state.input_labels == ["A", "B", "C", "D"]
        assert client.state.routes[0] == 1

        await client.route(2, 3)
        assert client.state.routes[2] == 3

        await client.set_output_label(1, "PGM Out")
        assert client.state.output_labels[1] == "PGM Out"

        assert await client.ping() is True
    finally:
        await client.close()
        server.close()
        await server.wait_closed()


def test_client_state_and_routing() -> None:
    asyncio.run(run_test())
