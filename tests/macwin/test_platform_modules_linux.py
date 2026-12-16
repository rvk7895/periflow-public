"""The two off-Linux platform modules must behave on this Linux box.

This is the constraint the desktop-glue slice is built under: there is no
pyobjc and no win32 here, yet both modules must import, the platform
objects must satisfy the seam, and any accidental native call must fail
with a message naming the fix instead of an opaque ImportError.
"""
from __future__ import annotations

import pytest


def _platform_methods(platform):
    return (
        "open_pointer_feed",
        "open_keyboard_source",
        "open_key_sink",
        "warp_pointer",
    )


def test_macos_module_imports_without_pyobjc():
    import periflow.input.macos as mac

    platform = mac.get_platform()
    for name in _platform_methods(platform):
        assert callable(getattr(platform, name)), name


def test_windows_module_imports_without_win32():
    import periflow.input.windows as win

    platform = win.get_platform()
    for name in _platform_methods(platform):
        assert callable(getattr(platform, name)), name


def test_platform_objects_open_adapters_without_native_calls():
    """The constructors and open_* methods are pure; only start()/use is native."""
    import periflow.input.macos as mac
    import periflow.input.windows as win

    for platform in (mac.get_platform(), win.get_platform()):
        feed = platform.open_pointer_feed("MX Master 3", 2560, 1440)
        source = platform.open_keyboard_source("MonsGeek")
        sink = platform.open_key_sink()
        for adapter in (feed, source, sink):
            assert callable(adapter.start) and callable(adapter.stop)


def test_macos_native_entry_names_the_install_line():
    import periflow.input.macos as mac

    with pytest.raises(RuntimeError, match="pyobjc-framework-Quartz"):
        mac._quartz()
    with pytest.raises(RuntimeError, match="pyobjc-framework-Cocoa"):
        mac._appkit()
    with pytest.raises(RuntimeError, match="pyobjc"):
        mac.get_platform().warp_pointer(10, 20)


def test_windows_native_entry_names_the_os_requirement():
    import periflow.input.windows as win

    with pytest.raises(RuntimeError, match="requires Windows"):
        win._user32()
    with pytest.raises(RuntimeError, match="requires Windows"):
        win.get_platform().warp_pointer(10, 20)
