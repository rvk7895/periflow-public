"""PointerTracker: delta integration clamped to the desktop bounds."""
from __future__ import annotations

import pytest

from periflow.input.core import PointerTracker


def test_starts_at_the_center():
    assert PointerTracker(100, 100).position == (50, 50)
    assert PointerTracker(101, 51).position == (50, 25)


def test_feed_integrates_deltas_and_returns_the_position():
    tracker = PointerTracker(100, 100)
    assert tracker.feed(10, -5) == (60, 45)
    assert tracker.feed(0, 5) == (60, 50)
    assert tracker.position == (60, 50)


def test_zero_deltas_change_nothing():
    tracker = PointerTracker(100, 100)
    assert tracker.feed(0, 0) == (50, 50)
    assert tracker.position == (50, 50)


@pytest.mark.parametrize(
    "dx,dy,expected",
    [
        (500, 0, (99, 50)),  # right wall
        (-500, 0, (0, 50)),  # left wall
        (0, 500, (50, 99)),  # bottom wall
        (0, -500, (50, 0)),  # top wall
        (500, 500, (99, 99)),  # bottom-right corner
    ],
)
def test_clamps_at_every_wall(dx, dy, expected):
    tracker = PointerTracker(100, 100)
    assert tracker.feed(dx, dy) == expected


def test_overshoot_is_absorbed_not_carried():
    # the whole point of clamping: pushing past the wall must not leave the
    # model with phantom motion that a later inward move would repay.
    tracker = PointerTracker(100, 100)
    tracker.feed(500, 0)  # pinned right, 450 px swallowed
    assert tracker.feed(-10, 0) == (89, 50)  # comes back exactly 10


def test_many_small_deltas_equal_one_big_one():
    tracker = PointerTracker(100, 100)
    for _ in range(10):
        tracker.feed(5, 3)
    assert tracker.position == (99, 80)


@pytest.mark.parametrize("width,height", [(0, 100), (100, 0), (-5, 100), (100, -1)])
def test_invalid_dimensions_are_rejected(width, height):
    with pytest.raises(ValueError):
        PointerTracker(width, height)


def test_tracker_set_jumps_and_clamps():
    from periflow.input.core import PointerTracker

    t = PointerTracker(100, 50)
    t.set(10, 20)
    assert t.position == (10, 20)
    assert t.feed(-3, 1) == (7, 21)
    t.set(500, -5)
    assert t.position == (99, 0)
