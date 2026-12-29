"""Local-subnet discovery of Videohub routers.

Finds the subnet of the interface that carries the default route, then
probes every host on the Videohub protocol port (TCP 9990). Hosts that
answer are identified from the status dump the router sends on connect.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import sys

from .protocol import BlockParser

DEFAULT_PORT = 9990
CONNECT_TIMEOUT = 0.4
READ_TIMEOUT = 1.5
MAX_HOSTS = 4096


def local_network() -> ipaddress.IPv4Network | None:
    """The subnet of the interface carrying the default route, if any."""
    network = _local_network_linux()
    if network is not None:
        return network
    return _local_network_fallback()


def _local_network_linux() -> ipaddress.IPv4Network | None:
    """Read the default-route interface from /proc/net/route and ioctl it."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        import fcntl
        import struct

        iface = None
        with open("/proc/net/route", encoding="utf-8") as route_file:
            for line in route_file.readlines()[1:]:
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "00000000":
                    iface = parts[0]
                    break
        if not iface:
            return None
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            ifreq = struct.pack("256s", iface.encode("utf-8")[:15])
            addr = fcntl.ioctl(sock.fileno(), 0x8915, ifreq)  # SIOCGIFADDR
            mask = fcntl.ioctl(sock.fileno(), 0x891B, ifreq)  # SIOCGIFNETMASK
            ip = socket.inet_ntoa(addr[20:24])
            netmask = socket.inet_ntoa(mask[20:24])
            return ipaddress.ip_network(f"{ip}/{netmask}", strict=False)
        finally:
            sock.close()
    except (OSError, ValueError, IndexError):
        return None


def _local_network_fallback() -> ipaddress.IPv4Network | None:
    """UDP-connect trick to pick the source address; assume a /24."""
    for target in (("8.8.8.8", 80), ("1.1.1.1", 80)):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.connect(target)
                ip = sock.getsockname()[0]
            finally:
                sock.close()
            return ipaddress.ip_network(f"{ip}/24", strict=False)
        except OSError:
            continue
    return None


async def probe_host(host: str, port: int = DEFAULT_PORT) -> dict | None:
    """Return device info if something speaks Videohub on host:port.

    A dict is returned for every host whose port is open; ``videohub`` is
    True when the initial dump identified a router (model + size included
    when the device sent them). None means the port did not answer.
    """
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), CONNECT_TIMEOUT
        )
    except (OSError, asyncio.TimeoutError):
        return None

    info: dict = {"ip": host, "port": port, "open": True, "videohub": False}
    parser = BlockParser()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + READ_TIMEOUT
    try:
        while loop.time() < deadline:
            remaining = max(0.05, deadline - loop.time())
            try:
                data = await asyncio.wait_for(reader.read(4096), remaining)
            except (asyncio.TimeoutError, OSError):
                break
            if not data:
                break
            for block in parser.feed(data.decode("utf-8", errors="replace")):
                if block.header != "VIDEOHUB DEVICE":
                    continue
                attrs: dict[str, str] = {}
                for line in block.lines:
                    if ":" in line:
                        key, value = line.split(":", 1)
                        attrs[key.strip()] = value.strip()
                info["model"] = attrs.get("Model name", "")
                try:
                    info["inputs"] = int(attrs.get("Video inputs", 0) or 0)
                    info["outputs"] = int(attrs.get("Video outputs", 0) or 0)
                except ValueError:
                    info["inputs"] = info["outputs"] = 0
                info["videohub"] = bool(
                    info["model"]
                    or attrs.get("Device present", "").lower() == "true"
                )
                return info
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
    return info


async def scan_subnet(
    network: str | ipaddress.IPv4Network, port: int = DEFAULT_PORT
) -> list[dict]:
    """Probe every host of ``network``; return the ones with an open port."""
    net = (
        ipaddress.ip_network(network, strict=False)
        if isinstance(network, str)
        else network
    )
    try:
        hosts = [str(h) for h in net.hosts()]
    except ValueError:  # /32 on older Pythons
        hosts = [str(net.network_address)]
    if len(hosts) > MAX_HOSTS:
        raise ValueError(
            f"subnet {net} has {len(hosts)} hosts; refusing to scan more than {MAX_HOSTS}"
        )
    if not hosts:
        return []

    semaphore = asyncio.Semaphore(64)

    async def bounded(host: str) -> dict | None:
        async with semaphore:
            return await probe_host(host, port)

    results = await asyncio.gather(*(bounded(host) for host in hosts))
    found = [r for r in results if r is not None]
    found.sort(key=lambda d: ipaddress.ip_address(d["ip"]))
    return found