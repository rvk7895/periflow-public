"""warp_pointer, the platform entry points, and the no-evdev error path."""
from __future__ import annotations

import logging
import sys
import time

import pytest

from periflow.input.core import EV_KEY
from periflow.input.linux import (
    ABS_X,
    ABS_Y,
    BTN_LEFT,
    EV_ABS,
    LinuxPlatform,
    get_platform,
)

KEY_A = 30


def test_warp_before_any_feed_is_open_raises(fake_evdev):
    platform = LinuxPlatform(evdev=fake_evdev)
    with pytest.raises(RuntimeError, match="open_pointer_feed"):
        platform.warp_pointer(10, 10)


def test_warp_builds_a_virtual_abs_pointer(fake_evdev):
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3")
    platform = LinuxPlatform(evdev=fake_evdev)
    platform.open_pointer_feed("MX Master 3", 800, 600)

    platform.warp_pointer(5, 7)
    uinput = fake_evdev.uinputs[0]
    # BTN_LEFT is registered so compositors treat the device as a pointer;
    # ABS_X/ABS_Y range over the desktop with their AbsInfo inline in the
    # events dict (evdev 2.0), so a warp coordinate IS a screen coordinate
    # (min 0, max width-1 / height-1).
    assert uinput.events == {
        EV_ABS: [
            (ABS_X, fake_evdev.AbsInfo(0, 0, 799, 0, 0, 0)),
            (ABS_Y, fake_evdev.AbsInfo(0, 0, 599, 0, 0, 0)),
        ],
        EV_KEY: [BTN_LEFT],
    }
    assert uinput.name == "periflow pointer"
    assert uinput.writes == [(EV_ABS, ABS_X, 5), (EV_ABS, ABS_Y, 7)]
    assert uinput.syns == 1


def test_warp_reuses_one_virtual_pointer(fake_evdev):
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3")
    platform = LinuxPlatform(evdev=fake_evdev)
    platform.open_pointer_feed("MX Master 3", 800, 600)

    platform.warp_pointer(1, 2)
    platform.warp_pointer(3, 4)
    assert len(fake_evdev.uinputs) == 1
    assert fake_evdev.uinputs[0].writes == [
        (EV_ABS, ABS_X, 1),
        (EV_ABS, ABS_Y, 2),
        (EV_ABS, ABS_X, 3),
        (EV_ABS, ABS_Y, 4),
    ]


def test_warp_clamps_into_the_desktop(fake_evdev):
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3")
    platform = LinuxPlatform(evdev=fake_evdev)
    platform.open_pointer_feed("MX Master 3", 800, 600)

    platform.warp_pointer(-20, 9999)
    assert fake_evdev.uinputs[0].writes == [(EV_ABS, ABS_X, 0), (EV_ABS, ABS_Y, 599)]


def test_platform_close_closes_the_warp_pointer(fake_evdev):
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3")
    platform = LinuxPlatform(evdev=fake_evdev)
    platform.open_pointer_feed("MX Master 3", 800, 600)
    platform.warp_pointer(1, 2)

    platform.close()
    assert fake_evdev.uinputs[0].closed

    platform.warp_pointer(3, 4)  # builds a fresh device afterwards
    assert len(fake_evdev.uinputs) == 2


def test_get_platform_satisfies_the_protocol_shape():
    platform = get_platform()
    assert isinstance(platform, LinuxPlatform)
    for name in (
        "open_pointer_feed",
        "open_keyboard_source",
        "open_key_sink",
        "warp_pointer",
    ):
        assert callable(getattr(platform, name)), name


def test_linux_module_imports_without_evdev():
    # evdev is genuinely absent on this machine; importing the module at
    # all proves nothing at module scope needs it.
    from periflow.input import linux as module

    assert callable(module.get_platform)


def test_missing_evdev_error_names_the_pip_extra(monkeypatch, caplog):
    # "evdev" absent from sys.modules -> `import evdev` raises ImportError
    monkeypatch.setitem(sys.modules, "evdev", None)
    platform = LinuxPlatform()

    # constructing the adapters is fine; the native call names the extra
    sink = platform.open_key_sink()
    with pytest.raises(RuntimeError, match=r"periflow\[linux\]"):
        sink.start(((EV_KEY, KEY_A),))

    # the feed finds its node on the reader thread now, so the same
    # error surfaces as a logged, one-time failure - not an unhandled
    # thread death and not an endless silent rescan.
    feed = platform.open_pointer_feed("MX Master 3", 100, 100)
    with caplog.at_level(logging.ERROR, logger="periflow.input.linux"):
        feed.start(lambda *a: None)
        deadline = time.monotonic() + 5
        while "periflow[linux]" not in caplog.text and time.monotonic() < deadline:
            time.sleep(0.01)
    assert "periflow[linux]" in caplog.text, "the feed must say how to fix evdev"
    assert feed._thread is not None and not feed._thread.is_alive()

    # and get_platform() itself never imports evdev
    assert callable(get_platform().warp_pointer)


def test_warp_moves_the_feed_model_with_the_cursor(fake_evdev):
    # I4: the model kept its pre-switch position, so the next exit sent the
    # peer a stale y (the cursor jumped when coming back).
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3")
    platform = LinuxPlatform(evdev=fake_evdev)
    feed = platform.open_pointer_feed("MX Master 3", 800, 600)
    platform.warp_pointer(0, 450)
    assert feed._tracker.position == (0, 450)
    platform.warp_pointer(5000, -3)  # clamped like the cursor
    assert feed._tracker.position == (799, 0)
