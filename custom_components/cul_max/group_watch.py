"""Find devices that follow the group of another room.

Every device in range that carries a MAX! group follows the commands sent with
that group. A device cannot report which group it carries, so a leftover from
an earlier setup is only visible by its effect: right after a command for one
room, a device of another room takes over exactly the same target.

This module only holds the bookkeeping; the coordinator decides which devices
belong together and talks to the devices. Times are passed in as seconds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# A device reports its new target within about three minutes.
FOLLOW_WINDOW = 200.0
# A command of its own (or for a linked device) explains a target change.
OWN_COMMAND_WINDOW = 300.0
# Without an open window it takes two matches; once can be coincidence.
MATCHES_NEEDED = 2
# Matches further apart than this do not add up.
MATCH_MAX_AGE = 30 * 86400.0


@dataclass(frozen=True, slots=True)
class GroupCommand:
    """A target temperature that was sent with a group."""

    source: str
    group_id: int
    temperature: float
    sent_at: float


class GroupWatch:
    """Remember group commands and the devices that wrongly followed them."""

    def __init__(self) -> None:
        self._commands: list[GroupCommand] = []
        self._own_commands: dict[str, float] = {}
        # follower address -> what is known about it (stored)
        self.followers: dict[str, dict[str, Any]] = {}
        # old group -> group that replaces it (stored, so a retry continues)
        self.moves: dict[int, int] = {}
        # groups that some device may still carry (stored)
        self.blocked: set[int] = set()

    # -- commands -----------------------------------------------------------

    def note_target_command(self, address: str, now: float) -> None:
        """A target was sent to this device: its change is no surprise."""
        self._own_commands[address] = now

    def note_group_command(self, source: str, group_id: int, temperature: float, now: float) -> None:
        """A target was sent with a group."""
        self._commands = [c for c in self._commands if now - c.sent_at <= FOLLOW_WINDOW]
        self._commands.append(GroupCommand(source, group_id, temperature, now))

    def recently_commanded(self, addresses: set[str], now: float) -> bool:
        """Return whether one of the devices got a target of its own."""
        return any(
            now - self._own_commands[address] <= OWN_COMMAND_WINDOW
            for address in addresses
            if address in self._own_commands
        )

    def matching_command(self, target: float, now: float) -> GroupCommand | None:
        """Return the latest group command with exactly this target."""
        for command in reversed(self._commands):
            if 0 <= now - command.sent_at <= FOLLOW_WINDOW and command.temperature == target:
                return command
        return None

    # -- followers ----------------------------------------------------------

    def note_follower(
        self,
        address: str,
        command: GroupCommand,
        *,
        certain: bool,
        timestamp: float,
        before: dict[str, Any],
    ) -> bool:
        """Count a match; return True when the device is now known to follow."""
        record = self.followers.get(address)
        if (
            record is None
            or record["group"] != command.group_id
            or (not record["confirmed"] and timestamp - record["at"] > MATCH_MAX_AGE)
        ):
            record = {"group": command.group_id, "count": 0, "confirmed": False}
            self.followers[address] = record
        was_confirmed = record["confirmed"]
        record["count"] += 1
        record["at"] = timestamp
        record["source"] = command.source
        record["target"] = command.temperature
        # Several jumps in a row: what the device did before the first counts.
        if not (record.get("before") and before.get("target") == record.get("last_target")):
            record["before"] = before
        record["last_target"] = command.temperature
        record["confirmed"] = was_confirmed or certain or record["count"] >= MATCHES_NEEDED
        if record["confirmed"]:
            self.blocked.add(command.group_id)
        return record["confirmed"] and not was_confirmed

    def confirmed_followers(self, group_id: int) -> list[str]:
        """Return the devices known to follow this group."""
        return sorted(
            address
            for address, record in self.followers.items()
            if record["confirmed"] and record["group"] == group_id
        )

    def confirmed_groups(self) -> set[int]:
        """Return all groups with a known follower."""
        return {r["group"] for r in self.followers.values() if r["confirmed"]}

    def forget(self, address: str) -> None:
        """The device is gone or got a new group, which replaces the old one."""
        self.followers.pop(address, None)
        self._own_commands.pop(address, None)

    # -- storage ------------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """Return the data to store."""
        return {
            "followers": {address: dict(record) for address, record in self.followers.items()},
            "moves": {str(old): new for old, new in self.moves.items()},
            "blocked": sorted(self.blocked),
        }

    def load(self, data: Any) -> None:
        """Restore stored data; anything malformed is dropped."""
        if not isinstance(data, dict):
            return
        for address, record in (data.get("followers") or {}).items():
            try:
                self.followers[str(address).upper()] = {
                    **record,
                    "group": int(record["group"]),
                    "count": int(record["count"]),
                    "confirmed": bool(record["confirmed"]),
                    "at": float(record["at"]),
                    "target": float(record["target"]),
                    "source": str(record["source"]),
                }
            except (KeyError, TypeError, ValueError):
                continue
        for old, new in (data.get("moves") or {}).items():
            if str(old).isdigit() and isinstance(new, int):
                self.moves[int(old)] = new
        self.blocked = {g for g in data.get("blocked") or [] if isinstance(g, int)}
