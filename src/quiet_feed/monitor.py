"""Decides what can be said about a log source, and what cannot.

There are two independent kinds of evidence. Events come through the log pipeline. Heartbeats take
another way and say how many events the source has made. Comparing the two shows whether silence
means that nothing happened or that something is missing.

Nothing here reads a clock. Every signal says when it arrived, and every question says when it is
asked.
"""

from bisect import bisect_right, insort
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum

MINUTE = 60.0
GRACE = 2 * MINUTE  # A normal delay on the way.
HEARTBEAT_GAP = 3 * MINUTE  # Heartbeats come every minute, and one or two may get lost.
RECENT = 10 * MINUTE
DEADLINE = 30 * MINUTE  # What is still missing after this is called lost.
LOOKBACK = 45 * MINUTE
ENOUGH = 3  # Fewer missing or unreadable events than this are not an alarm.
MANY = 0.1  # The share of unreadable events that is.


class Status(StrEnum):
    HEALTHY = "healthy"
    QUIET = "quiet"
    DELAYED = "delayed"
    DROPPED = "dropped"
    MALFORMED = "malformed"
    UNKNOWN = "unknown"

    @property
    def alarm(self) -> bool:
        return self not in (Status.HEALTHY, Status.QUIET)


@dataclass(frozen=True)
class Verdict:
    status: Status
    reason: str
    missing: int = 0


@dataclass(order=True, frozen=True)
class Beat:
    at: float  # On the clock of the source.
    made: int  # Events since the source started.
    arrived: float


@dataclass
class Source:
    beats: list[Beat] = field(default_factory=list)  # By the source's clock.
    ids: set[str] = field(default_factory=set)
    events: list[float] = field(default_factory=list)  # Times of different events, sorted.
    arrivals: list[tuple[float, float]] = field(default_factory=list)  # Arrival and real delay.
    unreadable: list[float] = field(default_factory=list)
    latest: float = float("-inf")

    def slow_by(self) -> float:
        """How far the clock of the source is behind, or ahead if negative.

        A heartbeat takes no time worth mentioning, but one of them may be late.
        """
        return min((b.arrived - b.at for b in self.beats[-3:]), default=0.0)

    def gaps(self) -> list[tuple[Beat, int, int]]:
        """What happened before each heartbeat since the last: events made, and those missing.

        An unreadable event did arrive, but nobody knows which one it was. It explains one missing
        event from the time before it arrived, and the latest such gap is the most likely one.
        """
        made: list[int] = []
        missing: list[int] = []
        open_gaps: list[int] = []
        starts = [b.arrived for b in self.beats]
        position = bisect_right(self.unreadable, starts[0]) if starts else 0
        for i, (before, after) in enumerate(zip(self.beats, self.beats[1:], strict=False)):
            # The count starts again when the source restarts.
            made.append(max(0, after.made - before.made))
            got = bisect_right(self.events, after.at) - bisect_right(self.events, before.at)
            missing.append(max(0, made[i] - got))
            open_gaps.append(i)
            until = starts[i + 1] if i + 2 < len(starts) else float("inf")
            while position < len(self.unreadable) and self.unreadable[position] <= until:
                position += 1
                while open_gaps and missing[open_gaps[-1]] == 0:
                    open_gaps.pop()
                if open_gaps:
                    missing[open_gaps[-1]] -= 1
        return list(zip(self.beats[1:], made, missing, strict=True))


