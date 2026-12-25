"""Asks the monitor and simple silence timers the same question once a minute, and keeps score."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from quiet_feed.monitor import LOOKBACK, MINUTE, Monitor, Status
from quiet_feed.simulate import DAY, FAULTS, RATES, Beat, Day, day

TIMERS = (5, 15, 60)  # Minutes of silence before the alarm.
WARM_UP = 5  # Minutes at the start of a day in which nobody can know much.


@dataclass
class Kind:
    count: int = 0
    noticed: int = 0
    delays: list[float] = field(default_factory=list)  # Minutes until the first alarm.
    names: Counter[Status] = field(default_factory=Counter)  # In how many faults it was said.

    def named_as(self, status: Status) -> float:
        return self.names[status] / self.count if self.count else 0.0


@dataclass
class Score:
    kinds: dict[str, Kind] = field(default_factory=lambda: {kind: Kind() for kind in FAULTS})
    false_alarms: int = 0
    minutes: int = 0  # In which an alarm would have been false.

    @property
    def false_alarms_per_day(self) -> float:
        """Per source and 24 hours."""
        return self.false_alarms / (self.minutes / (24 * 60)) if self.minutes else 0.0


@dataclass
class Result:
    monitor: Score
    timers: dict[int, Score]


Answers = dict[str, list[Status]]


def ask(run: Day) -> tuple[Answers, dict[int, Answers]]:
    """One answer per source and minute, each from what had arrived by then."""
    monitor = Monitor()
    answers: Answers = {source: [] for source in RATES}
    timers: dict[int, Answers] = {t: {source: [] for source in RATES} for t in TIMERS}
    last = dict.fromkeys(RATES, 0.0)
    signals = iter(run.signals)
    signal = next(signals, None)
    for minute in range(1, int(DAY / MINUTE) + 1):
        now = minute * MINUTE
        while signal and signal.arrived <= now:
            if isinstance(signal, Beat):
                monitor.heartbeat(signal.source, signal.at, signal.made, signal.arrived)
            else:
                last[signal.source] = signal.arrived  # A timer does not look at the content.
                if signal.readable:
                    monitor.event(signal.source, signal.id, signal.at, signal.arrived)
                else:
                    monitor.unreadable(signal.source, signal.arrived)
            signal = next(signals, None)
        monitor.forget(now)
        for source in RATES:
            answers[source].append(monitor.verdict(source, now).status)
            for t in TIMERS:
                silent = now - last[source] > t * MINUTE
                timers[t][source].append(Status.UNKNOWN if silent else Status.HEALTHY)
    return answers, timers


def keep_score(score: Score, run: Day, answers: Answers) -> None:
    faults = {fault.source: fault for fault in run.faults}
    for source, given in answers.items():
        fault = faults.get(source)
        if fault is None:
            begin = end = float("inf")
        else:
            begin, end = fault.start, fault.end
            if fault.kind not in ("cut off", "heartbeats lost"):
                # Without an event there was nothing to notice.
                hit = [m.at for m in run.made if m.source == source and begin <= m.at < end]
                begin = min(hit, default=end)
            if begin < end:
                kind = score.kinds[fault.kind]
                kind.count += 1
                during = [
                    (i + 1) * MINUTE
                    for i, status in enumerate(given)
                    if status.alarm and begin <= (i + 1) * MINUTE < end
                ]
                if during:
                    kind.noticed += 1
                    kind.delays.append((during[0] - begin) / MINUTE)
                kind.names.update(
                    {
                        status
                        for i, status in enumerate(given)
                        if begin <= (i + 1) * MINUTE < end + LOOKBACK
                    }
                )
        # What a fault leaves behind is not a false alarm: the events really are late or lost.
        before = False
        for i, status in enumerate(given):
            now = (i + 1) * MINUTE
            after_fault = fault and fault.start <= now < fault.end + 2 * LOOKBACK
            if after_fault or i < WARM_UP:
                before = False
                continue
            score.minutes += 1
            score.false_alarms += status.alarm and not before
            before = status.alarm


def evaluate(seeds: Iterable[int], faults: bool = True) -> Result:
    result = Result(Score(), {t: Score() for t in TIMERS})
    for seed in seeds:
        run = day(seed, faults)
        answers, timers = ask(run)
        keep_score(result.monitor, run, answers)
        for t in TIMERS:
            keep_score(result.timers[t], run, timers[t])
    return result
