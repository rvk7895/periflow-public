"""Configuration loading for periflow.

One TOML file per host. The schema is shown in config.example.toml and the
semantics live in docs/architecture.md. Every failure raises ConfigError with
a message a human can act on, because this file is edited by hand.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

EDGES = ("left", "right", "top", "bottom")
DEFAULT_LISTEN_PORT = 42808
MAX_EASY_SWITCH_CHANNEL = 3  # Easy-Switch devices pair with at most 3 hosts

_OPPOSITE_EDGE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}


class ConfigError(Exception):
    """The config file is missing or invalid; the message names the field."""


def mirrored_edge(edge: str) -> str:
    """The edge a pointer enters on the peer when it leaves here via `edge`."""
    try:
        return _OPPOSITE_EDGE[edge]
    except KeyError:
        raise ConfigError(f"unknown edge {edge!r}") from None


def parse_address(address: str) -> tuple[str, int]:
    """Split "host:port"; port must be 1-65535."""
    if not isinstance(address, str) or ":" not in address:
        raise ConfigError(f"address {address!r} must look like host:port")
    host, _, port_text = address.rpartition(":")
    if not host:
        raise ConfigError(f"address {address!r} has an empty host")
    try:
        port = int(port_text)
    except ValueError:
        raise ConfigError(f"address {address!r} has a non-numeric port") from None
    if not 1 <= port <= 65535:
        raise ConfigError(f"address {address!r} port {port} is out of range 1-65535")
    return host, port


@dataclass(frozen=True)
class HostConfig:
    name: str
    width: int
    height: int
    keyboard_attached: bool


@dataclass(frozen=True)
class MouseConfig:
    name_contains: str | list[str]
    channel: int  # 1-based Easy-Switch channel used on this host


@dataclass(frozen=True)
class KeyboardConfig:
    name_contains: str | list[str]


@dataclass(frozen=True)
class Peer:
    name: str
    address: str  # "host:port"
    edge: str  # moving the pointer off this edge of MY screen sends devices here
    mouse_channel: int  # 1-based Easy-Switch channel the mouse uses on the peer


@dataclass(frozen=True)
class Config:
    host: HostConfig
    token: str
    listen_port: int
    mouse: MouseConfig
    keyboard: KeyboardConfig
    peers: tuple[Peer, ...]

    def peer_by_edge(self, edge: str) -> Peer | None:
        for peer in self.peers:
            if peer.edge == edge:
                return peer
        return None

    def peer_by_name(self, name: str) -> Peer | None:
        for peer in self.peers:
            if peer.name == name:
                return peer
        return None


def _require(table: dict, section: str, field: str) -> object:
    if section not in table:
        raise ConfigError(f"missing [{section}] section")
    if field not in table[section]:
        raise ConfigError(f"missing {section}.{field}")
    return table[section][field]


def _int(value: object, label: str, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{label} must be an integer, got {value!r}")
    if value < minimum or (maximum is not None and value > maximum):
        top = "" if maximum is None else f" and at most {maximum}"
        raise ConfigError(f"{label} must be at least {minimum}{top}, got {value!r}")
    return value


def _text(value: object, label: str, minimum_len: int = 1) -> str:
    if not isinstance(value, str) or len(value.strip()) < minimum_len:
        kind = "non-empty text" if minimum_len == 1 else f"text of at least {minimum_len} characters"
        raise ConfigError(f"{label} must be {kind}, got {value!r}")
    return value


def _channel(value: object, label: str) -> int:
    return _int(value, label, 1, MAX_EASY_SWITCH_CHANNEL)


def _name_or_names(value: object, label: str) -> str | list[str]:
    """One device-name substring, or a list of them (any match wins).

    A device often advertises different names per transport: the M1W
    calls itself 'ROYUAN MonsGeek Keyboard' over USB and
    'RongYuan Corp. Keyboard' over Bluetooth, so a keyboard moved between
    transports stops matching a single needle (field regression: the
    relay died with LookupError the moment the keyboard went wireless).
    """
    if isinstance(value, str):
        return _text(value, label)
    if isinstance(value, list) and value:
        return [_text(item, f"{label}[{i}]") for i, item in enumerate(value)]
    raise ConfigError(f"{label} must be non-empty text or a list of it, got {value!r}")


def name_needles(name_contains: str | list[str]) -> tuple[str, ...]:
    """The lowercased, stripped needles a device name is matched against.

    Shared by every matcher (evdev node names, HID++ product names), so
    the config's rule is one rule everywhere.
    """
    values = [name_contains] if isinstance(name_contains, str) else list(name_contains)
    needles = tuple(value.strip().lower() for value in values)
    if not needles or any(not needle for needle in needles):
        raise ConfigError(f"device name matcher must be non-empty, got {name_contains!r}")
    return needles


def load_config(path: Path) -> Config:
    """Parse and validate a periflow config file."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from None

    host_name = _text(_require(raw, "host", "name"), "host.name")
    width = _int(_require(raw, "host", "width"), "host.width", 1)
    height = _int(_require(raw, "host", "height"), "host.height", 1)
    keyboard_attached = _require(raw, "host", "keyboard_attached")
    if not isinstance(keyboard_attached, bool):
        raise ConfigError(f"host.keyboard_attached must be true or false, got {keyboard_attached!r}")

    token = _text(_require(raw, "auth", "token"), "auth.token", minimum_len=16)

    listen_port = DEFAULT_LISTEN_PORT
    if "net" in raw:
        if "listen_port" in raw["net"]:
            listen_port = _int(raw["net"]["listen_port"], "net.listen_port", 1, 65535)

    mouse_name = _name_or_names(_require(raw, "mouse", "name_contains"), "mouse.name_contains")
    mouse_channel = _channel(_require(raw, "mouse", "channel"), "mouse.channel")

    keyboard_name = _name_or_names(
        _require(raw, "keyboard", "name_contains"), "keyboard.name_contains"
    )

    peers: list[Peer] = []
    seen_names: set[str] = set()
    seen_edges: dict[str, str] = {}
    raw_peers = raw.get("peer", [])
    if not isinstance(raw_peers, list) or not all(isinstance(e, dict) for e in raw_peers):
        raise ConfigError("peers must be [[peer]] tables (double brackets)")
    for i, entry in enumerate(raw_peers):
        label = f"peer[{i}]"
        name = _text(entry.get("name"), f"{label}.name")
        if name in seen_names:
            raise ConfigError(f"{label}: duplicate peer name {name!r}")
        if name == host_name:
            raise ConfigError(f"{label}.name {name!r} is this host's own name")
        seen_names.add(name)
        address = _text(entry.get("address"), f"{label}.address")
        parse_address(address)  # validate shape early
        edge = _text(entry.get("edge"), f"{label}.edge").lower()
        if edge not in EDGES:
            raise ConfigError(f"{label}.edge must be one of {', '.join(EDGES)}, got {edge!r}")
        if edge in seen_edges:
            raise ConfigError(
                f"{label}.edge {edge!r} is already used by peer {seen_edges[edge]!r};"
                " one computer per side"
            )
        seen_edges[edge] = name
        channel = _channel(entry.get("mouse_channel"), f"{label}.mouse_channel")
        if channel == mouse_channel:
            raise ConfigError(
                f"{label}.mouse_channel {channel} is this host's own mouse.channel;"
                " switching to it would do nothing"
            )
        peers.append(Peer(name=name, address=address, edge=edge, mouse_channel=channel))

    return Config(
        host=HostConfig(
            name=host_name,
            width=width,
            height=height,
            keyboard_attached=keyboard_attached,
        ),
        token=token,
        listen_port=listen_port,
        mouse=MouseConfig(name_contains=mouse_name, channel=mouse_channel),
        keyboard=KeyboardConfig(name_contains=keyboard_name),
        peers=tuple(peers),
    )
