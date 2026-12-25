"""The command line."""

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from statistics import median

import quiet_feed
from quiet_feed import demo
from quiet_feed.evaluate import TIMERS, Score, evaluate
from quiet_feed.monitor import Monitor, Status


class InputError(Exception):
    pass


def number(row: dict[str, object], name: str) -> float:
    value = row[name]
    if isinstance(value, bool) or not isinstance(value, int | float) or not abs(value) < 1e15:
        raise ValueError
    return float(value)


def load(path: Path, now: float) -> Monitor:
    """Reads signals, one JSON object per line, and leaves out what arrived after `now`."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise InputError(f"cannot read {path}") from error
    monitor = Monitor()
    signals: list[tuple[float, Callable[[], None]]] = []
    # Not splitlines(): it also splits at characters that JSON allows inside a text.
    for place, line in enumerate(text.removesuffix("\n").split("\n") if text else [], 1):
        try:
            row = json.loads(line)
            source = row["source"]
            if not isinstance(source, str):
                raise ValueError
            send: Callable[[], None]
            arrived = number(row, "arrived") if "arrived" in row else number(row, "at")
            if row["type"] == "heartbeat":
                made = row["made"]
                if type(made) is not int or made < 0:
                    raise ValueError
                send = partial(monitor.heartbeat, source, number(row, "at"), made, arrived)
            elif row["type"] == "event":
                if not isinstance(row["id"], str):
                    raise ValueError
                send = partial(monitor.event, source, row["id"], number(row, "at"), arrived)
            elif row["type"] == "unreadable":
                send = partial(monitor.unreadable, source, arrived)
            else:
                raise ValueError
            signals.append((arrived, send))
        except (ValueError, KeyError, TypeError, RecursionError) as error:
            raise InputError(f"line {place} of {path} is not a signal") from error
    for arrived, send in sorted(signals, key=lambda signal: signal[0]):
        if arrived <= now:
            send()
    if not monitor.sources:
        raise InputError(f"no signals until then in {path}")
    return monitor


def check(path: Path, now: float) -> int:
    monitor = load(path, now)
    alarm = False
    for source in monitor.sources:
        verdict = monitor.verdict(source, now)
        alarm |= verdict.status.alarm
        print(f"{source:<16} {verdict.status:<10} {verdict.reason}")
    return 1 if alarm else 0


def report(days: int) -> None:
    result = evaluate(range(days))
    scores: dict[str, Score] = {"monitor": result.monitor}
    scores |= {f"{t} min silence": result.timers[t] for t in TIMERS}

    def cell(score: Score, kind: str) -> str:
        k = score.kinds[kind]
        delay = f", {median(k.delays):.0f} min" if k.delays else ""
        return f"{k.noticed / k.count:.0%}{delay}" if k.count else "-"

    print("Noticed while it lasted, and the median time until then:\n")
    print("| Fault | Cases |", " | ".join(scores), "|")
    print("| --- | --- |", " | ".join("---" for _ in scores), "|")
    for kind, k in result.monitor.kinds.items():
        print(f"| {kind} | {k.count} |", " | ".join(cell(s, kind) for s in scores.values()), "|")
    false = (f"{s.false_alarms_per_day:.2f}" for s in scores.values())
    print("| False alarms per source and day | |", " | ".join(false), "|")

    names = [s for s in Status if s.alarm]
    print("\nIn how many cases the monitor gave each answer at some point:\n")
    print("| Fault |", " | ".join(names), "|")
    print("| --- |", " | ".join("---" for _ in names), "|")
    for kind, k in result.monitor.kinds.items():
        print(f"| {kind} |", " | ".join(f"{k.named_as(s):.0%}" for s in names), "|")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quiet-feed", description=quiet_feed.__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="five feeds that go silent for five reasons")
    one = commands.add_parser("check", help="judge the sources in a file of signals")
    one.add_argument("file", type=Path)
    one.add_argument("--at", type=float, required=True, help="the moment of the question, seconds")
    many = commands.add_parser("evaluate", help="measure delay and false alarms on invented days")
    many.add_argument("--days", type=int, default=100)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            return check(args.file, args.at)
        if args.command == "demo":
            demo.run()
        else:
            report(args.days)
        return 0
    except InputError as error:
        print(f"quiet-feed: {error}", file=sys.stderr)
        return 2
