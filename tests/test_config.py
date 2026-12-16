"""Tests for periflow.config: parsing, validation, and lookups."""
from __future__ import annotations

import textwrap

import pytest

from periflow import config as cfg

TOKEN = "0123456789abcdef0123456789abcdef"


def write(tmp_path, body: str):
    path = tmp_path / "periflow.toml"
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


def valid_body(**overrides: str) -> str:
    sections = {
        "host": 'name = "desktop"\nwidth = 2560\nheight = 1440\nkeyboard_attached = true',
        "auth": f'token = "{TOKEN}"',
        "mouse": 'name_contains = "MX Master 3"\nchannel = 2',
        "keyboard": 'name_contains = "MonsGeek"',
        "peer": (
            '[[peer]]\nname = "macbook"\naddress = "macbook.local:42808"\n'
            'edge = "right"\nmouse_channel = 1'
        ),
    }
    sections.update({k: overrides[k] for k in overrides if k in sections})
    return (
        f"[host]\n{sections['host']}\n\n"
        f"[auth]\n{sections['auth']}\n\n"
        f"{sections.get('net_override', '')}"
        f"[mouse]\n{sections['mouse']}\n\n"
        f"[keyboard]\n{sections['keyboard']}\n\n"
        f"{sections['peer']}\n"
    )


def test_valid_config_loads(tmp_path):
    c = cfg.load_config(write(tmp_path, valid_body()))
    assert c.host.name == "desktop"
    assert c.host.width == 2560
    assert c.host.keyboard_attached is True
    assert c.token == TOKEN
    assert c.listen_port == cfg.DEFAULT_LISTEN_PORT
    assert c.mouse.channel == 2
    assert c.keyboard.name_contains == "MonsGeek"
    assert len(c.peers) == 1
    assert c.peers[0].edge == "right"
    assert c.peers[0].mouse_channel == 1


def test_name_matchers_accept_a_list_of_alternatives(tmp_path):
    """Field regression: a keyboard moved from USB to Bluetooth advertises
    a different device name ('ROYUAN MonsGeek Keyboard' vs
    'RongYuan Corp. Keyboard'), so a single-needle matcher lost it the
    moment it went wireless. name_contains now accepts alternatives."""
    c = cfg.load_config(
        write(
            tmp_path,
            valid_body(
                keyboard='name_contains = ["MonsGeek", "RongYuan"]',
                mouse='name_contains = ["MX Master 3", "MX Anywhere"]\nchannel = 2',
            ),
        )
    )
    assert c.keyboard.name_contains == ["MonsGeek", "RongYuan"]
    assert c.mouse.name_contains == ["MX Master 3", "MX Anywhere"]


def test_empty_name_list_rejected(tmp_path):
    body = valid_body(keyboard="name_contains = []")
    with pytest.raises(cfg.ConfigError, match="keyboard.name_contains"):
        cfg.load_config(write(tmp_path, body))


def test_blank_name_in_list_rejected(tmp_path):
    body = valid_body(keyboard='name_contains = ["MonsGeek", "  "]')
    with pytest.raises(cfg.ConfigError, match=r"keyboard.name_contains\[1\]"):
        cfg.load_config(write(tmp_path, body))


def test_name_needles_normalize_both_shapes():
    assert cfg.name_needles("  MonsGeek ") == ("monsgeek",)
    assert cfg.name_needles(["MonsGeek", "RongYuan"]) == ("monsgeek", "rongyuan")
    with pytest.raises(cfg.ConfigError, match="non-empty"):
        cfg.name_needles(["MonsGeek", ""])


def test_missing_file(tmp_path):
    with pytest.raises(cfg.ConfigError, match="not found"):
        cfg.load_config(tmp_path / "nope.toml")


def test_missing_section_and_field(tmp_path):
    body = valid_body().replace("[auth]\ntoken", "[auth]\n# token")
    with pytest.raises(cfg.ConfigError, match="auth.token"):
        cfg.load_config(write(tmp_path, body))


def test_short_token_rejected(tmp_path):
    body = valid_body().replace(TOKEN, "short")
    with pytest.raises(cfg.ConfigError, match="auth.token"):
        cfg.load_config(write(tmp_path, body))


def test_zero_dimensions_rejected(tmp_path):
    body = valid_body().replace("width = 2560", "width = 0")
    with pytest.raises(cfg.ConfigError, match="host.width"):
        cfg.load_config(write(tmp_path, body))


