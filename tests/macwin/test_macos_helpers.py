"""Behavioral tests of the pure helpers in periflow/input/macos.py.

No native imports happen here: every test drives the pure dispatch and
translation functions with fake CGEventTap values. The stop() tests call
the source's stop() before it was ever started (tap is None), which is
the one path through stop() that touches no native code.
"""
from __future__ import annotations

import logging

from periflow.input import KeyEvent
from periflow.input import keymaps as km
from periflow.input import macos as mac
from periflow.messages import EV_KEY


def test_translate_key_down_and_up():
    held = km.HeldKeys()
    ev = mac.mac_translate_key_event(mac._ET_KEY_DOWN, 0x00, 0, 0, held)
    assert ev == KeyEvent(EV_KEY, km.KEY_A, 1)
    assert held.codes() == (km.KEY_A,)
    ev = mac.mac_translate_key_event(mac._ET_KEY_UP, 0x00, 0, 0, held)
    assert ev == KeyEvent(EV_KEY, km.KEY_A, 0)
    assert held.codes() == ()


def test_translate_unknown_keycode_is_none():
    held = km.HeldKeys()
    assert mac.mac_translate_key_event(mac._ET_KEY_DOWN, 0x7F, 0, 0, held) is None
    assert held.codes() == ()


def test_translate_flags_changed():
    held = km.HeldKeys()
    ev = mac.mac_translate_key_event(
        mac._ET_FLAGS_CHANGED, 0x38, 0x00020000, 0, held
    )
    assert ev == KeyEvent(EV_KEY, km.KEY_LEFTSHIFT, 1)
    assert held.codes() == (km.KEY_LEFTSHIFT,)
    ev = mac.mac_translate_key_event(mac._ET_FLAGS_CHANGED, 0x38, 0, 0, held)
    assert ev == KeyEvent(EV_KEY, km.KEY_LEFTSHIFT, 0)
    assert held.codes() == ()


def test_translate_media_key_event():
    held = km.HeldKeys()
    data1 = km.mac_media_data1(0x07, True)  # NX_KEYTYPE_MUTE press
    ev = mac.mac_translate_key_event(mac._ET_MEDIA, 0, 0, data1, held)
    assert ev == KeyEvent(EV_KEY, km.KEY_MUTE, 1)
    data1 = km.mac_media_data1(0x07, False)
    ev = mac.mac_translate_key_event(mac._ET_MEDIA, 0, 0, data1, held)
    assert ev == KeyEvent(EV_KEY, km.KEY_MUTE, 0)
    assert held.codes() == ()


def test_dispatch_inactive_is_transparent():
    """Suppression off: no relay, no bookkeeping, tap must pass events through."""
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    suppress = mac.mac_key_tap_dispatch(
        False, mac._ET_KEY_DOWN, 0x00, 0, 0, held, seen.append
    )
    assert suppress is False
    assert seen == []
    assert held.codes() == ()


def test_dispatch_active_suppresses_and_relays():
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    suppress = mac.mac_key_tap_dispatch(
        True, mac._ET_KEY_DOWN, 0x00, 0, 0, held, seen.append
    )
    assert suppress is True
    assert seen == [KeyEvent(EV_KEY, km.KEY_A, 1)]
    assert held.codes() == (km.KEY_A,)


def test_dispatch_active_suppresses_even_when_untranslatable():
    """The grab is total: an unknown key is still hidden from the local OS."""
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    suppress = mac.mac_key_tap_dispatch(
        True, mac._ET_KEY_DOWN, 0x7F, 0, 0, held, seen.append
    )
    assert suppress is True
    assert seen == []
    assert held.codes() == ()


def test_source_stop_releases_every_held_key():
    """stop() must first emit key-up for each held key, sorted by code."""
    source = mac.MacKeyboardSource()
    source._active = True
    seen: list[KeyEvent] = []
    source._on_event = seen.append
    mac.mac_key_tap_dispatch(
        True, mac._ET_KEY_DOWN, 0x00, 0, 0, source._held, seen.append
    )  # A down
    mac.mac_key_tap_dispatch(
        True, mac._ET_FLAGS_CHANGED, 0x38, 0x00020000, 0, source._held, seen.append
    )  # shift down
    source.stop()
    assert seen[-2:] == [
        KeyEvent(EV_KEY, km.KEY_A, 0),
        KeyEvent(EV_KEY, km.KEY_LEFTSHIFT, 0),
    ]
    assert source._held.codes() == ()


def test_keycode_for_splits_media_from_keystrokes():
    assert mac.mac_keycode_for(km.KEY_A) == (False, 0x00)
    assert mac.mac_keycode_for(km.KEY_DELETE) == (False, 0x75)
    assert mac.mac_keycode_for(km.KEY_MUTE) == (True, 0x07)
    assert mac.mac_keycode_for(km.KEY_VOLUMEUP) == (True, 0x00)
    assert mac.mac_keycode_for(9999) is None


