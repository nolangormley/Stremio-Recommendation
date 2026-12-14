"""Want-list and "not tonight" rules for the /live picks.

A thumbs-up on /live saves "want" and a thumbs-down is "not tonight": a "pass"
verdict, or a `passAt` timestamp on an existing want so the want is kept. Both
stay recommendable, and both score high, so without these rules the page opens
with titles that the person answered before. A passed title stays away for
PASS_COOLDOWN_DAYS. Want-list titles get at most WANT_CARDS card on screen,
and the first one changes each day.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

PASS_COOLDOWN_DAYS = 14
WANT_CARDS = 1
# The first want-list card walks through this many of the best matching wants, one per day.
WANT_ROTATION = 5
# A day starts at this local hour, as for the Stremio rows (`lib/rotation.js`).
DAY_START_HOUR = 4


@dataclass(frozen=True)
class Marks:
    """The want and pass answers of a group of members, as title indexes."""

    wanted: frozenset[int]
    passed_at: dict[int, datetime]  # The newest pass of each title.


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return at.astimezone(UTC)


def load_marks(profiles: dict[str, dict[str, dict]], members: list[str], index_of: dict[str, int]) -> Marks:
    wanted: set[int] = set()
    passed_at: dict[int, datetime] = {}
    for member in members:
        for title_id, judgement in profiles[member].items():
            index = index_of.get(title_id)
            if index is None:
                continue
            wanted_here = judgement.get("verdict") == "want"
            if wanted_here:
                wanted.add(index)
            # A preserved want records the not-tonight time in `passAt`; a bare
            # pass verdict uses ratedAt. Both cool the title without changing taste.
            at = parse_time(judgement.get("passAt"))
            if at is None and not wanted_here and judgement.get("verdict") == "pass":
                at = parse_time(judgement.get("ratedAt"))
            if at is not None:
                passed_at[index] = max(at, passed_at.get(index, at))
    return Marks(wanted=frozenset(wanted), passed_at=passed_at)


def cooling(marks: Marks, now: datetime) -> list[int]:
    """The titles passed less than PASS_COOLDOWN_DAYS before `now`."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    limit = now - timedelta(days=PASS_COOLDOWN_DAYS)
    return [index for index, at in marks.passed_at.items() if at > limit]


def day_number(now: datetime) -> int:
    return (now.astimezone() - timedelta(hours=DAY_START_HOUR)).date().toordinal()


def rotate_wants(wants: list[int], day: int) -> list[int]:
    """`wants` (best first) with a different one of the first WANT_ROTATION in front each day."""
    if not wants:
        return wants
    start = day % min(len(wants), WANT_ROTATION)
    return wants[start:] + wants[:start]
