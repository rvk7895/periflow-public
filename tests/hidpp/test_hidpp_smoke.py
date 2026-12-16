"""Placeholder pinning the tests/hidpp/** glob for the hidpp slice.

The hidpp worker owns this directory and replaces or extends this file.
It only asserts the frozen seam it will build against.
"""
from periflow.hidpp import CHANGE_HOST_FEATURE, Device, DeviceHandle


def test_hidpp_seam_imports():
    assert CHANGE_HOST_FEATURE == 0x1814
    assert Device is not None
    assert DeviceHandle is not None
