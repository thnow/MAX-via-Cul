"""Recognising devices that follow the group of another room (bookkeeping)."""

from __future__ import annotations

import json

from custom_components.cul_max.group_watch import (
    FOLLOW_WINDOW,
    MATCH_MAX_AGE,
    OWN_COMMAND_WINDOW,
    GroupWatch,
)

SOURCE = "02B6DA"
BATHROOM = "07BCAF"
BEFORE = {"target": 19.0, "mode": 0, "window_open": False}


def follow(watch: GroupWatch, at: float, *, certain: bool = False, group: int = 2) -> bool:
    watch.note_group_command(SOURCE, group, 21.0, at)
    command = watch.matching_command(21.0, at + 60)
    assert command is not None
    return watch.note_follower(BATHROOM, command, certain=certain, timestamp=at, before=BEFORE)


def test_two_matches_are_needed_without_an_open_window() -> None:
    watch = GroupWatch()
    assert follow(watch, 1000.0) is False
    assert watch.confirmed_groups() == set()
    assert follow(watch, 5000.0) is True
    assert watch.confirmed_followers(2) == [BATHROOM]
    assert watch.blocked == {2}
    assert follow(watch, 9000.0) is False  # already known: reported once


def test_one_match_is_enough_with_an_open_window() -> None:
    watch = GroupWatch()
    assert follow(watch, 1000.0, certain=True) is True


def test_old_or_different_matches_do_not_add_up() -> None:
    watch = GroupWatch()
    follow(watch, 1000.0)
    assert follow(watch, 1001.0 + MATCH_MAX_AGE) is False
    assert follow(watch, 2000.0 + MATCH_MAX_AGE, group=5) is False


def test_only_the_same_target_within_the_window_matches() -> None:
    watch = GroupWatch()
    watch.note_group_command(SOURCE, 2, 21.0, 100.0)
    assert watch.matching_command(20.5, 110.0) is None
    assert watch.matching_command(21.0, 100.0 + FOLLOW_WINDOW) is not None
    assert watch.matching_command(21.0, 101.0 + FOLLOW_WINDOW) is None


def test_own_commands_explain_a_change() -> None:
    watch = GroupWatch()
    watch.note_target_command(BATHROOM, 100.0)
    assert watch.recently_commanded({BATHROOM, "0A0001"}, 100.0 + OWN_COMMAND_WINDOW)
    assert not watch.recently_commanded({BATHROOM}, 101.0 + OWN_COMMAND_WINDOW)
    assert not watch.recently_commanded({"0A0001"}, 100.0)


def test_a_new_group_clears_the_device_but_keeps_the_old_group_blocked() -> None:
    watch = GroupWatch()
    follow(watch, 1000.0, certain=True)
    watch.forget(BATHROOM)
    assert watch.confirmed_groups() == set()
    assert watch.blocked == {2}


def test_storage_round_trip_and_malformed_data() -> None:
    watch = GroupWatch()
    follow(watch, 1000.0, certain=True)
    watch.moves[2] = 20
    restored = GroupWatch()
    restored.load(json.loads(json.dumps(watch.as_dict())))
    assert restored.as_dict() == watch.as_dict()

    broken = GroupWatch()
    broken.load({"followers": {BATHROOM: {"group": "x"}}, "moves": {"a": 1}, "blocked": ["2"]})
    broken.load(None)
    assert broken.as_dict() == {"followers": {}, "moves": {}, "blocked": []}
