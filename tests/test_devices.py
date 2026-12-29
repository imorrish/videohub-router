"""Tests for the device memory (config.json) and subnet scanning."""

import asyncio
import ipaddress
import json

from videohub_router.devices import DeviceStore
from videohub_router.scan import probe_host, scan_subnet
from videohub_router.simulator import SimulatorRouter

from test_client import fake_server


def test_device_store_roundtrip(tmp_path) -> None:
    path = tmp_path / "config.json"
    store = DeviceStore(path)
    assert store.list() == []

    store.remember("10.0.0.5", "Control Room", 9990)
    store.remember("10.0.0.6", "Gallery", 9999)

    # Re-remembering an existing IP updates in place (order kept: most
    # recent first for new devices, existing position on update).
    store.remember("10.0.0.5", "Main Control", 9990)
    devices = store.list()
    assert [d["ip"] for d in devices] == ["10.0.0.6", "10.0.0.5"]
    assert devices[1]["name"] == "Main Control"

    # The file on disk holds exactly what list() reports.
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["videohub-router-devices"] == 1
    assert [d["ip"] for d in raw["devices"]] == ["10.0.0.6", "10.0.0.5"]

    # A fresh store reads the same memory back.
    reopened = DeviceStore(path)
    first = reopened.get("10.0.0.5")
    second = reopened.get("10.0.0.6")
    assert first is not None and first["name"] == "Main Control"
    assert second is not None and second["port"] == 9999

    assert reopened.forget("10.0.0.5") is True
    assert reopened.forget("10.0.0.5") is False
    assert [d["ip"] for d in reopened.list()] == ["10.0.0.6"]


def test_device_store_tolerates_corrupt_file(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text("not json at all", encoding="utf-8")
    store = DeviceStore(path)
    assert store.list() == []
    # And it can still write a fresh memory over the garbage.
    store.remember("192.168.1.1", "Recovered")
    assert DeviceStore(path).list()[0]["name"] == "Recovered"


def test_probe_and_scan_find_fake_videohub() -> None:
    async def run() -> None:
        server = await asyncio.start_server(fake_server, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            info = await probe_host("127.0.0.1", port)
            assert info is not None
            assert info["videohub"] is True
            assert info["model"] == "Fake Videohub"
            assert info["inputs"] == 4 and info["outputs"] == 4

            # Nothing listens on a closed port -> None.
            closed = await asyncio.start_server(fake_server, "127.0.0.1", 0)
            closed_port = closed.sockets[0].getsockname()[1]
            closed.close()
            await closed.wait_closed()
            assert await probe_host("127.0.0.1", closed_port) is None

            # scan_subnet over a /30 containing only the fake server.
            network = ipaddress.IPv4Network("127.0.0.0/30")
            found = await scan_subnet(network, port)
            assert [d["ip"] for d in found] == ["127.0.0.1"]
            assert found[0]["videohub"] is True
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(run())


def test_backend_switch_swaps_state() -> None:
    """The API's Backend.switch must hand over state and subscriptions."""
    from videohub_router.app import Backend

    async def run() -> None:
        sim = SimulatorRouter(size=4)
        hub = Backend(sim)
        events: list[str] = []

        async def record() -> None:
            events.append(hub.snapshot()["mode"])

        sim.subscribe(record)
        hub.backend.subscribe(record)

        sim2 = SimulatorRouter(size=8, model="Second Router")
        await sim2.connect()
        await hub.switch(sim2)

        snap = hub.snapshot()
        assert snap["device"]["inputs"] == 8
        assert snap["device"]["model"] == "Second Router"
        # The old backend is closed; the new one is wired for updates.
        assert sim.state.connected is False
        assert snap["mode"] == sim2.state.mode
        await sim2.close()

    asyncio.run(run())