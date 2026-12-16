"""HeldKeys: the stuck-key bookkeeping both sides of the relay use."""
from __future__ import annotations

from periflow.input.core import (
    EV_KEY,
    KEY_DOWN,
    KEY_REPEAT,
    KEY_UP,
    HeldKeys,
)

KEY_A = 30
KEY_S = 31
KEY_LEFTCTRL = 29
EV_MSC = 0x04


def test_down_then_up():
    held = HeldKeys()
    held.note(EV_KEY, KEY_A, KEY_DOWN)
    assert held.held == ((EV_KEY, KEY_A),)
    held.note(EV_KEY, KEY_A, KEY_UP)
    assert held.held == ()


def test_up_without_a_down_is_ignored():
    held = HeldKeys()
    held.note(EV_KEY, KEY_A, KEY_UP)
    assert held.held == ()


def test_repeat_holds_nothing_new():
    held = HeldKeys()
    held.note(EV_KEY, KEY_A, KEY_REPEAT)  # repeat with nothing held
    assert held.held == ()
    held.note(EV_KEY, KEY_A, KEY_DOWN)
    held.note(EV_KEY, KEY_A, KEY_REPEAT)  # repeat of a held key changes nothing
    assert held.held == ((EV_KEY, KEY_A),)


def test_unusual_values_do_not_hold():
    held = HeldKeys()
    held.note(EV_KEY, KEY_A, 4)  # not up/down/repeat; must not count as a press
    assert held.held == ()


def test_non_key_events_are_ignored():
    held = HeldKeys()
    held.note(EV_MSC, KEY_A, 1)  # EV_MSC/MSC_SCAN travels the wire but is not a key
    held.note(0x00, 30, 1)  # EV_SYN
    assert held.held == ()


def test_multiple_keys_are_reported_sorted():
    held = HeldKeys()
    held.note(EV_KEY, KEY_S, KEY_DOWN)
    held.note(EV_KEY, KEY_A, KEY_DOWN)
    held.note(EV_KEY, KEY_LEFTCTRL, KEY_DOWN)
    assert held.held == ((EV_KEY, KEY_LEFTCTRL), (EV_KEY, KEY_A), (EV_KEY, KEY_S))


def test_release_all_emits_sorted_keyups_and_clears():
    held = HeldKeys()
    held.note(EV_KEY, KEY_S, KEY_DOWN)
    held.note(EV_KEY, KEY_A, KEY_DOWN)
    emitted = []
    released = held.release_all(lambda t, c, v: emitted.append((t, c, v)))
    assert emitted == [(EV_KEY, KEY_A, KEY_UP), (EV_KEY, KEY_S, KEY_UP)]
    assert released == ((EV_KEY, KEY_A), (EV_KEY, KEY_S))
    assert held.held == ()


def test_release_all_on_an_empty_set_is_a_noop():
    held = HeldKeys()
    emitted = []
    assert held.release_all(lambda t, c, v: emitted.append((t, c, v))) == ()
    assert emitted == []
