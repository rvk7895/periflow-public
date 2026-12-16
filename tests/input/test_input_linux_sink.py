"""UinputKeySink: build from caps, inject, release held keys on stop."""
from __future__ import annotations

import pytest

from periflow.input import KeyEvent
from periflow.input.linux import LinuxPlatform

EV_KEY = 0x01
EV_MSC = 0x04
KEY_A = 30
KEY_S = 31
MSC_SCAN = 4


def test_builds_the_uinput_keyboard_from_caps(fake_evdev):
    sink = LinuxPlatform(evdev=fake_evdev).open_key_sink()
    caps = ((EV_KEY, KEY_S), (EV_KEY, KEY_A), (EV_MSC, MSC_SCAN))
    sink.start(caps)
    uinput = fake_evdev.uinputs[0]
    assert uinput.events == {EV_KEY: [KEY_A, KEY_S], EV_MSC: [MSC_SCAN]}
    assert uinput.name == "periflow keyboard"


def test_injects_each_event_then_a_syn(fake_evdev):
    sink = LinuxPlatform(evdev=fake_evdev).open_key_sink()
    sink.start(((EV_KEY, KEY_A),))
    uinput = fake_evdev.uinputs[0]

    sink.key_event(KeyEvent(t=EV_KEY, c=KEY_A, v=1))
    assert uinput.writes == [(EV_KEY, KEY_A, 1)]
    assert uinput.syns == 1

    sink.key_event(KeyEvent(t=EV_KEY, c=KEY_A, v=0))
    assert uinput.writes == [(EV_KEY, KEY_A, 1), (EV_KEY, KEY_A, 0)]
    assert uinput.syns == 2


def test_requires_start(fake_evdev):
    sink = LinuxPlatform(evdev=fake_evdev).open_key_sink()
    with pytest.raises(RuntimeError, match="start"):
        sink.key_event(KeyEvent(t=EV_KEY, c=KEY_A, v=1))
    sink.stop()  # stop before start is a harmless no-op


def test_start_twice_raises(fake_evdev):
    sink = LinuxPlatform(evdev=fake_evdev).open_key_sink()
    sink.start(((EV_KEY, KEY_A),))
    with pytest.raises(RuntimeError, match="already started"):
        sink.start(((EV_KEY, KEY_A),))
    sink.stop()


def test_stop_injects_keyups_for_held_keys_before_closing(fake_evdev):
    sink = LinuxPlatform(evdev=fake_evdev).open_key_sink()
    sink.start(((EV_KEY, KEY_A), (EV_KEY, KEY_S), (EV_MSC, MSC_SCAN)))
    sink.key_event(KeyEvent(t=EV_KEY, c=KEY_A, v=1))
    sink.key_event(KeyEvent(t=EV_KEY, c=KEY_S, v=1))
    sink.key_event(KeyEvent(t=EV_MSC, c=MSC_SCAN, v=4))

    sink.stop()
    uinput = fake_evdev.uinputs[0]
    # held keys get key-up; a scan-code event is not a key and gets nothing
    assert (EV_KEY, KEY_A, 0) in uinput.writes
    assert (EV_KEY, KEY_S, 0) in uinput.writes
    assert not any(t == EV_MSC and v == 0 for t, _, v in uinput.writes)
    assert uinput.closed

    # and the key-ups land before the close
    close_at = uinput.log.index(("uinput-close",))
    assert uinput.log.index(("uinput-write", EV_KEY, KEY_A, 0)) < close_at
    assert uinput.log.index(("uinput-write", EV_KEY, KEY_S, 0)) < close_at


def test_stop_is_idempotent_and_the_sink_restarts(fake_evdev):
    sink = LinuxPlatform(evdev=fake_evdev).open_key_sink()
    sink.start(((EV_KEY, KEY_A),))
    sink.stop()
    sink.stop()  # idempotent
    sink.start(((EV_KEY, KEY_A),))  # a fresh uinput device
    assert len(fake_evdev.uinputs) == 2
    sink.stop()