def test_keyboard_attached_must_be_bool(tmp_path):
    body = valid_body().replace("keyboard_attached = true", 'keyboard_attached = "yes"')
    with pytest.raises(cfg.ConfigError, match="keyboard_attached"):
        cfg.load_config(write(tmp_path, body))


def test_listen_port_validated(tmp_path):
    body = valid_body() + "\n[net]\nlisten_port = 70000\n"
    with pytest.raises(cfg.ConfigError, match="listen_port"):
        cfg.load_config(write(tmp_path, body))


def test_mouse_channel_range(tmp_path):
    body = valid_body().replace("channel = 2", "channel = 4")
    with pytest.raises(cfg.ConfigError, match="mouse.channel"):
        cfg.load_config(write(tmp_path, body))


def test_peer_channel_range(tmp_path):
    body = valid_body().replace("mouse_channel = 1", "mouse_channel = 0")
    with pytest.raises(cfg.ConfigError, match="mouse_channel"):
        cfg.load_config(write(tmp_path, body))


def test_bad_address_rejected(tmp_path):
    body = valid_body().replace('address = "macbook.local:42808"', 'address = "no-port"')
    with pytest.raises(cfg.ConfigError, match="address"):
        cfg.load_config(write(tmp_path, body))


def test_invalid_edge_rejected(tmp_path):
    body = valid_body().replace('edge = "right"', 'edge = "diagonal"')
    with pytest.raises(cfg.ConfigError, match="edge"):
        cfg.load_config(write(tmp_path, body))


def test_duplicate_peer_name_rejected(tmp_path):
    body = valid_body() + (
        "\n[[peer]]\nname = \"macbook\"\n"
        'address = "other:42808"\nedge = "left"\nmouse_channel = 3\n'
    )
    with pytest.raises(cfg.ConfigError, match="duplicate peer name"):
        cfg.load_config(write(tmp_path, body))


def test_duplicate_edge_rejected(tmp_path):
    body = valid_body() + (
        "\n[[peer]]\nname = \"laptop\"\n"
        'address = "laptop:42808"\nedge = "right"\nmouse_channel = 3\n'
    )
    with pytest.raises(cfg.ConfigError, match="already used by peer"):
        cfg.load_config(write(tmp_path, body))


def test_lookups(tmp_path):
    c = cfg.load_config(write(tmp_path, valid_body()))
    assert c.peer_by_edge("right").name == "macbook"
    assert c.peer_by_edge("left") is None
    assert c.peer_by_name("macbook").edge == "right"
    assert c.peer_by_name("nope") is None


def test_mirrored_edge():
    assert cfg.mirrored_edge("left") == "right"
    assert cfg.mirrored_edge("top") == "bottom"
    with pytest.raises(cfg.ConfigError):
        cfg.mirrored_edge("sideways")


def test_parse_address():
    assert cfg.parse_address("host.example:1234") == ("host.example", 1234)
    assert cfg.parse_address("192.168.1.20:42808") == ("192.168.1.20", 42808)
    for bad in ("nope", ":1234", "host:", "host:0", "host:99999", "host:abc"):
        with pytest.raises(cfg.ConfigError):
            cfg.parse_address(bad)


def test_single_bracket_peer_table_is_a_config_error(tmp_path):
    body = valid_body(
        peer='[peer]\nname = "macbook"\naddress = "macbook.local:42808"\n'
        'edge = "right"\nmouse_channel = 1'
    )
    with pytest.raises(cfg.ConfigError, match=r"\[\[peer\]\]"):
        cfg.load_config(write(tmp_path, body))


def test_peer_named_after_this_host_is_rejected(tmp_path):
    body = valid_body(
        peer='[[peer]]\nname = "desktop"\naddress = "macbook.local:42808"\n'
        'edge = "right"\nmouse_channel = 1'
    )
    with pytest.raises(cfg.ConfigError, match="own name"):
        cfg.load_config(write(tmp_path, body))


def test_peer_channel_equal_to_own_channel_is_rejected(tmp_path):
    body = valid_body(
        peer='[[peer]]\nname = "macbook"\naddress = "macbook.local:42808"\n'
        'edge = "right"\nmouse_channel = 2'
    )
    with pytest.raises(cfg.ConfigError, match="own mouse.channel"):
        cfg.load_config(write(tmp_path, body))
