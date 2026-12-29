"""Router configuration export/import as a JSON file.

The format captures the full router configuration: port labels (inputs and
outputs) and the current crosspoint routes, so a setup can be archived and
restored later.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .protocol import ProtocolError
from .state import RouterState

CONFIG_KEY = "videohub-router-config"
CONFIG_VERSION = 1


def build_export(state: RouterState) -> dict:
    """Serialise the current router state into a config document."""
    return {
        CONFIG_KEY: CONFIG_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "device": {
            "model": state.model,
            "inputs": state.num_inputs,
            "outputs": state.num_outputs,
        },
        "input_labels": list(state.input_labels),
        "output_labels": list(state.output_labels),
        "routes": list(state.routes),
    }


def parse_config(config, state: RouterState) -> tuple[list[str], list[str], list[int | None]]:
    """Validate a config document against the router's current size.

    Returns ``(input_labels, output_labels, routes)`` or raises
    :class:`ProtocolError` with a human-readable reason.
    """
    if not isinstance(config, dict) or config.get(CONFIG_KEY) != CONFIG_VERSION:
        raise ProtocolError(
            f"not a videohub-router config file "
            f"(expected \"{CONFIG_KEY}\": {CONFIG_VERSION} at the top level)"
        )
    if not state.num_inputs or not state.num_outputs:
        raise ProtocolError("router size unknown — connect to hardware first")

    input_labels = config.get("input_labels")
    output_labels = config.get("output_labels")
    routes = config.get("routes")

    if not isinstance(input_labels, list) or len(input_labels) != state.num_inputs:
        raise ProtocolError(
            f"input_labels must be a list of {state.num_inputs} strings"
        )
    if not isinstance(output_labels, list) or len(output_labels) != state.num_outputs:
        raise ProtocolError(
            f"output_labels must be a list of {state.num_outputs} strings"
        )
    if not all(isinstance(label, str) for label in input_labels + output_labels):
        raise ProtocolError("labels must all be strings")
    if not isinstance(routes, list) or len(routes) != state.num_outputs:
        raise ProtocolError(f"routes must be a list of {state.num_outputs} entries")
    for route in routes:
        if route is None:
            continue
        if not isinstance(route, int) or not 0 <= route < state.num_inputs:
            raise ProtocolError(f"invalid route entry: {route!r}")

    return input_labels, output_labels, routes
