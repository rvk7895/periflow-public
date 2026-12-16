"""Placeholder pinning the tests/test_input_linux* glob for the input slice.

The input worker owns this glob and replaces this with real LinuxPlatform
tests. It only asserts the frozen seam it will build against.
"""
from periflow.input import Platform


def test_platform_protocol_exists():
    assert Platform is not None