def test_source_and_sink_round_trip_whole_mac_table():
    """Every keyboard-page code the sink can inject is one the source can
    observe again; consumer codes round trip through the media path."""
    for code in km.EVDEV_TO_MAC:
        is_media, native = mac.mac_keycode_for(code)
        if is_media:
            data1 = km.mac_media_data1(native, True)
            ev = mac.mac_translate_key_event(mac._ET_MEDIA, 0, 0, data1, km.HeldKeys())
            assert (ev.c, ev.v) == (code, 1)
        else:
            ev = mac.mac_translate_key_event(
                mac._ET_KEY_DOWN, native, 0, 0, km.HeldKeys()
            )
            assert (ev.c, ev.v) == (code, 1)
            ev = mac.mac_translate_key_event(
                mac._ET_KEY_UP, native, 0, 0, km.HeldKeys()
            )
            assert (ev.c, ev.v) == (code, 0)


def test_mac_caps_are_ev_key_pairs_over_the_whole_table():
    caps = mac.mac_caps()
    assert caps == km.caps_for(km.EVDEV_TO_MAC)
    assert all(t == EV_KEY for t, _code in caps)
    assert km.KEY_MUTE in {c for _t, c in caps}


def test_sink_start_accepts_partial_caps_and_warns(caplog):
    sink = mac.MacKeySink()
    caps = ((1, km.KEY_A), (1, 9999))
    with caplog.at_level(logging.WARNING):
        sink.start(caps)  # one unknown cap is a warning, not a failure
    assert any("cannot inject" in record.message for record in caplog.records)


def test_sink_start_refuses_when_nothing_is_injectable():
    import pytest

    sink = mac.MacKeySink()
    with pytest.raises(ValueError, match="no caps"):
        sink.start(((1, 9999),))


# -- desktop space -------------------------------------------------------------


def test_desktop_union_covers_a_display_above_the_main_one():
    # The real desk: built-in at (0,0) and an LG raised 271 px, to its right.
    rects = [(0, 0, 1800, 1169), (1800, -271, 2560, 1440)]
    assert mac.desktop_union(rects) == (0, -271, 4360, 1440)


def test_desktop_union_covers_a_display_left_of_the_main_one():
    rects = [(0, 0, 1440, 900), (-1920, 100, 1920, 1080)]
    assert mac.desktop_union(rects) == (-1920, 0, 3360, 1180)


def test_desktop_origin_is_cached_and_refreshed():
    layouts = [[(0, 0, 100, 100), (100, -50, 100, 100)], [(0, 0, 100, 100)]]
    calls = []
    now = [0.0]

    def rects():
        calls.append(now[0])
        return layouts[min(len(calls) - 1, 1)]

    origin = mac._DesktopOrigin(rects_fn=rects, clock=lambda: now[0])
    assert origin.get() == (0, -50)
    now[0] = 1.0
    assert origin.get() == (0, -50) and len(calls) == 1  # cached
    now[0] = 2.5
    assert origin.get() == (0, 0)  # the raised display was unplugged


def test_a_failing_layout_read_keeps_the_last_origin():
    state = {"fail": False}

    def rects():
        if state["fail"]:
            raise RuntimeError("boom")
        return [(-10, -20, 50, 50)]

    now = [0.0]
    origin = mac._DesktopOrigin(rects_fn=rects, clock=lambda: now[0])
    assert origin.get() == (-10, -20)
    state["fail"] = True
    now[0] = 5.0
    assert origin.get() == (-10, -20)


# -- wall pressure ---------------------------------------------------------------


def test_a_pinned_push_banks_its_outward_travel():
    # Measured: a push into the LG's right wall, dx ~90 points per event.
    assert mac.mac_wall_pressure(4359, 700, 90, 3, 4360, 1440) == 18
    assert mac.mac_wall_pressure(4360, 700, 90, 3, 4360, 1440) == 18  # past the wall too


def test_mid_screen_and_inward_motion_bank_one():
    assert mac.mac_wall_pressure(2000, 700, 90, 3, 4360, 1440) == 1
    assert mac.mac_wall_pressure(4359, 700, -40, 0, 4360, 1440) == 1


def test_left_top_and_bottom_walls_use_their_own_direction():
    assert mac.mac_wall_pressure(0, 700, -50, 0, 4360, 1440) == 10
    assert mac.mac_wall_pressure(2000, 0, 0, -25, 4360, 1440) == 5
    assert mac.mac_wall_pressure(2000, 1439, 0, 30, 4360, 1440) == 6


def test_unknown_bounds_fall_back_to_one_per_report():
    assert mac.mac_wall_pressure(4359, 700, 90, 0, 0, 0) == 1