class Monitor:
    def __init__(self) -> None:
        self._sources: dict[str, Source] = defaultdict(Source)

    @property
    def sources(self) -> list[str]:
        return sorted(self._sources)

    def _source(self, name: str, arrived: float) -> Source:
        source = self._sources[name]
        source.latest = max(source.latest, arrived)
        return source

    def heartbeat(self, name: str, at: float, made: int, arrived: float | None = None) -> None:
        """Signals must be reported in the order of their arrival."""
        beat = Beat(at, made, at if arrived is None else arrived)
        source = self._source(name, beat.arrived)
        beats = source.beats
        i = bisect_right(beats, beat)
        if i < len(beats) and beat.arrived > beats[-1].arrived:
            # It is dated earlier than one that came before. If it was only overtaken on its way,
            # its count fits between its neighbours and it is not that late. Otherwise the clock
            # was set back. Times from before and after cannot be compared: start again.
            fits = (beats[i - 1].made if i else 0) <= made <= beats[i].made
            if not fits or beats[-1].at - at > HEARTBEAT_GAP:
                source.beats, source.events, source.arrivals = [], [], []
        insort(source.beats, beat)

    def event(self, name: str, id: str, at: float, arrived: float) -> None:
        source = self._source(name, arrived)
        if id in source.ids:  # Delivered twice. Counting it again would hide a loss.
            return
        source.ids.add(id)
        insort(source.events, at)
        insort(source.arrivals, (arrived, arrived - at - source.slow_by()))

    def unreadable(self, name: str, arrived: float) -> None:
        insort(self._source(name, arrived).unreadable, arrived)

    def verdict(self, name: str, now: float) -> Verdict:
        source = self._sources.get(name)
        if source is None:
            return Verdict(Status.UNKNOWN, "nothing was ever received")
        if source.latest > now:
            raise ValueError("signals from after this moment are known, so it is in the past")

        # Compare counts between neighbouring heartbeats, on the source's own clock.
        missing = overtaken = expired = made_recently = 0
        counted_recently = False
        newest = source.events[-1] if source.events else float("-inf")
        for beat, made, gone in source.gaps():
            age = now - beat.arrived
            if age > LOOKBACK:
                continue
            if age <= RECENT:
                counted_recently = True
                made_recently += made
            if age < GRACE:
                continue
            missing += gone
            overtaken += gone if beat.at < newest - GRACE else 0
            expired += gone if age >= DEADLINE else 0

        recent = source.arrivals[bisect_right(source.arrivals, (now - RECENT, float("inf"))) :]
        bad_recently = len(source.unreadable) - bisect_right(source.unreadable, now - RECENT)
        late = [delay for _, delay in recent if delay > GRACE]

        if bad_recently >= ENOUGH and bad_recently >= MANY * (bad_recently + len(recent)):
            share = f"{bad_recently} of the last {bad_recently + len(recent)}"
            return Verdict(Status.MALFORMED, f"{share} events cannot be read", missing)
        # Late events excuse missing ones, but not those that are missing for much longer.
        if expired >= ENOUGH and sum(delay >= DEADLINE for delay in late) < 2:
            reason = (
                f"{missing} events are missing, {expired} for over {DEADLINE / MINUTE:.0f} minutes"
            )
            return Verdict(Status.DROPPED, reason, missing)
        # Before calling anything lost: as long as late events come in, more of them may.
        if len(late) >= 2 and (missing >= ENOUGH or len(late) >= len(recent) / 2):
            middle = sorted(late)[len(late) // 2] / MINUTE
            return Verdict(
                Status.DELAYED, f"events arrive about {middle:.0f} minutes late", missing
            )
        if overtaken >= ENOUGH:
            reason = f"{overtaken} events are missing, although newer ones have arrived"
            return Verdict(Status.DROPPED, reason, missing)
        if not source.beats or now - max(b.arrived for b in source.beats[-5:]) > HEARTBEAT_GAP:
            if recent and now - recent[-1][0] <= HEARTBEAT_GAP:
                reason = "events arrive, but without heartbeats it cannot be checked if all do"
            else:
                reason = "neither events nor heartbeats arrive: idle, switched off or cut off"
            return Verdict(Status.UNKNOWN, reason, missing)
        if missing >= ENOUGH:
            reason = f"{missing} events are missing, too early to say if late or lost"
            return Verdict(Status.UNKNOWN, reason, missing)
        if not counted_recently:
            return Verdict(
                Status.UNKNOWN, "there are not enough heartbeats to compare yet", missing
            )
        if made_recently == 0:
            return Verdict(Status.QUIET, "the source is running and made no events", missing)
        return Verdict(Status.HEALTHY, "the events arrive", missing)

    def forget(self, now: float) -> None:
        """Drops what no later question can need."""
        for source in self._sources.values():
            keep = [b for b in source.beats if b.arrived >= now - 2 * LOOKBACK]
            source.beats = keep or source.beats[-1:]
            old = now - 2 * LOOKBACK
            source.arrivals = source.arrivals[bisect_right(source.arrivals, (old, 0.0)) :]
            source.unreadable = source.unreadable[bisect_right(source.unreadable, old) :]
