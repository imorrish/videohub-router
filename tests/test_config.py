"""Tests for the JSON configuration export/import format."""

import asyncio

from videohub_router.config import build_export, parse_config
from videohub_router.protocol import ProtocolError
from videohub_router.simulator import SimulatorRouter


def make_sim(size=4):
    return SimulatorRouter(size=size)


def test_export_captures_labels_and_routes():
    sim = make_sim()

    async def setup():
        await sim.route(0, 2)
        await sim.set_input_label(0, "VTR 1")
        await sim.set_output_label(1, "PGM A")

    asyncio.run(setup())
    config = build_export(sim.state)

    assert config["videohub-router-config"] == 1
    assert config["device"]["inputs"] == 4
    assert config["input_labels"][0] == "VTR 1"
    assert config["output_labels"][1] == "PGM A"
    assert config["routes"] == [2, None, None, None]


def test_roundtrip_between_two_simulators():
    source = make_sim(size=4)

    async def setup():
        await source.route(1, 3)
        await source.set_output_label(0, "Out A")

    asyncio.run(setup())
    config = build_export(source.state)

    target = make_sim(size=4)
    report = asyncio.run(target.apply_config(config))

    assert target.state.routes[1] == 3
    assert target.state.output_labels[0] == "Out A"
    assert report["routes"] == 1
    assert report["labels"] == 1


def test_parse_rejects_wrong_key_and_version():
    sim = make_sim()
    for bad in [{}, {"videohub-router-config": 2}, {"videohub-router-config": "one"}, None]:
        try:
            parse_config(bad, sim.state)
        except ProtocolError:
            continue
        raise AssertionError(f"expected ProtocolError for {bad!r}")


def test_parse_rejects_size_mismatch():
    sim = make_sim(size=4)
    config = build_export(make_sim(size=8).state)
    try:
        parse_config(config, sim.state)
    except ProtocolError as exc:
        assert "input_labels" in str(exc)
    else:
        raise AssertionError("expected ProtocolError for size mismatch")


def test_parse_rejects_bad_route_indices():
    sim = make_sim(size=4)
    config = build_export(sim.state)
    config["routes"] = [99, None, None, None]
    try:
        parse_config(config, sim.state)
    except ProtocolError as exc:
        assert "invalid route entry" in str(exc)
    else:
        raise AssertionError("expected ProtocolError for out-of-range route")


def test_apply_config_reports_changes_and_skips():
    sim = make_sim(size=4)
    config = build_export(sim.state)
    config["input_labels"][0] = "CAM 1"
    config["routes"] = [None, 1, None, 0]

    report = asyncio.run(sim.apply_config(config))
    assert report["labels"] == 1
    assert report["routes"] == 2
    assert report["skipped"] == 0  # None routes unchanged -> nothing to report
    assert sim.state.routes == [None, 1, None, 0]
