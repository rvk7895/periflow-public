"""EdgeTrigger: pinned pressure banks, corner dead zones, cooldown, entry grace.

The mechanism under test (core.EdgeTrigger's docstring is the contract):
every platform reports positions clamped at the wall, one report per
mouse event, so a push against the wall is visible only as reports that
keep arriving at a pinned position. Each pinned report banks one pixel
of pressure; overshoot_px=40 fires after 40 of them.
"""
from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from periflow.input.core import BOTTOM, LEFT, RIGHT, TOP, EdgeEvent, EdgeTrigger

W, H = 100, 100
MID_X, MID_Y = 50, 50


def pinned(trigger, x, y, count, t0=0.0, step=0.001):
    """Feed `count` reports pinned at (x, y); collect the fired events."""
    fired = []
    for i in range(count):
        event = trigger.feed(x, y, t0 + i * step)
        if event is not None:
            fired.append(event)
    return fired


def test_overshoot_needs_the_full_count_of_reports():
    trigger = EdgeTrigger(W, H)
    for i in range(39):
        assert trigger.feed(99, MID_Y, i * 0.001) is None
    # the 40th pinned report is the one that fires
    assert trigger.feed(99, MID_Y, 39 * 0.001) == EdgeEvent(edge=RIGHT, x=99, y=MID_Y)


@pytest.mark.parametrize(
    "x,y,edge,ex,ey",
    [
        (0, MID_Y, LEFT, 0, MID_Y),
        (99, MID_Y, RIGHT, 99, MID_Y),
        (MID_X, 0, TOP, MID_X, 0),
        (MID_X, 99, BOTTOM, MID_X, 99),
    ],
)
def test_every_edge_fires(x, y, edge, ex, ey):
    trigger = EdgeTrigger(W, H)
    assert pinned(trigger, x, y, 40) == [EdgeEvent(edge=edge, x=ex, y=ey)]


def test_consecutive_identical_reports_are_the_fire_mechanism():
    # a pinned pointer emits exactly this: the same position, over and over
    trigger = EdgeTrigger(W, H)
    seen = [trigger.feed(99, MID_Y, i * 0.001) for i in range(40)]
    assert all(event is None for event in seen[:-1])
    assert seen[-1] == EdgeEvent(edge=RIGHT, x=99, y=MID_Y)


def test_resting_at_the_wall_never_fires():
    trigger = EdgeTrigger(W, H)
    assert pinned(trigger, 99, MID_Y, 39) == []
    # a resting mouse sends no reports at all, so nothing more is banked.
    # But the bank must also go stale, so a much later stray report cannot
    # finish the push on its own:
    assert trigger.feed(99, MID_Y, 100.0) is None
    # ...and a fresh full push is needed again (this report banked 1).
    assert pinned(trigger, 99, MID_Y, 38, t0=100.001) == []
    assert [e.edge for e in pinned(trigger, 99, MID_Y, 1, t0=100.039)] == [RIGHT]


def test_leaving_the_wall_drops_the_bank():
    trigger = EdgeTrigger(W, H)
    pinned(trigger, 99, MID_Y, 39)  # 39/40 banked
    assert trigger.feed(90, MID_Y, 0.039) is None  # off the wall
    # a fresh approach needs the full count again
    assert pinned(trigger, 99, MID_Y, 39, t0=0.04) == []
    assert [e.edge for e in pinned(trigger, 99, MID_Y, 1, t0=0.079)] == [RIGHT]


@pytest.mark.parametrize(
    "x,y",
    [
        (99, 0), (99, 15),  # right wall, top corner zone
        (99, 99), (99, 84),  # right wall, bottom corner zone
        (0, 5), (0, 95),  # left wall, both corner zones
        (0, 0), (15, 0),  # top wall, left corner zone
        (99, 0), (85, 0),  # top wall, right corner zone
        (5, 99), (94, 99),  # bottom wall, both corner zones
    ],
)
def test_corners_are_dead_zones(x, y):
    trigger = EdgeTrigger(W, H)  # corner_deadzone=16
    assert pinned(trigger, x, y, 200) == []


def test_deadzone_boundary_values_are_live():
    trigger = EdgeTrigger(W, H)
    # first/last live rows and columns just outside the 16 px dead zones
    assert [e.edge for e in pinned(trigger, 99, 16, 40)] == [RIGHT]
    assert [e.edge for e in pinned(trigger, 99, 83, 40, t0=1.0)] == [RIGHT]
    assert [e.edge for e in pinned(trigger, 0, 16, 40, t0=2.0)] == [LEFT]
    assert [e.edge for e in pinned(trigger, 0, 83, 40, t0=3.0)] == [LEFT]
    assert [e.edge for e in pinned(trigger, 16, 99, 40, t0=4.0)] == [BOTTOM]
    assert [e.edge for e in pinned(trigger, 83, 99, 40, t0=5.0)] == [BOTTOM]


def test_mid_screen_reports_never_fire():
    trigger = EdgeTrigger(W, H)
    for i in range(200):
        assert trigger.feed(30 + (i % 40), 30 + (i % 40), i * 0.001) is None


