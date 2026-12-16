"""Placeholder pinning the tests/test_net* glob for the net slice.

The net worker owns this glob and replaces this with real connection tests.
It only asserts the frozen seam it will build against.
"""
from periflow.net import ConnectionConfig, PeerConnection


def test_net_seam_imports():
    cfg = ConnectionConfig("desktop", 2560, 1440, "token", "peer.local:42808")
    assert cfg.local_name == "desktop"
    assert cfg.address == "peer.local:42808"
    assert PeerConnection is not None
