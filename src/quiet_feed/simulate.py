"""An invented day of twelve hours: what the sources made, what went wrong, and what arrived."""

import random
from dataclasses import dataclass

MINUTE = 60.0
DAY = 12 * 60 * MINUTE
# Events per minute while a source is active.
RATES = {
    "firewall": 20.0,
    "dns": 10.0,
    "proxy": 4.0,
    "vpn": 1.0,
    "badge-doors": 0.3,
    "backup": 0.05,
}
FAULTS = ("delay", "stall", "drop part", "drop all", "malformed", "cut off", "heartbeats lost")


@dataclass(frozen=True)
class Made:
    source: str
    id: str
    at: float


@dataclass(frozen=True)
class Event:
    source: str
    id: str
    at: float
    arrived: float
    readable: bool = True


@dataclass(frozen=True)
class Beat:
    source: str
    at: float
    made: int
    arrived: float


@dataclass(frozen=True)
class Fault:
    source: str
    kind: str
    start: float
    end: float


@dataclass(frozen=True)
class Day:
    made: tuple[Made, ...]
    faults: tuple[Fault, ...]
    signals: tuple[Event | Beat, ...]  # In order of arrival.


def day(seed: int, faults: bool = True) -> Day:
    r = random.Random(seed)
    made: list[Made] = []
    broken: list[Fault] = []
    signals: list[Event | Beat] = []
    restarting = r.choice(list(RATES))
    for source, rate in RATES.items():
        pauses = []
        for _ in range(2):  # Times when nothing happens, which is not a fault.
            start = r.uniform(0, DAY)
            pauses.append((start, start + r.uniform(40, 120) * MINUTE))
        times = []
        at = r.expovariate(rate / MINUTE)
        while at < DAY:
            if not any(start <= at < end for start, end in pauses):
                times.append(at)
            at += r.expovariate(rate / MINUTE)

        start = r.uniform(120, 600) * MINUTE
        fault = Fault(source, r.choice(FAULTS), start, start + r.uniform(20, 60) * MINUTE)
        kind = fault.kind if faults else None
        if faults:
            broken.append(fault)
        hold = r.uniform(10, 20) * MINUTE

        for number, at in enumerate(times):
            id = f"{source}-{number}"
            made.append(Made(source, id, at))
            arrived = at + min(r.lognormvariate(1.6, 1.0), 10 * MINUTE)  # Usually a few seconds.
            readable = r.random() > 0.001
            if fault.start <= at < fault.end:
                if kind in ("drop all", "cut off") or (kind == "drop part" and r.random() < 0.5):
                    continue
                if kind == "delay":
                    arrived += hold
                if kind == "stall":
                    arrived = max(arrived, fault.end + r.uniform(0, MINUTE))
                if kind == "malformed" and r.random() < 0.8:
                    readable = False
            signals.append(Event(source, id, at, arrived, readable))
            if r.random() < 0.01:  # Delivered twice.
                signals.append(Event(source, id, at, arrived + r.uniform(1, 60), readable))

        restart = r.uniform(0, DAY) if source == restarting else DAY
        base = sum(at < restart for at in times)
        position = 0
        for minute in range(int(DAY / MINUTE)):
            at = minute * MINUTE
            while position < len(times) and times[position] <= at:
                position += 1
            silent = kind in ("cut off", "heartbeats lost") and fault.start <= at < fault.end
            if silent or r.random() < 0.01:
                continue
            count = position if at < restart else position - base
            signals.append(Beat(source, at, count, at + r.uniform(0.1, 2)))
    signals.sort(key=lambda s: s.arrived)
    return Day(tuple(made), tuple(broken), tuple(signals))