@pytest.mark.parametrize(
    "x,y,edge,ex,ey",
    [
        (150, MID_Y, RIGHT, 99, MID_Y),
        (-7, MID_Y, LEFT, 0, MID_Y),
        (MID_X, -3, TOP, MID_X, 0),
        (MID_X, 250, BOTTOM, MID_X, 99),
    ],
)
def test_out_of_range_positions_count_as_pinned_beyond(x, y, edge, ex, ey):
    # the documented convention: x <= 0 is left, x >= width-1 is right,
    # y likewise; the EdgeEvent payload is clamped back into the desktop.
    trigger = EdgeTrigger(W, H)
    assert pinned(trigger, x, y, 40) == [EdgeEvent(edge=edge, x=ex, y=ey)]


def test_cooldown_separates_two_fires():
    trigger = EdgeTrigger(W, H)
    first = pinned(trigger, 99, MID_Y, 40)  # fires at t = 0.039
    assert len(first) == 1
    # a full second push inside the cooldown window is swallowed...
    assert pinned(trigger, 99, MID_Y, 40, t0=0.04) == []
    # ...and the swallow consumed the bank: one extra report cannot fire
    assert trigger.feed(99, MID_Y, 0.08) is None
    # once the cooldown has passed, a fresh push fires again
    second = pinned(trigger, 99, MID_Y, 40, t0=0.5)
    assert [e.edge for e in second] == [RIGHT]


def test_entry_grace_blocks_the_landing_edge():
    trigger = EdgeTrigger(W, H)
    trigger.notify_switched(now=0.0)  # a switch just landed; grace until 0.5
    # pinned on the entry edge, pushing hard straight through the grace
    assert pinned(trigger, 99, MID_Y, 100, t0=0.001) == []
    # after the grace expires, a genuine push fires normally
    fired = pinned(trigger, 99, MID_Y, 40, t0=0.6)
    assert [e.edge for e in fired] == [RIGHT]


def test_entry_grace_covers_every_edge():
    trigger = EdgeTrigger(W, H)
    trigger.notify_switched(now=0.0)
    assert pinned(trigger, 0, MID_Y, 60, t0=0.01) == []
    assert pinned(trigger, MID_X, 0, 60, t0=0.05) == []
    assert pinned(trigger, MID_X, 99, 60, t0=0.1) == []


def test_notify_switched_drops_banked_pressure():
    trigger = EdgeTrigger(W, H)
    pinned(trigger, 99, MID_Y, 39)  # 39/40 banked
    trigger.notify_switched(now=0.1)  # grace until 0.6; bank dropped
    # ten reports after the grace: without the drop these would reach 49
    assert pinned(trigger, 99, MID_Y, 10, t0=0.7) == []
    fired = pinned(trigger, 99, MID_Y, 30, t0=0.71)
    assert [e.edge for e in fired] == [RIGHT]


def test_zero_entry_grace_disables_the_hold():
    trigger = EdgeTrigger(W, H, entry_grace_s=0.0)
    trigger.notify_switched(now=0.0)
    assert [e.edge for e in pinned(trigger, 99, MID_Y, 40)] == [RIGHT]


def test_documented_defaults_on_realistic_geometry():
    trigger = EdgeTrigger(1920, 1080)
    assert pinned(trigger, 1919, 540, 39) == []
    fired = pinned(trigger, 1919, 540, 1, t0=0.039)
    assert fired == [EdgeEvent(edge=RIGHT, x=1919, y=540)]


def test_edge_event_is_frozen():
    event = EdgeEvent(edge=LEFT, x=0, y=MID_Y)
    with pytest.raises(FrozenInstanceError):
        event.x = 5  # type: ignore[misc]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"corner_deadzone": -1},
        {"overshoot_px": 0},
        {"cooldown_s": -0.1},
        {"entry_grace_s": -1.0},
    ],
)
def test_bad_parameters_are_rejected(kwargs):
    with pytest.raises(ValueError):
        EdgeTrigger(W, H, **kwargs)


@pytest.mark.parametrize("width,height", [(0, 100), (100, 0), (-1, -1)])
def test_bad_dimensions_are_rejected(width, height):
    with pytest.raises(ValueError):
        EdgeTrigger(width, height)


def test_weighted_reports_fire_on_banked_pressure_not_report_count():
    # macOS: four sparse events with large outward deltas must be enough.
    from periflow.input.core import EdgeTrigger

    trig = EdgeTrigger(4360, 1440)
    assert trig.feed(4359, 700, 0.000, pressure=18) is None  # one flick: no
    assert trig.feed(4359, 703, 0.010, pressure=21) is None  # 39 banked
    event = trig.feed(4359, 705, 0.020, pressure=14)
    assert event is not None and event.edge == "right"


def test_pressure_below_one_still_banks_one():
    from periflow.input.core import EdgeTrigger

    trig = EdgeTrigger(100, 100, overshoot_px=2)
    assert trig.feed(99, 50, 0.0, pressure=0) is None
    assert trig.feed(99, 50, 0.01, pressure=0) is not None
