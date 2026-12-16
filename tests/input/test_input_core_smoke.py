"""Placeholder pinning the tests/test_input_core* glob for the input slice.

The input worker owns this glob and replaces this with real EdgeTrigger and
PointerTracker tests. It only asserts the frozen seam it will build against.
"""
from periflow.input import KeyEvent, get_platform


def test_input_seam_imports():
    assert KeyEvent(t=1, c=30, v=1).t == 1
    assert callable(get_platform)
